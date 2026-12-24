"""Backend-authoritative assessment integration services for the unified course builder."""

from collections import defaultdict
import copy
from decimal import Decimal, InvalidOperation
import re
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, router, transaction
from django.db.models import Count, Max, Prefetch
from django.db.transaction import TransactionManagementError
from django.utils import timezone

from accounts.lifecycle_authorization import require_lifecycle_permission
from audit.services import audit_snapshot, record_event

from .models import (
    Assessment,
    AssessmentQuestion,
    LEGACY_OBJECTIVE_TYPES as QUIZ_QUESTION_TYPES,
    OBJECTIVE_TYPES as OBJECTIVE_QUESTION_TYPES,
    WRITTEN_TYPES as WRITTEN_QUESTION_TYPES,
    Question,
    QuestionOption,
    QuestionRevision,
    validate_freezable_options,
    validate_freezable_prompt,
)

R07_FINAL_PASS_PERCENTAGE = Decimal("100.00")
R07_MAX_ATTEMPTS = 3
_ALLOWED_QUESTION_TYPES = OBJECTIVE_QUESTION_TYPES + WRITTEN_QUESTION_TYPES
_DEFAULT_QUIZ_PASS_PERCENTAGE = Decimal("80.00")
_DEFAULT_POINTS = Decimal("1.00")
_DRAFT_PLACEHOLDER_PROMPT = "Draft question"
_TEMP_POSITION_OFFSET = 1_000_000
_MAX_POSITIVE_INT32 = 2_147_483_647
_SENSITIVE_PREVIEW_KEYS = frozenset({
    "is_correct",
    "explanation",
    "correct_option",
    "correct_option_id",
    "answer_key",
    "evaluation_criteria",
    "minimum_passing_points",
})


def _flatten_messages(value):
    if isinstance(value, ValidationError):
        if hasattr(value, "error_dict"):
            items = []
            for key, errs in value.error_dict.items():
                prefix = "" if key == "__all__" else f"{key}: "
                for err in errs:
                    for msg in err.messages:
                        items.append(f"{prefix}{msg}")
            return items
        return list(value.messages)
    if isinstance(value, dict):
        items = []
        for key, subval in value.items():
            prefix = "" if key == "__all__" else f"{key}: "
            for msg in _flatten_messages(subval):
                items.append(f"{prefix}{msg}")
        return items
    if isinstance(value, (list, tuple)):
        items = []
        for item in value:
            items.extend(_flatten_messages(item))
        return items
    text = str(value).strip()
    return [text] if text else []


class AssessmentBuilderError(ValidationError):
    """Structured validation error exposing section-keyed builder messages."""

    def __init__(self, errors, code=None, params=None):
        if isinstance(errors, ValidationError) and hasattr(errors, "error_dict"):
            errors = {key: _flatten_messages(val) for key, val in errors.error_dict.items()}
        if isinstance(errors, dict):
            normalized = {}
            for section, msgs in errors.items():
                flattened = _flatten_messages(msgs)
                if flattened:
                    normalized[str(section)] = flattened
            self.section_errors = normalized
            super().__init__(
                normalized or {"__all__": ["Invalid assessment configuration."]},
                code=code,
                params=params,
            )
        else:
            msgs = _flatten_messages(errors)
            self.section_errors = {"__all__": msgs} if msgs else {}
            super().__init__(msgs or ["Invalid assessment configuration."], code=code, params=params)


def _is_blank(value):
    return value is None or (isinstance(value, str) and not value.strip())


def _parse_bool(value, field_name, *, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in ("true", "1", "yes", "on"):
            return True
        if normalized in ("false", "0", "no", "off", ""):
            return False
    raise ValueError(f"{field_name}: Must be a boolean value.")


def _parse_int(value, field_name, *, allow_none=False, default=None, min_value=None, max_value=None):
    if _is_blank(value):
        if default is not None:
            return default
        if allow_none:
            return None
        raise ValueError(f"{field_name}: This field is required.")
    if isinstance(value, (bool, float)):
        raise ValueError(f"{field_name}: Must be a whole number.")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str):
        stripped = value.strip()
        if not re.fullmatch(r"[+-]?\d+", stripped):
            raise ValueError(f"{field_name}: Must be a whole number.")
        parsed = int(stripped)
    else:
        raise ValueError(f"{field_name}: Must be a whole number.")
    if min_value is not None and parsed < min_value:
        raise ValueError(f"{field_name}: Must be at least {min_value}.")
    if max_value is not None and parsed > max_value:
        raise ValueError(f"{field_name}: Must be at most {max_value}.")
    return parsed


def _parse_decimal(
    value,
    field_name,
    *,
    default=None,
    min_value=None,
    max_value=None,
    exclusive_min=None,
    max_digits=None,
    decimal_places=2,
):
    if _is_blank(value):
        if default is not None:
            return default
        raise ValueError(f"{field_name}: This field is required.")
    if isinstance(value, (bool, list, dict, tuple, set)):
        raise ValueError(f"{field_name}: Must be a valid number.")
    try:
        parsed = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValueError(f"{field_name}: Must be a valid number.") from None
    if not parsed.is_finite():
        raise ValueError(f"{field_name}: Must be a finite number.")
    quant = Decimal(10) ** (-decimal_places)
    if parsed != parsed.quantize(quant):
        raise ValueError(f"{field_name}: May have at most {decimal_places} decimal places.")
    parsed = parsed.quantize(quant)
    if exclusive_min is not None and parsed <= exclusive_min:
        raise ValueError(f"{field_name}: Must be greater than {exclusive_min}.")
    if min_value is not None and parsed < min_value:
        raise ValueError(f"{field_name}: Must be at least {min_value}.")
    if max_value is not None and parsed > max_value:
        raise ValueError(f"{field_name}: Must be at most {max_value}.")
    if max_digits is not None and len(parsed.as_tuple().digits) > max_digits:
        raise ValueError(f"{field_name}: Exceeds maximum digit precision ({max_digits}).")
    return parsed


def _parse_options_list(raw_options, q_idx, question_type, *, require_complete, is_bank_passthrough):
    if raw_options is None:
        options = []
    elif not isinstance(raw_options, list):
        return [], [f"Question {q_idx}: Options must be a list."]
    else:
        options = raw_options

    errors = []
    parsed_options = []
    seen_positions = set()
    for opt_idx, opt in enumerate(options, start=1):
        if not isinstance(opt, dict):
            errors.append(f"Question {q_idx}, Option {opt_idx}: Option must be an object.")
            continue
        opt_id = None
        if not _is_blank(opt.get("id")):
            try:
                opt_id = _parse_int(opt.get("id"), "option id", min_value=1, max_value=_MAX_POSITIVE_INT32)
            except ValueError as exc:
                errors.append(f"Question {q_idx}, Option {opt_idx}: {exc}")
        opt_pos = None
        if not _is_blank(opt.get("position")):
            try:
                opt_pos = _parse_int(opt.get("position"), "position", min_value=1, max_value=_MAX_POSITIVE_INT32)
                if opt_pos in seen_positions:
                    errors.append(f"Question {q_idx}, Option {opt_idx}: Duplicate option position {opt_pos}.")
                else:
                    seen_positions.add(opt_pos)
            except ValueError as exc:
                errors.append(f"Question {q_idx}, Option {opt_idx}: {exc}")
        raw_text = opt.get("text")
        if raw_text is not None and not isinstance(raw_text, str):
            errors.append(f"Question {q_idx}, Option {opt_idx}: Option text must be text.")
            text = ""
        else:
            text = (raw_text or "").strip()
            if not text:
                errors.append(f"Question {q_idx}, Option {opt_idx}: Option text cannot be blank.")
        try:
            is_correct = _parse_bool(opt.get("is_correct"), "is_correct", default=False)
        except ValueError as exc:
            errors.append(f"Question {q_idx}, Option {opt_idx}: {exc}")
            is_correct = False
        parsed_options.append({
            "id": opt_id,
            "position": opt_idx,
            "text": text,
            "is_correct": is_correct,
        })

    if question_type in WRITTEN_QUESTION_TYPES and parsed_options:
        errors.append(f"Question {q_idx}: Written questions cannot have answer options.")
    if require_complete and question_type in OBJECTIVE_QUESTION_TYPES and not is_bank_passthrough:
        correct_count = sum(item["is_correct"] for item in parsed_options)
        if question_type == QuestionRevision.QuestionType.MULTIPLE_CHOICE:
            if correct_count < 2 or correct_count == len(parsed_options):
                errors.append(f"Question {q_idx}: Select at least two correct answers and include an incorrect option.")
        elif len(parsed_options) < 2:
            errors.append(f"Question {q_idx}: Provide at least two answer options.")
        elif correct_count != 1:
            errors.append(f"Question {q_idx}: Select exactly one correct answer.")
        if question_type == QuestionRevision.QuestionType.TRUE_FALSE:
            labels = {item["text"].strip().lower() for item in parsed_options}
            if len(parsed_options) != 2 or labels != {"true", "false"}:
                errors.append(
                    f'Question {q_idx}: True/False questions require exactly the "True" and "False" options.'
                )
    return parsed_options, errors


def _parse_question_dict(q, q_idx, *, kind, require_complete):
    if not isinstance(q, dict):
        return None, [f"Question {q_idx}: Question payload must be an object."]

    errors = []
    item_id = None
    if not _is_blank(q.get("id")):
        try:
            item_id = _parse_int(q.get("id"), "id", min_value=1, max_value=_MAX_POSITIVE_INT32)
        except ValueError as exc:
            errors.append(f"Question {q_idx}: {exc}")

    question_id = None
    if not _is_blank(q.get("question_id")):
        try:
            question_id = _parse_int(q.get("question_id"), "question_id", min_value=1, max_value=_MAX_POSITIVE_INT32)
        except ValueError as exc:
            errors.append(f"Question {q_idx}: {exc}")

    question_revision_id = None
    if not _is_blank(q.get("question_revision_id")):
        try:
            question_revision_id = _parse_int(
                q.get("question_revision_id"), "question_revision_id", min_value=1, max_value=_MAX_POSITIVE_INT32,
            )
        except ValueError as exc:
            errors.append(f"Question {q_idx}: {exc}")

    try:
        use_bank_revision = _parse_bool(q.get("use_bank_revision"), "use_bank_revision", default=False)
    except ValueError as exc:
        errors.append(f"Question {q_idx}: {exc}")
        use_bank_revision = False

    if use_bank_revision and question_revision_id is None:
        errors.append(f"Question {q_idx}: question_revision_id is required when reusing a question bank revision.")

    raw_code = q.get("code")
    if raw_code is not None and not isinstance(raw_code, str):
        errors.append(f"Question {q_idx}: Question code must be text.")
        code = ""
    else:
        code = (raw_code or "").strip()
        if len(code) > 40:
            errors.append(f"Question {q_idx}: Question code cannot exceed 40 characters.")

    raw_topic = q.get("topic")
    if raw_topic is not None and not isinstance(raw_topic, str):
        errors.append(f"Question {q_idx}: Question topic must be text.")
        topic = ""
    else:
        topic = (raw_topic or "").strip()
        if len(topic) > 120:
            errors.append(f"Question {q_idx}: Question topic cannot exceed 120 characters.")

    raw_qtype = q.get("question_type")
    if _is_blank(raw_qtype):
        qtype = QuestionRevision.QuestionType.SINGLE_CHOICE
    elif not isinstance(raw_qtype, str) or raw_qtype.strip() not in _ALLOWED_QUESTION_TYPES:
        errors.append(f"Question {q_idx}: Unsupported question type.")
        qtype = QuestionRevision.QuestionType.SINGLE_CHOICE
    else:
        qtype = raw_qtype.strip()

    if kind == Assessment.Kind.QUIZ and qtype not in QUIZ_QUESTION_TYPES:
        errors.append(f"Question {q_idx}: Module quizzes support only single choice and true/false.")

    prompt_provided = "prompt" in q and q["prompt"] is not None
    raw_prompt = q.get("prompt")
    if raw_prompt is not None and not isinstance(raw_prompt, str):
        errors.append(f"Question {q_idx}: Prompt must be text.")
        prompt = ""
    else:
        prompt = raw_prompt or ""
        if require_complete and (prompt_provided or not (use_bank_revision and question_revision_id is not None)):
            try:
                validate_freezable_prompt(prompt)
            except ValidationError as exc:
                for msg in exc.messages:
                    errors.append(f"Question {q_idx}: {msg}")

    raw_expl = q.get("explanation")
    if raw_expl is not None and not isinstance(raw_expl, str):
        errors.append(f"Question {q_idx}: Explanation must be text.")
        explanation = ""
    else:
        explanation = raw_expl or ""

    try:
        points = _parse_decimal(
            q.get("points"),
            "points",
            default=_DEFAULT_POINTS,
            exclusive_min=Decimal("0.00"),
            max_value=Decimal("999999.99"),
            max_digits=8,
            decimal_places=2,
        )
    except ValueError as exc:
        errors.append(f"Question {q_idx}: {exc}")
        points = _DEFAULT_POINTS

    criteria = q.get("evaluation_criteria", "")
    if criteria is None:
        criteria = ""
    minimum = None
    if not isinstance(criteria, str) or len(criteria) > 4000:
        errors.append(f"Question {q_idx}: Evaluation criteria must be text of at most 4000 characters.")
        criteria = ""
    criteria = criteria.strip()
    if not _is_blank(q.get("minimum_passing_points")):
        try:
            minimum = _parse_decimal(
                q["minimum_passing_points"], "minimum_passing_points",
                exclusive_min=Decimal("0.00"), max_value=points, max_digits=8, decimal_places=2,
            )
        except ValueError as exc:
            errors.append(f"Question {q_idx}: {exc}")
    if qtype == QuestionRevision.QuestionType.DESCRIPTIVE:
        if require_complete and (not criteria or minimum is None):
            errors.append(f"Question {q_idx}: Set evaluation criteria and minimum passing points.")
    elif criteria or minimum is not None:
        errors.append(f"Question {q_idx}: Manual grading settings apply to descriptive questions only.")

    has_options_key = "options" in q and q["options"] is not None
    raw_options = q.get("options")
    is_bank_passthrough = bool(
        use_bank_revision and question_revision_id is not None and (not has_options_key or raw_options == [])
    )
    parsed_options, option_errors = _parse_options_list(
        raw_options,
        q_idx,
        qtype,
        require_complete=require_complete,
        is_bank_passthrough=is_bank_passthrough,
    )
    errors.extend(option_errors)

    parsed = {
        "id": item_id,
        "question_id": question_id,
        "question_revision_id": question_revision_id,
        "use_bank_revision": use_bank_revision,
        "code": code,
        "topic": topic,
        "question_type": qtype,
        "prompt": prompt,
        "explanation": explanation,
        "points": points,
        "evaluation_criteria": criteria,
        "minimum_passing_points": minimum,
        "options": parsed_options,
        "has_options_key": has_options_key,
        "prompt_provided": prompt_provided,
        "question_type_provided": not _is_blank(raw_qtype),
        "explanation_provided": "explanation" in q and q["explanation"] is not None,
        "topic_provided": "topic" in q and q["topic"] is not None,
    }
    return parsed, errors


def _parse_assessment_dict(payload, *, kind, require_complete):
    errors = []
    if not isinstance(payload, dict):
        label = "Final assessment" if kind == Assessment.Kind.FINAL else "Quiz"
        return None, [f"{label} payload must be an object."]

    assessment_id = None
    if not _is_blank(payload.get("id")):
        try:
            assessment_id = _parse_int(payload.get("id"), "id", min_value=1, max_value=_MAX_POSITIVE_INT32)
        except ValueError as exc:
            errors.append(str(exc))

    raw_title = payload.get("title")
    if not isinstance(raw_title, str) or not raw_title.strip():
        errors.append("title: Assessment title is required.")
        title = ""
    else:
        title = raw_title.strip()
        if len(title) > 200:
            errors.append("title: Assessment title cannot exceed 200 characters.")

    default_pass = R07_FINAL_PASS_PERCENTAGE if kind == Assessment.Kind.FINAL else _DEFAULT_QUIZ_PASS_PERCENTAGE
    try:
        pass_percentage = _parse_decimal(
            payload.get("pass_percentage"),
            "pass_percentage",
            default=default_pass,
            min_value=Decimal("0.00"),
            max_value=Decimal("100.00"),
            max_digits=5,
            decimal_places=2,
        )
    except ValueError as exc:
        errors.append(str(exc))
        pass_percentage = default_pass

    if kind == Assessment.Kind.FINAL:
        try:
            max_attempts = _parse_int(
                payload.get("max_attempts"),
                "max_attempts",
                default=R07_MAX_ATTEMPTS,
                min_value=1,
                max_value=R07_MAX_ATTEMPTS,
            )
        except ValueError as exc:
            errors.append(
                f"max_attempts: Final assessment max attempts must be an integer between 1 and {R07_MAX_ATTEMPTS} "
                f"(R07 ceiling; received invalid value: {exc})."
            )
            max_attempts = R07_MAX_ATTEMPTS
    else:
        try:
            max_attempts = _parse_int(
                payload.get("max_attempts"),
                "max_attempts",
                default=R07_MAX_ATTEMPTS,
                min_value=1,
                max_value=_MAX_POSITIVE_INT32,
            )
        except ValueError as exc:
            errors.append(str(exc))
            max_attempts = R07_MAX_ATTEMPTS

    try:
        time_limit_minutes = _parse_int(
            payload.get("time_limit_minutes"),
            "time_limit_minutes",
            allow_none=True,
            min_value=1,
            max_value=_MAX_POSITIVE_INT32,
        )
    except ValueError as exc:
        errors.append(str(exc))
        time_limit_minutes = None

    try:
        shuffle_questions = _parse_bool(payload.get("shuffle_questions"), "shuffle_questions", default=False)
    except ValueError as exc:
        errors.append(str(exc))
        shuffle_questions = False

    try:
        shuffle_options = _parse_bool(payload.get("shuffle_options"), "shuffle_options", default=False)
    except ValueError as exc:
        errors.append(str(exc))
        shuffle_options = False

    if kind == Assessment.Kind.FINAL:
        is_required = True
        shuffle_questions = shuffle_options = True
        if require_complete:
            if time_limit_minutes is None:
                errors.append("time_limit_minutes: Set the final assessment duration before publishing.")
            if pass_percentage != R07_FINAL_PASS_PERCENTAGE:
                errors.append("pass_percentage: Final assessments require 100% objective accuracy.")
        if "is_required" in payload and payload["is_required"] is not None:
            try:
                _parse_bool(payload.get("is_required"), "is_required", default=True)
            except ValueError as exc:
                errors.append(str(exc))
    else:
        is_required = False
        if "is_required" in payload and payload["is_required"] is not None:
            try:
                is_required = _parse_bool(payload["is_required"], "is_required", default=False)
            except ValueError as exc:
                errors.append(str(exc))

    raw_questions = payload.get("questions")
    parsed_questions = []
    if raw_questions is None:
        raw_questions = []
    elif not isinstance(raw_questions, list):
        errors.append("questions: Questions must be a list.")
        raw_questions = []

    if require_complete and not raw_questions:
        errors.append("questions: At least one question is required before publishing.")

    seen_question_ids = set()
    seen_revision_ids = set()
    for q_idx, q in enumerate(raw_questions, start=1):
        parsed_q, q_errors = _parse_question_dict(q, q_idx, kind=kind, require_complete=require_complete)
        errors.extend(q_errors)
        if parsed_q is not None:
            if parsed_q["question_id"] is not None:
                if parsed_q["question_id"] in seen_question_ids:
                    errors.append(f"Question {q_idx}: An assessment cannot contain multiple revisions of the same question.")
                else:
                    seen_question_ids.add(parsed_q["question_id"])
            if parsed_q["question_revision_id"] is not None:
                if parsed_q["question_revision_id"] in seen_revision_ids:
                    errors.append(f"Question {q_idx}: Duplicate question revision within the same assessment.")
                else:
                    seen_revision_ids.add(parsed_q["question_revision_id"])
            parsed_questions.append(parsed_q)

    if require_complete and kind == Assessment.Kind.FINAL and parsed_questions and not any(
        item["question_type"] in OBJECTIVE_QUESTION_TYPES for item in parsed_questions
    ):
        errors.append("questions: Add at least one objective question to the final assessment.")

    return {
        "id": assessment_id,
        "kind": kind,
        "title": title,
        "pass_percentage": pass_percentage,
        "max_attempts": max_attempts,
        "time_limit_minutes": time_limit_minutes,
        "is_required": is_required,
        "is_required_provided": payload.get("is_required") is not None,
        "shuffle_questions": shuffle_questions,
        "shuffle_options": shuffle_options,
        "questions": parsed_questions,
    }, errors


def _validate_and_parse_all(final_payload, quiz_items_by_key=None, *, require_complete=False):
    section_errors = {}
    parsed_final = None
    if final_payload is None:
        if require_complete:
            section_errors["final_assessment"] = ["A final assessment is required before publishing."]
    else:
        parsed_final, final_errors = _parse_assessment_dict(
            final_payload,
            kind=Assessment.Kind.FINAL,
            require_complete=require_complete,
        )
        if final_errors:
            section_errors["final_assessment"] = final_errors

    parsed_quizzes = {}
    if quiz_items_by_key is not None:
        if not isinstance(quiz_items_by_key, dict):
            section_errors["__all__"] = ["Module quizzes payload must be a mapping."]
        else:
            for key, quiz_payload in quiz_items_by_key.items():
                if quiz_payload is None:
                    continue
                parsed_quiz, quiz_errors = _parse_assessment_dict(
                    quiz_payload,
                    kind=Assessment.Kind.QUIZ,
                    require_complete=require_complete,
                )
                if quiz_errors:
                    section_errors[f"quiz_{key}"] = quiz_errors
                else:
                    parsed_quizzes[key] = parsed_quiz

    if section_errors:
        raise AssessmentBuilderError(section_errors)
    return parsed_final, parsed_quizzes


def validate_builder_assessment_payload(final_payload, quiz_items_by_key=None, *, require_complete=False):
    """Validate final assessment and module quiz payloads without requiring database access."""
    _validate_and_parse_all(final_payload, quiz_items_by_key, require_complete=require_complete)


def _require_perm(actor, permission):
    if not actor or not getattr(actor, "is_authenticated", False) or not getattr(actor, "is_active", False):
        raise PermissionDenied
    if not actor.has_perm(permission):
        raise PermissionDenied


def _generate_unique_question_code(version_id, using):
    prefix = f"Q-{version_id}-"[:31]
    for _ in range(8):
        candidate = f"{prefix}{uuid4().hex[:8].upper()}"[:40]
        if not Question.objects.using(using).filter(code=candidate).exists():
            return candidate
    raise AssessmentBuilderError({"__all__": ["Unable to allocate a unique question code."]})


def _revision_content_matches(rev, existing_opts, q_data):
    qtype = q_data["question_type"] if q_data["question_type_provided"] else rev.question_type
    prompt = q_data["prompt"] if q_data["prompt_provided"] else rev.prompt
    explanation = q_data["explanation"] if q_data["explanation_provided"] else rev.explanation
    if qtype != rev.question_type:
        return False
    if prompt.strip() != rev.prompt.strip():
        return False
    if explanation.strip() != rev.explanation.strip():
        return False
    if q_data["has_options_key"]:
        submitted_norm = [(opt["position"], opt["text"].strip(), opt["is_correct"]) for opt in q_data["options"]]
        existing_norm = [(opt.position, opt.text.strip(), opt.is_correct) for opt in existing_opts]
        if submitted_norm != existing_norm:
            return False
    return True


def _sync_draft_revision_options(actor, revision, existing_opts, submitted_options, *, using):
    existing_by_id = {opt.pk: opt for opt in existing_opts}
    matched_existing = []
    seen_opt_ids = set()
    target_specs = []
    for opt_data in submitted_options:
        opt_id = opt_data["id"]
        if opt_id is not None:
            if opt_id not in existing_by_id:
                raise AssessmentBuilderError({"__all__": ["Referenced question option does not belong to this revision."]})
            if opt_id in seen_opt_ids:
                raise AssessmentBuilderError({"__all__": ["Duplicate question option identifier supplied."]})
            seen_opt_ids.add(opt_id)
            existing_opt = existing_by_id[opt_id]
            matched_existing.append(existing_opt)
            target_specs.append((existing_opt, opt_data))
        else:
            target_specs.append((None, opt_data))

    submitted_norm = [(opt["position"], opt["text"], opt["is_correct"]) for opt in submitted_options]
    existing_norm = [(opt.position, opt.text.strip(), opt.is_correct) for opt in existing_opts]
    ids_compatible = len(submitted_options) == len(existing_opts) and all(
        opt_data["id"] in (None, existing_opt.pk)
        for opt_data, existing_opt in zip(submitted_options, existing_opts)
    )
    if ids_compatible and submitted_norm == existing_norm:
        return existing_opts, False

    matched_ids = {opt.pk for opt in matched_existing}
    removed_opts = [opt for opt in existing_opts if opt.pk not in matched_ids]
    # Unmatched options (e.g. when client omitted option IDs) are deleted first.
    if removed_opts:
        _require_perm(actor, "assessments.change_questionoption")
        for opt in removed_opts:
            opt.delete(using=using)

    retained_specs = [(opt, data) for opt, data in target_specs if opt is not None]
    new_specs = [data for opt, data in target_specs if opt is None]

    occupied_positions = {opt.position for opt, _ in retained_specs}
    needs_two_phase = any(opt.position != data["position"] for opt, data in retained_specs) or any(
        data["position"] in occupied_positions for data in new_specs
    )

    changed = bool(removed_opts or new_specs)
    if needs_two_phase and retained_specs:
        _require_perm(actor, "assessments.change_questionoption")
        for offset, (opt, _) in enumerate(retained_specs, start=1):
            opt.position = _TEMP_POSITION_OFFSET + offset
            opt.save(using=using)
        changed = True

    updated_options = []
    for opt, data in target_specs:
        if opt is None:
            _require_perm(actor, "assessments.add_questionoption")
            created = QuestionOption(
                question_revision=revision,
                text=data["text"],
                position=data["position"],
                is_correct=data["is_correct"],
            )
            created.save(using=using)
            updated_options.append(created)
            changed = True
        else:
            opt_modified = (
                opt.text != data["text"]
                or opt.position != data["position"]
                or opt.is_correct != data["is_correct"]
                or needs_two_phase
            )
            if opt_modified:
                _require_perm(actor, "assessments.change_questionoption")
                opt.text = data["text"]
                opt.position = data["position"]
                opt.is_correct = data["is_correct"]
                opt.save(using=using)
                changed = True
            updated_options.append(opt)
    return updated_options, changed


def _create_new_revision_with_options(actor, question, q_data, *, using):
    _require_perm(actor, "assessments.add_questionrevision")
    if q_data["options"]:
        _require_perm(actor, "assessments.add_questionoption")
    next_number = (
        QuestionRevision.objects.using(using)
        .filter(question_id=question.pk)
        .aggregate(highest=Max("revision_number"))["highest"]
        or 0
    ) + 1
    prompt = q_data["prompt"] if q_data["prompt"].strip() else _DRAFT_PLACEHOLDER_PROMPT
    revision = QuestionRevision(
        question=question,
        revision_number=next_number,
        question_type=q_data["question_type"],
        prompt=prompt,
        explanation=q_data["explanation"],
        status=QuestionRevision.Status.DRAFT,
        created_by=actor,
    )
    revision.save(using=using)
    record_event(actor, "assessments.questionrevision.created", revision, after=audit_snapshot(revision))
    created_opts = []
    for opt_data in q_data["options"]:
        opt = QuestionOption(
            question_revision=revision,
            text=opt_data["text"],
            position=opt_data["position"],
            is_correct=opt_data["is_correct"],
        )
        opt.save(using=using)
        created_opts.append(opt)
    return revision, created_opts


def _resolve_question_revision(
    actor,
    version,
    section_key,
    q_idx,
    q_data,
    *,
    locked_questions,
    locked_revisions,
    locked_options_by_rev,
    attached_rev_ids_in_version,
    modified_revs_in_call,
    using,
):
    rev_id = q_data["question_revision_id"]
    if rev_id is None:
        _require_perm(actor, "assessments.add_question")
        code = q_data["code"] or _generate_unique_question_code(version.pk, using)
        if q_data["code"] and Question.objects.using(using).filter(code=code).exists():
            raise AssessmentBuilderError({section_key: [f"Question {q_idx}: Question code '{code}' is already in use."]})
        question = Question(
            code=code,
            topic=q_data["topic"],
            is_active=True,
            created_by=actor,
        )
        try:
            question.save(using=using)
        except IntegrityError:
            raise AssessmentBuilderError({section_key: [f"Question {q_idx}: Question code '{code}' is already in use."]}) from None
        record_event(actor, "assessments.question.created", question, after=audit_snapshot(question))
        locked_questions[question.pk] = question
        new_rev, created_opts = _create_new_revision_with_options(actor, question, q_data, using=using)
        locked_revisions[new_rev.pk] = new_rev
        locked_options_by_rev[new_rev.pk] = created_opts
        return new_rev

    rev = locked_revisions[rev_id]
    question = locked_questions[rev.question_id]
    existing_opts = locked_options_by_rev.get(rev.pk, [])

    if rev.status == QuestionRevision.Status.FROZEN:
        if q_data["use_bank_revision"]:
            return rev
        if _revision_content_matches(rev, existing_opts, q_data):
            return rev
        if not question.is_active:
            raise AssessmentBuilderError({
                section_key: [f"Question {q_idx}: Cannot create a new revision for an inactive question."],
            })
        forked_data = {
            **q_data,
            "question_type": q_data["question_type"] if q_data["question_type_provided"] else rev.question_type,
            "prompt": q_data["prompt"] if q_data["prompt_provided"] else rev.prompt,
            "explanation": q_data["explanation"] if q_data["explanation_provided"] else rev.explanation,
            "options": q_data["options"] if q_data["has_options_key"] else [
                {"text": opt.text, "position": opt.position, "is_correct": opt.is_correct}
                for opt in existing_opts
            ],
        }
        new_rev, created_opts = _create_new_revision_with_options(actor, question, forked_data, using=using)
        locked_revisions[new_rev.pk] = new_rev
        locked_options_by_rev[new_rev.pk] = created_opts
        return new_rev

    # Existing DRAFT revision: mutate in place ONLY if not shared outside this version
    # and not already mutated differently during this sync call.
    shared_outside = (
        AssessmentQuestion.objects.using(using)
        .filter(question_revision_id=rev.pk)
        .exclude(assessment__training_version_id=version.pk)
        .exists()
    )
    if rev.pk not in attached_rev_ids_in_version or shared_outside or rev.pk in modified_revs_in_call:
        if _revision_content_matches(rev, existing_opts, q_data) and rev.pk in attached_rev_ids_in_version:
            return rev
        if not question.is_active:
            raise AssessmentBuilderError({
                section_key: [f"Question {q_idx}: Cannot create a new revision for an inactive question."],
            })
        forked_data = {
            **q_data,
            "question_type": q_data["question_type"] if q_data["question_type_provided"] else rev.question_type,
            "prompt": q_data["prompt"] if q_data["prompt_provided"] else rev.prompt,
            "explanation": q_data["explanation"] if q_data["explanation_provided"] else rev.explanation,
            "options": q_data["options"] if q_data["has_options_key"] else [
                {"text": opt.text, "position": opt.position, "is_correct": opt.is_correct}
                for opt in existing_opts
            ],
        }
        new_rev, created_opts = _create_new_revision_with_options(actor, question, forked_data, using=using)
        locked_revisions[new_rev.pk] = new_rev
        locked_options_by_rev[new_rev.pk] = created_opts
        return new_rev

    if q_data["topic_provided"] and q_data["topic"] != question.topic:
        question_shared_outside = (
            AssessmentQuestion.objects.using(using)
            .filter(question_revision__question_id=question.pk)
            .exclude(assessment__training_version_id=version.pk)
            .exists()
        )
        if not question_shared_outside and not question.revisions.using(using).exclude(pk=rev.pk).exists():
            _require_perm(actor, "assessments.change_question")
            before_q = audit_snapshot(question)
            question.topic = q_data["topic"]
            question.save(using=using)
            record_event(
                actor,
                "assessments.question.updated",
                question,
                before=before_q,
                after={**audit_snapshot(question), "changed_fields": ["topic"]},
            )

    before_rev = audit_snapshot(rev)
    changed_fields = []
    target_type = q_data["question_type"] if q_data["question_type_provided"] else rev.question_type
    target_prompt = (
        (q_data["prompt"] if q_data["prompt"].strip() else _DRAFT_PLACEHOLDER_PROMPT)
        if q_data["prompt_provided"]
        else rev.prompt
    )
    target_expl = q_data["explanation"] if q_data["explanation_provided"] else rev.explanation

    if rev.question_type != target_type:
        changed_fields.append("question_type")
    if rev.prompt != target_prompt:
        changed_fields.append("prompt")
    if rev.explanation != target_expl:
        changed_fields.append("explanation")

    if changed_fields:
        _require_perm(actor, "assessments.change_questionrevision")
        rev.question_type = target_type
        rev.prompt = target_prompt
        rev.explanation = target_expl
        rev.save(using=using)

    options_changed = False
    if q_data["has_options_key"]:
        try:
            updated_opts, options_changed = _sync_draft_revision_options(
                actor,
                rev,
                existing_opts,
                q_data["options"],
                using=using,
            )
        except AssessmentBuilderError as exc:
            raise AssessmentBuilderError({section_key: [f"Question {q_idx}: {msg}" for msg in exc.messages]}) from exc
        locked_options_by_rev[rev.pk] = updated_opts

    if changed_fields or options_changed:
        modified_revs_in_call.add(rev.pk)
        record_event(
            actor,
            "assessments.questionrevision.updated",
            rev,
            before=before_rev,
            after={
                **audit_snapshot(rev),
                "changed_fields": changed_fields,
                "content_updated": True,
                "options_updated": options_changed,
            },
        )
    return rev


def _sync_assessment_questions(
    actor,
    version,
    assessment,
    section_key,
    existing_items,
    parsed_questions,
    *,
    locked_questions,
    locked_revisions,
    locked_options_by_rev,
    attached_rev_ids_in_version,
    modified_revs_in_call,
    using,
):
    resolved_items = []
    for q_idx, q_data in enumerate(parsed_questions, start=1):
        rev = _resolve_question_revision(
            actor,
            version,
            section_key,
            q_idx,
            q_data,
            locked_questions=locked_questions,
            locked_revisions=locked_revisions,
            locked_options_by_rev=locked_options_by_rev,
            attached_rev_ids_in_version=attached_rev_ids_in_version,
            modified_revs_in_call=modified_revs_in_call,
            using=using,
        )
        if assessment.kind == Assessment.Kind.QUIZ and rev.question_type not in QUIZ_QUESTION_TYPES:
            raise AssessmentBuilderError({
                section_key: [f"Question {q_idx}: Module quizzes support only single choice and true/false."],
            })
        resolved_items.append((q_idx, rev, q_data))

    existing_by_id = {item.pk: item for item in existing_items}
    unmatched_existing = list(existing_items)
    matched_specs = []
    used_existing_ids = set()

    for pos, (q_idx, rev, q_data) in enumerate(resolved_items, start=1):
        item_id = q_data["id"]
        matched = None
        if item_id is not None:
            if item_id not in existing_by_id:
                raise AssessmentBuilderError({
                    section_key: [f"Question {q_idx}: Referenced assessment question item does not exist."],
                })
            candidate = existing_by_id[item_id]
            candidate_question_id = locked_revisions[candidate.question_revision_id].question_id
            if candidate.pk not in used_existing_ids and candidate_question_id == rev.question_id:
                matched = candidate
        if matched is None:
            for candidate in unmatched_existing:
                if candidate.pk not in used_existing_ids and candidate.question_revision_id == rev.pk:
                    matched = candidate
                    break
        if matched is None:
            for candidate in unmatched_existing:
                if (
                    candidate.pk not in used_existing_ids
                    and locked_revisions[candidate.question_revision_id].question_id == rev.question_id
                ):
                    matched = candidate
                    break
        if matched is not None:
            used_existing_ids.add(matched.pk)
        matched_specs.append((matched, {
            "position": pos,
            "question_revision": rev,
            "points": q_data["points"],
            "evaluation_criteria": q_data["evaluation_criteria"],
            "minimum_passing_points": q_data["minimum_passing_points"],
        }))

    removed_items = [item for item in existing_items if item.pk not in used_existing_ids]
    if removed_items:
        _require_perm(actor, "assessments.change_assessmentquestion")
        for item in removed_items:
            before = audit_snapshot(item)
            record_event(actor, "assessments.assessmentquestion.deleted", item, before=before, after={})
            item.delete(using=using)

    retained_specs = [(item, values) for item, values in matched_specs if item is not None]
    occupied_positions = {item.position for item, _ in retained_specs}
    needs_two_phase = any(item.position != values["position"] for item, values in retained_specs) or any(
        values["position"] in occupied_positions for item, values in matched_specs if item is None
    )

    before_snapshots = {item.pk: audit_snapshot(item) for item, _ in retained_specs}
    changed_retained_fields = {}
    for item, values in retained_specs:
        changed = []
        for field, value in values.items():
            if field == "question_revision":
                if item.question_revision_id != value.pk:
                    changed.append(field)
            elif getattr(item, field) != value:
                changed.append(field)
        if changed:
            changed_retained_fields[item.pk] = changed

    if needs_two_phase and retained_specs:
        _require_perm(actor, "assessments.change_assessmentquestion")
        for offset, (item, _) in enumerate(retained_specs, start=1):
            item.position = _TEMP_POSITION_OFFSET + offset
            item.save(using=using)

    for item, values in matched_specs:
        if item is None:
            _require_perm(actor, "assessments.add_assessmentquestion")
            created = AssessmentQuestion(assessment=assessment, **values)
            created.save(using=using)
            record_event(
                actor,
                "assessments.assessmentquestion.created",
                created,
                after=audit_snapshot(created),
            )
        elif item.pk in changed_retained_fields or needs_two_phase:
            _require_perm(actor, "assessments.change_assessmentquestion")
            for field, value in values.items():
                setattr(item, field, value)
            item.save(using=using)
            if item.pk in changed_retained_fields:
                record_event(
                    actor,
                    "assessments.assessmentquestion.updated",
                    item,
                    before=before_snapshots[item.pk],
                    after={
                        **audit_snapshot(item),
                        "changed_fields": changed_retained_fields[item.pk],
                    },
                )


def sync_version_assessments_locked(
    actor,
    version,
    module_map,
    final_payload,
    quiz_payloads_by_key=None,
    *,
    require_complete=False,
    using=None,
):
    """Synchronize final assessment and module quizzes on an already-locked draft TrainingVersion."""
    if not actor or not getattr(actor, "is_authenticated", False) or not getattr(actor, "is_active", False):
        raise PermissionDenied
    using = using or getattr(version._state, "db", None) or router.db_for_write(type(version), instance=version)
    if not transaction.get_connection(using).in_atomic_block:
        raise TransactionManagementError("Assessment synchronization requires an active atomic transaction.")
    if version.status != version.Status.DRAFT:
        raise AssessmentBuilderError({"__all__": ["Published or retired training versions cannot be modified."]})

    parsed_final, parsed_quizzes = _validate_and_parse_all(
        final_payload,
        quiz_payloads_by_key,
        require_complete=require_complete,
    )

    module_errors = {}
    quiz_targets = []
    for key, quiz_data in parsed_quizzes.items():
        module = module_map.get(key)
        if module is None:
            module_errors[f"quiz_{key}"] = ["Quiz references an unknown module."]
            continue
        if module.training_version_id != version.pk:
            module_errors[f"quiz_{key}"] = ["Quiz module does not belong to this training version."]
            continue
        quiz_targets.append((key, module, quiz_data))
    if module_errors:
        raise AssessmentBuilderError(module_errors)
    quiz_targets.sort(key=lambda entry: (entry[1].position, entry[1].pk or 0))

    # Canonical Lock Order: Assessments -> AssessmentQuestions -> Questions -> QuestionRevisions -> QuestionOptions
    existing_assessments = list(
        Assessment.objects.using(using)
        .select_for_update()
        .filter(training_version=version)
        .order_by("pk")
    )
    existing_assessment_ids = [assessment.pk for assessment in existing_assessments]
    existing_items = (
        list(
            AssessmentQuestion.objects.using(using)
            .select_for_update()
            .filter(assessment_id__in=existing_assessment_ids)
            .order_by("pk")
        )
        if existing_assessment_ids
        else []
    )

    items_by_assessment = defaultdict(list)
    attached_rev_ids_in_version = set()
    for item in existing_items:
        items_by_assessment[item.assessment_id].append(item)
        attached_rev_ids_in_version.add(item.question_revision_id)

    payload_rev_refs = []
    payload_question_ids = set()
    if parsed_final is not None:
        for q_idx, q in enumerate(parsed_final["questions"], start=1):
            if q["question_revision_id"] is not None:
                payload_rev_refs.append(("final_assessment", q_idx, q["question_revision_id"], q["question_id"]))
            if q["question_id"] is not None:
                payload_question_ids.add(q["question_id"])
    for key, _, quiz_data in quiz_targets:
        section_key = f"quiz_{key}"
        for q_idx, q in enumerate(quiz_data["questions"], start=1):
            if q["question_revision_id"] is not None:
                payload_rev_refs.append((section_key, q_idx, q["question_revision_id"], q["question_id"]))
            if q["question_id"] is not None:
                payload_question_ids.add(q["question_id"])

    all_rev_ids = set(attached_rev_ids_in_version) | {ref[2] for ref in payload_rev_refs}
    rev_question_pairs = (
        dict(
            QuestionRevision.objects.using(using)
            .filter(pk__in=sorted(all_rev_ids))
            .values_list("pk", "question_id")
        )
        if all_rev_ids
        else {}
    )

    ref_errors = defaultdict(list)
    for section_key, q_idx, rev_id, expected_q_id in payload_rev_refs:
        if rev_id not in rev_question_pairs:
            ref_errors[section_key].append(f"Question {q_idx}: Referenced question revision does not exist.")
        elif expected_q_id is not None and rev_question_pairs[rev_id] != expected_q_id:
            ref_errors[section_key].append(f"Question {q_idx}: Question ID does not match the selected revision.")
    if ref_errors:
        raise AssessmentBuilderError(dict(ref_errors))

    all_question_ids = set(rev_question_pairs.values()) | payload_question_ids
    locked_questions = (
        {
            q.pk: q
            for q in Question.objects.using(using)
            .select_for_update()
            .filter(pk__in=sorted(all_question_ids))
            .order_by("pk")
        }
        if all_question_ids
        else {}
    )
    locked_revisions = (
        {
            r.pk: r
            for r in QuestionRevision.objects.using(using)
            .select_for_update()
            .filter(pk__in=sorted(all_rev_ids))
            .order_by("pk")
        }
        if all_rev_ids
        else {}
    )
    locked_options_by_rev = defaultdict(list)
    if all_rev_ids:
        for opt in (
            QuestionOption.objects.using(using)
            .select_for_update()
            .filter(question_revision_id__in=sorted(all_rev_ids))
            .order_by("pk")
        ):
            locked_options_by_rev[opt.question_revision_id].append(opt)
        for rev_id in locked_options_by_rev:
            locked_options_by_rev[rev_id].sort(key=lambda o: (o.position, o.pk))

    existing_final = next((a for a in existing_assessments if a.kind == Assessment.Kind.FINAL), None)
    existing_quizzes_by_module_id = {
        a.module_id: a for a in existing_assessments if a.kind == Assessment.Kind.QUIZ
    }

    if parsed_final is not None and parsed_final["id"] is not None:
        if existing_final is None or parsed_final["id"] != existing_final.pk:
            raise AssessmentBuilderError({
                "final_assessment": ["Referenced final assessment does not belong to this training version."],
            })
    for key, module, quiz_data in quiz_targets:
        existing_quiz = existing_quizzes_by_module_id.get(module.pk)
        if quiz_data["id"] is not None:
            if existing_quiz is None or quiz_data["id"] != existing_quiz.pk:
                raise AssessmentBuilderError({
                    f"quiz_{key}": ["Referenced module quiz does not belong to this module and version."],
                })

    # Validate duplicate Question references and inactive/unfrozen bank references before writes.
    def _validate_section_question_refs(section_key, parsed_assessment, existing_assessment):
        attached_in_assessment = (
            {item.question_revision_id for item in items_by_assessment.get(existing_assessment.pk, ())}
            if existing_assessment is not None
            else set()
        )
        attached_question_ids = {locked_revisions[rid].question_id for rid in attached_in_assessment}
        seen_questions = set()
        for q_idx, q_data in enumerate(parsed_assessment["questions"], start=1):
            rev_id = q_data["question_revision_id"]
            if rev_id is None:
                continue
            rev = locked_revisions[rev_id]
            question = locked_questions[rev.question_id]
            if question.pk in seen_questions:
                ref_errors[section_key].append(
                    f"Question {q_idx}: An assessment cannot contain multiple revisions of the same question."
                )
            seen_questions.add(question.pk)

            already_in_version = rev.pk in attached_rev_ids_in_version
            already_in_assessment = rev.pk in attached_in_assessment or question.pk in attached_question_ids
            if not already_in_version:
                if rev.status != QuestionRevision.Status.FROZEN:
                    ref_errors[section_key].append(
                        f"Question {q_idx}: Question bank selections must reference a frozen revision."
                    )
                if not question.is_active:
                    ref_errors[section_key].append(
                        f"Question {q_idx}: Inactive questions cannot be added to an assessment."
                    )
            elif not question.is_active:
                if require_complete:
                    ref_errors[section_key].append(
                        f"Question {q_idx}: New publications cannot use inactive questions."
                    )
                elif not already_in_assessment:
                    ref_errors[section_key].append(
                        f"Question {q_idx}: Inactive questions cannot be added to an assessment."
                    )

    if parsed_final is not None:
        _validate_section_question_refs("final_assessment", parsed_final, existing_final)
    for key, module, quiz_data in quiz_targets:
        _validate_section_question_refs(f"quiz_{key}", quiz_data, existing_quizzes_by_module_id.get(module.pk))
    if ref_errors:
        raise AssessmentBuilderError(dict(ref_errors))

    # Leaves-first delete of removed assessments (FINAL if removed, or QUIZes on modules without quizzes).
    target_quiz_module_ids = {module.pk for _, module, _ in quiz_targets}
    removed_assessments = []
    if parsed_final is None and existing_final is not None:
        removed_assessments.append(existing_final)
    for module_id, quiz in existing_quizzes_by_module_id.items():
        if module_id not in target_quiz_module_ids:
            removed_assessments.append(quiz)

    for removed in removed_assessments:
        removed_items = items_by_assessment.get(removed.pk, [])
        if removed_items:
            _require_perm(actor, "assessments.change_assessmentquestion")
            for item in removed_items:
                before = audit_snapshot(item)
                record_event(actor, "assessments.assessmentquestion.deleted", item, before=before, after={})
                item.delete(using=using)
        _require_perm(actor, "assessments.change_assessment")
        before_a = audit_snapshot(removed)
        record_event(actor, "assessments.assessment.deleted", removed, before=before_a, after={})
        removed.delete(using=using)

    synced_assessments = []
    modified_revs_in_call = set()

    # Sync FINAL assessment
    if parsed_final is not None:
        if existing_final is None:
            _require_perm(actor, "assessments.add_assessment")
            final_obj = Assessment(
                training_version=version,
                module=None,
                kind=Assessment.Kind.FINAL,
                title=parsed_final["title"],
                sequence=1,
                pass_percentage=parsed_final["pass_percentage"],
                max_attempts=parsed_final["max_attempts"],
                time_limit_minutes=parsed_final["time_limit_minutes"],
                is_required=True,
                shuffle_questions=parsed_final["shuffle_questions"],
                shuffle_options=parsed_final["shuffle_options"],
            )
            final_obj.save(using=using)
            record_event(actor, "assessments.assessment.created", final_obj, after=audit_snapshot(final_obj))
            existing_final_items = []
        else:
            final_obj = existing_final
            before_final = audit_snapshot(final_obj)
            changed_fields = []
            for field in (
                "title",
                "pass_percentage",
                "max_attempts",
                "time_limit_minutes",
                "shuffle_questions",
                "shuffle_options",
            ):
                if getattr(final_obj, field) != parsed_final[field]:
                    changed_fields.append(field)
            if not final_obj.is_required:
                changed_fields.append("is_required")
            if changed_fields:
                _require_perm(actor, "assessments.change_assessment")
                final_obj.title = parsed_final["title"]
                final_obj.pass_percentage = parsed_final["pass_percentage"]
                final_obj.max_attempts = parsed_final["max_attempts"]
                final_obj.time_limit_minutes = parsed_final["time_limit_minutes"]
                final_obj.is_required = True
                final_obj.shuffle_questions = parsed_final["shuffle_questions"]
                final_obj.shuffle_options = parsed_final["shuffle_options"]
                final_obj.save(using=using)
                record_event(
                    actor,
                    "assessments.assessment.updated",
                    final_obj,
                    before=before_final,
                    after={**audit_snapshot(final_obj), "changed_fields": changed_fields},
                )
            existing_final_items = items_by_assessment.get(final_obj.pk, [])

        _sync_assessment_questions(
            actor,
            version,
            final_obj,
            "final_assessment",
            existing_final_items,
            parsed_final["questions"],
            locked_questions=locked_questions,
            locked_revisions=locked_revisions,
            locked_options_by_rev=locked_options_by_rev,
            attached_rev_ids_in_version=attached_rev_ids_in_version,
            modified_revs_in_call=modified_revs_in_call,
            using=using,
        )
        synced_assessments.append(final_obj)

    # Sync QUIZ assessments with two-phase sequence update
    retained_quiz_entries = []
    new_quiz_entries = []
    for target_seq, (key, module, quiz_data) in enumerate(quiz_targets, start=1):
        existing_quiz = existing_quizzes_by_module_id.get(module.pk)
        if existing_quiz is not None:
            if not quiz_data["is_required_provided"]:
                quiz_data["is_required"] = existing_quiz.is_required
            retained_quiz_entries.append((target_seq, key, module, quiz_data, existing_quiz))
        else:
            new_quiz_entries.append((target_seq, key, module, quiz_data))

    occupied_quiz_seqs = {existing_quiz.sequence for _, _, _, _, existing_quiz in retained_quiz_entries}
    needs_quiz_two_phase = any(
        existing_quiz.sequence != target_seq for target_seq, _, _, _, existing_quiz in retained_quiz_entries
    ) or any(target_seq in occupied_quiz_seqs for target_seq, _, _, _ in new_quiz_entries)

    quiz_before_snapshots = {
        existing_quiz.pk: audit_snapshot(existing_quiz)
        for _, _, _, _, existing_quiz in retained_quiz_entries
    }
    quiz_changed_fields = {}
    for target_seq, _, _, quiz_data, existing_quiz in retained_quiz_entries:
        changed = []
        for field in (
            "title",
            "pass_percentage",
            "max_attempts",
            "time_limit_minutes",
            "is_required",
            "shuffle_questions",
            "shuffle_options",
        ):
            if getattr(existing_quiz, field) != quiz_data[field]:
                changed.append(field)
        if existing_quiz.sequence != target_seq:
            changed.append("sequence")
        if changed:
            quiz_changed_fields[existing_quiz.pk] = changed

    if needs_quiz_two_phase and retained_quiz_entries:
        _require_perm(actor, "assessments.change_assessment")
        for offset, (_, _, _, _, existing_quiz) in enumerate(retained_quiz_entries, start=1):
            existing_quiz.sequence = _TEMP_POSITION_OFFSET + offset
            existing_quiz.save(using=using)

    ordered_quiz_targets = [
        (target_seq, key, module, quiz_data, existing_quizzes_by_module_id.get(module.pk))
        for target_seq, (key, module, quiz_data) in enumerate(quiz_targets, start=1)
    ]
    for target_seq, key, module, quiz_data, existing_quiz in ordered_quiz_targets:
        if existing_quiz is None:
            _require_perm(actor, "assessments.add_assessment")
            quiz_obj = Assessment(
                training_version=version,
                module=module,
                kind=Assessment.Kind.QUIZ,
                title=quiz_data["title"],
                sequence=target_seq,
                pass_percentage=quiz_data["pass_percentage"],
                max_attempts=quiz_data["max_attempts"],
                time_limit_minutes=quiz_data["time_limit_minutes"],
                is_required=quiz_data["is_required"],
                shuffle_questions=quiz_data["shuffle_questions"],
                shuffle_options=quiz_data["shuffle_options"],
            )
            quiz_obj.save(using=using)
            record_event(actor, "assessments.assessment.created", quiz_obj, after=audit_snapshot(quiz_obj))
            existing_quiz_items = []
        else:
            quiz_obj = existing_quiz
            if quiz_obj.pk in quiz_changed_fields or needs_quiz_two_phase:
                _require_perm(actor, "assessments.change_assessment")
                quiz_obj.title = quiz_data["title"]
                quiz_obj.sequence = target_seq
                quiz_obj.pass_percentage = quiz_data["pass_percentage"]
                quiz_obj.max_attempts = quiz_data["max_attempts"]
                quiz_obj.time_limit_minutes = quiz_data["time_limit_minutes"]
                quiz_obj.is_required = quiz_data["is_required"]
                quiz_obj.shuffle_questions = quiz_data["shuffle_questions"]
                quiz_obj.shuffle_options = quiz_data["shuffle_options"]
                quiz_obj.save(using=using)
                if quiz_obj.pk in quiz_changed_fields:
                    record_event(
                        actor,
                        "assessments.assessment.updated",
                        quiz_obj,
                        before=quiz_before_snapshots[quiz_obj.pk],
                        after={**audit_snapshot(quiz_obj), "changed_fields": quiz_changed_fields[quiz_obj.pk]},
                    )
            existing_quiz_items = items_by_assessment.get(quiz_obj.pk, [])

        _sync_assessment_questions(
            actor,
            version,
            quiz_obj,
            f"quiz_{key}",
            existing_quiz_items,
            quiz_data["questions"],
            locked_questions=locked_questions,
            locked_revisions=locked_revisions,
            locked_options_by_rev=locked_options_by_rev,
            attached_rev_ids_in_version=attached_rev_ids_in_version,
            modified_revs_in_call=modified_revs_in_call,
            using=using,
        )
        synced_assessments.append(quiz_obj)

    return synced_assessments


def freeze_version_draft_revisions(actor, version, *, using=None):
    """Validate and freeze all draft QuestionRevisions attached to a TrainingVersion."""
    using = using or getattr(version._state, "db", None) or router.db_for_write(type(version), instance=version)
    if not transaction.get_connection(using).in_atomic_block:
        raise TransactionManagementError("Freezing draft question revisions requires an active atomic transaction.")

    assessments = list(
        Assessment.objects.using(using)
        .select_for_update()
        .filter(training_version=version)
        .order_by("pk")
    )
    if not assessments:
        return 0
    assessment_ids = [assessment.pk for assessment in assessments]
    items = list(
        AssessmentQuestion.objects.using(using)
        .select_for_update()
        .filter(assessment_id__in=assessment_ids)
        .order_by("pk")
    )
    if not items:
        return 0

    rev_ids = sorted({item.question_revision_id for item in items})
    rev_question_pairs = dict(
        QuestionRevision.objects.using(using)
        .filter(pk__in=rev_ids)
        .values_list("pk", "question_id")
    )
    question_ids = sorted(set(rev_question_pairs.values()))
    locked_questions = {
        q.pk: q
        for q in Question.objects.using(using)
        .select_for_update()
        .filter(pk__in=question_ids)
        .order_by("pk")
    }
    locked_revisions = list(
        QuestionRevision.objects.using(using)
        .select_for_update()
        .filter(pk__in=rev_ids)
        .order_by("pk")
    )

    draft_revisions = [rev for rev in locked_revisions if rev.status == QuestionRevision.Status.DRAFT]
    if not draft_revisions:
        return 0

    actor = require_lifecycle_permission(actor, "assessments.change_questionrevision", using=using)

    draft_rev_ids = [rev.pk for rev in draft_revisions]
    options_by_rev = defaultdict(list)
    for opt in (
        QuestionOption.objects.using(using)
        .select_for_update()
        .filter(question_revision_id__in=draft_rev_ids)
        .order_by("pk")
    ):
        options_by_rev[opt.question_revision_id].append(opt)

    assessments_by_id = {a.pk: a for a in assessments}
    section_for_rev = {}
    for item in items:
        assessment = assessments_by_id[item.assessment_id]
        section_for_rev.setdefault(
            item.question_revision_id,
            "final_assessment" if assessment.kind == Assessment.Kind.FINAL else f"quiz_{assessment.module_id}",
        )

    freeze_errors = defaultdict(list)
    for rev in draft_revisions:
        section_key = section_for_rev.get(rev.pk, "__all__")
        question = locked_questions.get(rev.question_id)
        if question is None or not question.is_active:
            freeze_errors[section_key].append("New publications cannot use inactive questions.")
            continue
        try:
            validate_freezable_prompt(rev.prompt)
            validate_freezable_options(rev.question_type, options_by_rev.get(rev.pk, []))
        except ValidationError as exc:
            freeze_errors[section_key].extend(exc.messages)
    if freeze_errors:
        raise AssessmentBuilderError(dict(freeze_errors))

    frozen_at = timezone.now()
    frozen_count = 0
    for rev in draft_revisions:
        before = audit_snapshot(rev)
        rev.status = QuestionRevision.Status.FROZEN
        rev.frozen_at = frozen_at
        try:
            rev.save(using=using)
        except ValidationError as exc:
            section_key = section_for_rev.get(rev.pk, "__all__")
            raise AssessmentBuilderError({section_key: _flatten_messages(exc)}) from exc
        record_event(
            actor,
            "assessments.questionrevision.frozen",
            rev,
            before=before,
            after=audit_snapshot(rev),
        )
        frozen_count += 1
    return frozen_count


def clone_version_assessments(actor, source_version, target_version, module_clone_map, *, using=None):
    """Clone assessments and pinned revisions, returning old-to-new assessment and item IDs."""
    if not actor or not getattr(actor, "is_authenticated", False) or not getattr(actor, "is_active", False):
        raise PermissionDenied
    using = using or getattr(target_version._state, "db", None) or router.db_for_write(type(target_version), instance=target_version)
    if not transaction.get_connection(using).in_atomic_block:
        raise TransactionManagementError("Cloning assessments requires an active atomic transaction.")
    if target_version.status != target_version.Status.DRAFT:
        raise AssessmentBuilderError({"__all__": ["Target version must be a draft when cloning assessments."]})

    source_assessments = list(
        Assessment.objects.using(using)
        .select_for_update()
        .filter(training_version=source_version)
        .order_by("pk")
    )
    if not source_assessments:
        return {}, {}

    source_ids = [assessment.pk for assessment in source_assessments]
    source_items = list(
        AssessmentQuestion.objects.using(using)
        .select_for_update()
        .select_related("question_revision")
        .filter(assessment_id__in=source_ids)
        .order_by("pk")
    )
    items_by_assessment = defaultdict(list)
    for item in source_items:
        items_by_assessment[item.assessment_id].append(item)
    for assessment_id in items_by_assessment:
        items_by_assessment[assessment_id].sort(key=lambda item: (item.position, item.pk))

    _require_perm(actor, "assessments.add_assessment")
    if source_items:
        _require_perm(actor, "assessments.add_assessmentquestion")

    source_assessments.sort(key=lambda assessment: (0 if assessment.kind == Assessment.Kind.FINAL else 1, assessment.sequence, assessment.pk))
    assessment_ids = {}
    item_ids = {}
    for src_assessment in source_assessments:
        if src_assessment.kind == Assessment.Kind.QUIZ:
            target_module = module_clone_map.get(src_assessment.module_id)
            if target_module is None:
                raise AssessmentBuilderError({
                    f"quiz_{src_assessment.module_id}": ["Target cloned module is missing for quiz."],
                })
        else:
            target_module = None

        cloned_assessment = Assessment(
            training_version=target_version,
            module=target_module,
            kind=src_assessment.kind,
            title=src_assessment.title,
            sequence=src_assessment.sequence,
            pass_percentage=src_assessment.pass_percentage,
            max_attempts=src_assessment.max_attempts,
            time_limit_minutes=src_assessment.time_limit_minutes,
            is_required=src_assessment.is_required,
            shuffle_questions=src_assessment.shuffle_questions,
            shuffle_options=src_assessment.shuffle_options,
        )
        cloned_assessment.save(using=using)
        assessment_ids[src_assessment.pk] = cloned_assessment.pk
        record_event(
            actor,
            "assessments.assessment.created",
            cloned_assessment,
            after={
                **audit_snapshot(cloned_assessment),
                "cloned_from_assessment_id": src_assessment.pk,
            },
        )
        for src_item in items_by_assessment.get(src_assessment.pk, ()):
            cloned_item = AssessmentQuestion(
                assessment=cloned_assessment,
                question_revision=src_item.question_revision,
                position=src_item.position,
                points=src_item.points,
                evaluation_criteria=src_item.evaluation_criteria,
                minimum_passing_points=src_item.minimum_passing_points,
            )
            cloned_item.save(using=using)
            item_ids[src_item.pk] = cloned_item.pk
            record_event(
                actor,
                "assessments.assessmentquestion.created",
                cloned_item,
                after={
                    **audit_snapshot(cloned_item),
                    "cloned_from_assessment_question_id": src_item.pk,
                },
            )
    return assessment_ids, item_ids


def _serialize_assessment(assessment):
    questions = []
    for item in assessment.questions.all():
        rev = item.question_revision
        question = rev.question
        options = sorted(rev.options.all(), key=lambda opt: (opt.position, opt.pk))
        questions.append({
            "id": item.pk,
            "position": item.position,
            "points": str(item.points),
            "evaluation_criteria": item.evaluation_criteria,
            "minimum_passing_points": (
                str(item.minimum_passing_points) if item.minimum_passing_points is not None else None
            ),
            "question_id": rev.question_id,
            "question_revision_id": rev.pk,
            "code": question.code,
            "topic": question.topic,
            "revision_number": rev.revision_number,
            "revision_status": rev.status,
            "is_frozen": rev.status == QuestionRevision.Status.FROZEN,
            "is_active": question.is_active,
            "question_type": rev.question_type,
            "question_type_label": rev.get_question_type_display(),
            "prompt": rev.prompt,
            "explanation": rev.explanation,
            "options": [
                {
                    "id": opt.pk,
                    "position": opt.position,
                    "text": opt.text,
                    "is_correct": opt.is_correct,
                }
                for opt in options
            ],
        })
    return {
        "id": assessment.pk,
        "kind": assessment.kind,
        "module_id": assessment.module_id,
        "title": assessment.title,
        "sequence": assessment.sequence,
        "pass_percentage": str(assessment.pass_percentage),
        "max_attempts": assessment.max_attempts,
        "time_limit_minutes": assessment.time_limit_minutes,
        "is_required": assessment.is_required,
        "shuffle_questions": assessment.shuffle_questions,
        "shuffle_options": assessment.shuffle_options,
        "questions": questions,
    }


def serialize_version_assessments_for_builder(version):
    """Serialize a TrainingVersion's final assessment and module quizzes for the builder."""
    if not getattr(version, "pk", None):
        return {
            "final_assessment": None,
            "quizzes_by_module_id": {},
        }
    items_prefetch = Prefetch(
        "questions",
        queryset=AssessmentQuestion.objects.select_related("question_revision__question")
        .prefetch_related("question_revision__options")
        .order_by("position", "pk"),
    )
    assessments = list(
        Assessment.objects.filter(training_version=version)
        .prefetch_related(items_prefetch)
        .order_by("kind", "sequence", "pk")
    )
    final_assessment = None
    quizzes_by_module_id = {}
    for assessment in assessments:
        serialized = _serialize_assessment(assessment)
        if assessment.kind == Assessment.Kind.FINAL:
            final_assessment = serialized
        elif assessment.kind == Assessment.Kind.QUIZ and assessment.module_id is not None:
            quizzes_by_module_id[assessment.module_id] = serialized
    return {
        "final_assessment": final_assessment,
        "quizzes_by_module_id": quizzes_by_module_id,
    }


def build_question_bank_picker_items(*, limit=100):
    """Return active frozen objective question revisions for bank reuse without answer keys."""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        return []
    revisions = (
        QuestionRevision.objects.filter(
            status=QuestionRevision.Status.FROZEN,
            question__is_active=True,
        )
        .select_related("question")
        .annotate(option_count=Count("options"))
        .order_by("question__code", "-revision_number", "pk")[:limit]
    )
    return [
        {
            "revision_id": rev.pk,
            "question_id": rev.question_id,
            "code": rev.question.code,
            "topic": rev.question.topic,
            "revision_number": rev.revision_number,
            "question_type": rev.question_type,
            "question_type_label": rev.get_question_type_display(),
            "prompt": rev.prompt,
            "option_count": rev.option_count,
        }
        for rev in revisions
    ]


def _scrub_preview_node(node):
    if isinstance(node, list):
        return [_scrub_preview_node(item) for item in node]
    if isinstance(node, tuple):
        return tuple(_scrub_preview_node(item) for item in node)
    if isinstance(node, dict):
        cleaned = {}
        for key, value in node.items():
            if key in _SENSITIVE_PREVIEW_KEYS:
                continue
            cleaned[key] = _scrub_preview_node(value)
        return cleaned
    return node


def scrub_assessment_for_learner_preview(assessment_data):
    """Deep-copy serialized assessments and strip all answer-key and explanation fields."""
    return _scrub_preview_node(copy.deepcopy(assessment_data))
