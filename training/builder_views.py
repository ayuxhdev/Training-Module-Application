"""Website views for the unified training builder, cloning, and learner-safe preview."""

import copy
from decimal import Decimal
import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View
from django.views.decorators.http import require_GET

from accounts.website_access import website_account_is_eligible

from .builder_forms import get_builder_metadata, parse_builder_request
from .builder_services import (
    BuilderConflictError,
    BuilderPermissionError,
    BuilderValidationError,
    build_course_preview_context,
    build_empty_builder_state,
    builder_publication_revision,
    clone_published_version_to_draft,
    load_builder_state,
    parse_bool_value,
    publish_builder_version,
    resolve_training_builder_target,
    save_builder_draft,
)
from .models import Lesson, Training, TrainingVersion
from .video_uploads import VideoStorageUnavailable

_VIDEO_STORAGE_UNAVAILABLE_MESSAGE = (
    "Video storage is unavailable. Contact your administrator and try again."
)
_SENSITIVE_PREVIEW_KEYS = frozenset({
    "is_correct",
    "explanation",
    "correct_option",
    "correct_option_id",
    "correct_option_ids",
    "answer_key",
    "question_bank",
})
_VALID_SUBMIT_ACTIONS = ("save_draft", "preview", "publish")


def _require_builder_access(user, permissions):
    if not website_account_is_eligible(user):
        raise PermissionDenied
    if permissions and not user.has_perms(permissions):
        raise PermissionDenied


class BuilderAccessMixin(LoginRequiredMixin, PermissionRequiredMixin):
    """Enforce authentication, website account eligibility, and authoring permissions."""

    def handle_no_permission(self):
        if self.request.user.is_authenticated:
            raise PermissionDenied
        return super().handle_no_permission()

    def has_permission(self):
        return website_account_is_eligible(self.request.user) and super().has_permission()


def _coerce_label(value, fallback):
    text = str(value).strip()
    return text or fallback


def _flatten_nested_errors(prefix, node, summary, seen):
    if isinstance(node, dict):
        for key, val in node.items():
            label = prefix if key == "__all__" else f"{prefix} ({key})" if prefix else str(key)
            _flatten_nested_errors(label, val, summary, seen)
    elif isinstance(node, (list, tuple)):
        for item in node:
            _flatten_nested_errors(prefix, item, summary, seen)
    elif node is not None:
        text = str(node).strip()
        if not text:
            return
        formatted = f"{prefix}: {text}" if prefix else text
        if formatted not in seen:
            seen.add(formatted)
            summary.append(formatted)


def _extract_builder_errors(exc):
    """Extract ordered human-readable banner messages and structured section_errors."""
    summary = []
    seen = set()
    section_errors = getattr(exc, "section_errors", None)

    if isinstance(section_errors, dict):
        for msg in section_errors.get("non_field_errors") or []:
            _flatten_nested_errors("", msg, summary, seen)

        for section_key, section_label in (("training", "Training"), ("version", "Version")):
            sec = section_errors.get(section_key)
            if isinstance(sec, dict):
                for field, msgs in sec.items():
                    label = section_label if field == "__all__" else f"{section_label} › {field.replace('_', ' ')}"
                    _flatten_nested_errors(label, msgs, summary, seen)
            elif sec:
                _flatten_nested_errors(section_label, sec, summary, seen)

        modules_err = section_errors.get("modules")
        if isinstance(modules_err, dict):
            for mod_key, mod_val in modules_err.items():
                if mod_key == "__all__":
                    _flatten_nested_errors("Curriculum", mod_val, summary, seen)
                    continue
                mod_label = f"Module {int(mod_key) + 1}" if str(mod_key).isdigit() else f"Module {mod_key}"
                if isinstance(mod_val, dict):
                    for field, fval in mod_val.items():
                        if field == "lessons" and isinstance(fval, dict):
                            for lkey, lval in fval.items():
                                llabel = (
                                    f"{mod_label} › Lesson {int(lkey) + 1}"
                                    if str(lkey).isdigit()
                                    else f"{mod_label} › Lesson {lkey}"
                                )
                                if isinstance(lval, dict):
                                    for lf, lmsgs in lval.items():
                                        fl = llabel if lf == "__all__" else f"{llabel} › {lf.replace('_', ' ')}"
                                        _flatten_nested_errors(fl, lmsgs, summary, seen)
                                else:
                                    _flatten_nested_errors(llabel, lval, summary, seen)
                        elif field == "quiz":
                            _flatten_nested_errors(f"{mod_label} › Module quiz", fval, summary, seen)
                        else:
                            fl = mod_label if field == "__all__" else f"{mod_label} › {field.replace('_', ' ')}"
                            _flatten_nested_errors(fl, fval, summary, seen)
                else:
                    _flatten_nested_errors(mod_label, mod_val, summary, seen)

        final_err = section_errors.get("final_assessment")
        if final_err:
            _flatten_nested_errors("Final assessment", final_err, summary, seen)

    if not summary:
        if hasattr(exc, "error_dict"):
            for key, msgs in exc.error_dict.items():
                label = "" if key == "__all__" else key.replace("_", " ").capitalize()
                _flatten_nested_errors(label, [getattr(m, "message", str(m)) for m in msgs], summary, seen)
        elif hasattr(exc, "messages"):
            for msg in exc.messages:
                _flatten_nested_errors("", msg, summary, seen)
        else:
            _flatten_nested_errors("", str(exc), summary, seen)

    return summary, section_errors if isinstance(section_errors, dict) else {}


def _default_final_assessment():
    return {
        "id": None,
        "title": "Final Assessment",
        "pass_percentage": "100.00",
        "max_attempts": 3,
        "time_limit_minutes": None,
        "is_required": True,
        "shuffle_questions": True,
        "shuffle_options": True,
        "questions": [],
    }


def _normalize_question_for_ui(raw_q, prefix, index, bank_by_rev_id=None):
    q = dict(raw_q or {})
    q_id = q.get("id")
    rev_id = q.get("question_revision_id")
    bank_item = (bank_by_rev_id or {}).get(rev_id) if rev_id else None

    if not q.get("client_key"):
        q["client_key"] = f"aq-{q_id}" if q_id else f"q-{prefix}-{index}"

    if bank_item:
        q.setdefault("code", bank_item.get("code", ""))
        q.setdefault("topic", bank_item.get("topic", ""))
        q.setdefault("revision_number", bank_item.get("revision_number"))
        if not q.get("prompt"):
            q["prompt"] = bank_item.get("prompt", "")
        if not q.get("question_type"):
            q["question_type"] = bank_item.get("question_type", "SINGLE_CHOICE")

    rev_status = q.get("revision_status") or ("FROZEN" if bank_item else "DRAFT")
    is_frozen = bool(q.get("is_frozen") or rev_status == "FROZEN")
    q["revision_status"] = rev_status
    q["is_frozen"] = is_frozen
    if "use_bank_revision" not in q:
        q["use_bank_revision"] = is_frozen
    q["question_type"] = q.get("question_type") or "SINGLE_CHOICE"
    q["points"] = str(q.get("points") if q.get("points") not in (None, "") else "1.00")
    q["evaluation_criteria"] = q.get("evaluation_criteria") or ""
    q["minimum_passing_points"] = q.get("minimum_passing_points") if q.get("minimum_passing_points") is not None else ""
    q["prompt"] = q.get("prompt") or ""
    q["explanation"] = q.get("explanation") or ""
    q["code"] = q.get("code") or ""
    q["topic"] = q.get("topic") or ""

    options = []
    for opt_idx, opt in enumerate(q.get("options") or [], start=1):
        options.append({
            "id": opt.get("id"),
            "position": opt.get("position") or opt_idx,
            "text": opt.get("text") or "",
            "is_correct": bool(opt.get("is_correct")),
        })
    if not options and not is_frozen and q["question_type"] in ("SINGLE_CHOICE", "TRUE_FALSE", "MULTIPLE_CHOICE"):
        if q["question_type"] == "TRUE_FALSE":
            options = [
                {"id": None, "position": 1, "text": "True", "is_correct": True},
                {"id": None, "position": 2, "text": "False", "is_correct": False},
            ]
        else:
            options = [
                {"id": None, "position": 1, "text": "", "is_correct": True},
                {"id": None, "position": 2, "text": "", "is_correct": False},
            ]
    q["options"] = options
    q["has_loaded_options"] = len(options) > 0
    return q


def _normalize_quiz_for_ui(raw_quiz, mod_idx, bank_by_rev_id=None):
    if not isinstance(raw_quiz, dict):
        return {
            "enabled": False,
            "id": None,
            "title": "",
            "pass_percentage": "80.00",
            "max_attempts": 3,
            "time_limit_minutes": None,
            "is_required": False,
            "shuffle_questions": False,
            "shuffle_options": False,
            "questions": [],
        }
    quiz = dict(raw_quiz)
    quiz["enabled"] = bool(quiz.get("enabled", True))
    quiz["title"] = quiz.get("title") or ""
    quiz["pass_percentage"] = str(quiz.get("pass_percentage") if quiz.get("pass_percentage") not in (None, "") else "80.00")
    quiz["max_attempts"] = quiz.get("max_attempts") if quiz.get("max_attempts") not in (None, "") else 3
    try:
        quiz["is_required"] = parse_bool_value(quiz.get("is_required"), default=False)
    except ValueError:
        quiz["is_required"] = False
    quiz["shuffle_questions"] = bool(quiz.get("shuffle_questions", False))
    quiz["shuffle_options"] = bool(quiz.get("shuffle_options", False))
    quiz["questions"] = [
        _normalize_question_for_ui(q, f"quiz-{mod_idx}", idx + 1, bank_by_rev_id=bank_by_rev_id)
        for idx, q in enumerate(quiz.get("questions") or [])
    ]
    return quiz


def _lesson_client_key(lesson, mod_idx, lesson_idx):
    raw_key = str(lesson.get("client_key") or "").strip()
    if raw_key:
        return raw_key
    upload_key = str(lesson.get("video_upload_key") or "").strip()
    if upload_key.startswith("lesson_video_"):
        return upload_key[len("lesson_video_"):] or f"lesson-{mod_idx + 1}-{lesson_idx + 1}"
    if upload_key:
        return upload_key
    if lesson.get("id"):
        return f"lesson-{lesson['id']}"
    return f"lesson-{mod_idx + 1}-{lesson_idx + 1}"


def _json_safe(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


def _normalize_builder_state_for_ui(raw_state, *, section_errors=None, existing_state=None):
    state = copy.deepcopy(raw_state or {})
    state = _json_safe(state)
    section_errors = section_errors or {}

    training = dict(state.get("training") or {})
    training.setdefault("id", None)
    training.setdefault("code", "")
    training.setdefault("catalog_title", "")
    training.setdefault("description", "")
    training.setdefault("category", "")
    training["is_active"] = bool(training.get("is_active", True))
    training["target_job_role_ids"] = [int(pk) for pk in (training.get("target_job_role_ids") or []) if str(pk).isdigit()]
    training["errors"] = section_errors.get("training") or {}
    state["training"] = training

    version = dict(state.get("version") or {})
    version.setdefault("id", None)
    version.setdefault("version_number", 1)
    version.setdefault("status", TrainingVersion.Status.DRAFT)
    version.setdefault("is_editable", version["status"] == TrainingVersion.Status.DRAFT)
    version.setdefault("title", "")
    version.setdefault("description", "")
    version.setdefault("learning_objectives", "")
    version.setdefault("change_summary", "")
    version["delivery_type"] = version.get("delivery_type") or TrainingVersion.DeliveryType.DIGITAL
    version.setdefault("physical_delivery_notes", "")
    version.setdefault("attendance_required", False)
    version.setdefault("practical_evaluation_criteria", "")
    version.setdefault("practical_maximum_marks", "")
    version.setdefault("practical_passing_marks", "")
    lock_token = state.get("version_lock_token") or version.get("version_lock_token") or ""
    version["version_lock_token"] = lock_token
    version["errors"] = section_errors.get("version") or {}
    state["version"] = version
    state["version_lock_token"] = lock_token

    question_bank = list(state.get("question_bank") or [])
    state["question_bank"] = question_bank
    bank_by_rev_id = {
        item.get("revision_id"): item
        for item in question_bank
        if item.get("revision_id") is not None
    }

    existing_lessons_by_id = {}
    if existing_state:
        for emod in existing_state.get("modules") or []:
            for elesson in emod.get("lessons") or []:
                if elesson.get("id") is not None:
                    existing_lessons_by_id[elesson["id"]] = elesson

    module_errors = section_errors.get("modules") if isinstance(section_errors.get("modules"), dict) else {}
    normalized_modules = []
    for mod_idx, raw_mod in enumerate(state.get("modules") or []):
        mod = dict(raw_mod or {})
        mod["client_key"] = str(mod.get("client_key") or (f"module-{mod['id']}" if mod.get("id") else f"module-{mod_idx + 1}"))
        mod["title"] = mod.get("title") or ""
        mod["description"] = mod.get("description") or ""
        mod["position"] = mod.get("position") or (mod_idx + 1)

        mod_err = module_errors.get(str(mod_idx)) if isinstance(module_errors.get(str(mod_idx)), dict) else {}
        lessons_err_map = mod_err.get("lessons") if isinstance(mod_err.get("lessons"), dict) else {}

        lessons_out = []
        for l_idx, raw_lesson in enumerate(mod.get("lessons") or []):
            lesson = dict(raw_lesson or {})
            lesson["client_key"] = _lesson_client_key(lesson, mod_idx, l_idx)
            lesson["title"] = lesson.get("title") or ""
            lesson["position"] = lesson.get("position") or (l_idx + 1)
            lesson["content_type"] = lesson.get("content_type") or Lesson.ContentType.VIDEO
            lesson["body"] = lesson.get("body") or ""
            lesson["is_required"] = bool(lesson.get("is_required", True))
            lesson["minimum_watch_percent"] = str(
                lesson.get("minimum_watch_percent") if lesson.get("minimum_watch_percent") not in (None, "") else "90.00"
            )
            existing_lesson = existing_lessons_by_id.get(lesson.get("id"))
            if existing_lesson and lesson.get("keep_existing_video", True):
                lesson["has_video"] = bool(existing_lesson.get("has_video"))
                lesson["video_duration_seconds"] = existing_lesson.get("video_duration_seconds")
            else:
                lesson["has_video"] = bool(lesson.get("has_video"))
                lesson.setdefault("video_duration_seconds", None)
            lesson["keep_existing_video"] = bool(lesson.get("keep_existing_video", True))
            lesson["errors"] = lessons_err_map.get(str(l_idx)) if isinstance(lessons_err_map.get(str(l_idx)), dict) else {}
            lessons_out.append(lesson)

        mod["lessons"] = lessons_out
        mod["quiz"] = _normalize_quiz_for_ui(mod.get("quiz"), mod_idx, bank_by_rev_id=bank_by_rev_id)
        mod["errors"] = mod_err
        mod_error_messages = []
        for field_key, field_val in mod_err.items():
            if field_key == "lessons":
                continue
            prefix = "" if field_key == "__all__" else ("Module quiz" if field_key == "quiz" else field_key.replace("_", " ").capitalize())
            _flatten_nested_errors(prefix, field_val, mod_error_messages, set())
        mod["error_messages"] = mod_error_messages
        normalized_modules.append(mod)

    state["modules"] = normalized_modules

    raw_final = state.get("final_assessment")
    final_assessment = dict(raw_final) if isinstance(raw_final, dict) else _default_final_assessment()
    final_assessment.setdefault("id", None)
    final_assessment["title"] = final_assessment.get("title") or "Final Assessment"
    final_assessment["pass_percentage"] = str(
        final_assessment.get("pass_percentage")
        if final_assessment.get("pass_percentage") not in (None, "")
        else "100.00"
    )
    final_assessment["max_attempts"] = (
        final_assessment.get("max_attempts")
        if final_assessment.get("max_attempts") not in (None, "")
        else 3
    )
    final_assessment["is_required"] = True
    final_assessment["shuffle_questions"] = bool(final_assessment.get("shuffle_questions", False))
    final_assessment["shuffle_options"] = bool(final_assessment.get("shuffle_options", False))
    final_assessment["questions"] = [
        _normalize_question_for_ui(q, "final", idx + 1, bank_by_rev_id=bank_by_rev_id)
        for idx, q in enumerate(final_assessment.get("questions") or [])
    ]
    final_err = section_errors.get("final_assessment")
    final_assessment["errors"] = final_err if isinstance(final_err, dict) else {}
    state["final_assessment"] = final_assessment

    return state


def _preserve_submitted_state(request, base_state, *, parsed_payload=None, section_errors=None):
    """Preserve user-entered builder values across failed POST submissions."""
    merged = copy.deepcopy(base_state)
    payload = parsed_payload
    if payload is None:
        raw_json = request.POST.get("builder_payload")
        if raw_json:
            try:
                decoded = json.loads(raw_json)
                if isinstance(decoded, dict):
                    payload = decoded
            except (TypeError, ValueError):
                payload = None

    if isinstance(payload, dict):
        has_training = payload["has_training"] if "has_training" in payload else isinstance(payload.get("training"), dict)
        has_version = payload["has_version"] if "has_version" in payload else isinstance(payload.get("version"), dict)
        has_modules = payload["has_modules"] if "has_modules" in payload else ("modules" in payload)
        has_final = payload["has_final_assessment"] if "has_final_assessment" in payload else ("final_assessment" in payload)

        if has_training and isinstance(payload.get("training"), dict):
            merged["training"] = {**merged.get("training", {}), **payload["training"]}
        if has_version and isinstance(payload.get("version"), dict):
            merged["version"] = {**merged.get("version", {}), **payload["version"]}
        if has_modules:
            merged["modules"] = payload.get("modules") or []
        if has_final:
            merged["final_assessment"] = payload.get("final_assessment")
    else:
        t = merged.setdefault("training", {})
        v = merged.setdefault("version", {})
        if "code" in request.POST:
            t["code"] = request.POST.get("code", "")
        if "catalog_title" in request.POST:
            t["catalog_title"] = request.POST.get("catalog_title", "")
        if "category" in request.POST:
            t["category"] = request.POST.get("category", "")
        if "training_description" in request.POST:
            t["description"] = request.POST.get("training_description", "")
        if "is_active_present" in request.POST:
            t["is_active"] = "is_active" in request.POST
        if "target_job_role_ids_present" in request.POST:
            t["target_job_role_ids"] = [
                int(pk) for pk in request.POST.getlist("target_job_role_ids") if pk.isdigit()
            ]
        if "version_title" in request.POST:
            v["title"] = request.POST.get("version_title", "")
        if "version_description" in request.POST:
            v["description"] = request.POST.get("version_description", "")
        if "learning_objectives" in request.POST:
            v["learning_objectives"] = request.POST.get("learning_objectives", "")
        if "change_summary" in request.POST:
            v["change_summary"] = request.POST.get("change_summary", "")
        if "delivery_type" in request.POST:
            v["delivery_type"] = request.POST.get("delivery_type", TrainingVersion.DeliveryType.DIGITAL)
        for key in (
            "physical_delivery_notes", "practical_evaluation_criteria",
            "practical_maximum_marks", "practical_passing_marks",
        ):
            if key in request.POST:
                v[key] = request.POST[key]
        if "attendance_required_present" in request.POST:
            v["attendance_required"] = "attendance_required" in request.POST
        fa = merged.setdefault("final_assessment", _default_final_assessment())
        if not isinstance(fa, dict):
            fa = _default_final_assessment()
            merged["final_assessment"] = fa
        if "final_assessment_title" in request.POST:
            fa["title"] = request.POST.get("final_assessment_title", "")
        if "final_pass_percentage" in request.POST:
            fa["pass_percentage"] = request.POST.get("final_pass_percentage", "100.00")
        if "final_max_attempts" in request.POST:
            fa["max_attempts"] = request.POST.get("final_max_attempts", 3)
        if "final_time_limit_minutes" in request.POST:
            fa["time_limit_minutes"] = request.POST.get("final_time_limit_minutes") or None

    return _normalize_builder_state_for_ui(
        merged,
        section_errors=section_errors,
        existing_state=base_state,
    )


def _builder_template_context(
    request,
    *,
    builder_state,
    builder_mode,
    training=None,
    version=None,
    source_version=None,
    submit_url="",
    errors=None,
    section_errors=None,
    reselect_videos_notice=False,
    read_only_published_mode=False,
    read_only_version_mode=False,
    empty_training_entry_mode=False,
    publication_reload_url='',
):
    metadata = get_builder_metadata()
    attached_bank_ids = []
    final_q = (builder_state.get("final_assessment") or {}).get("questions") or []
    for item in final_q:
        if item.get("question_revision_id"):
            attached_bank_ids.append(item["question_revision_id"])

    return {
        "builder_state": builder_state,
        "builder_mode": builder_mode,
        "publication_reload_url": publication_reload_url,
        "publication_revision": (
            request.POST.get("publication_revision", "") if request.method == "POST"
            else builder_state.get("publication_revision", "")
        ),
        "training": training,
        "version": version,
        "source_version": source_version,
        "next_version_number": (source_version.version_number + 1) if source_version else 1,
        "submit_url": submit_url,
        "errors": errors or [],
        "section_errors": section_errors or {},
        "reselect_videos_notice": reselect_videos_notice,
        "read_only_published_mode": read_only_published_mode,
        "read_only_version_mode": read_only_version_mode,
        "empty_training_entry_mode": empty_training_entry_mode,
        "is_read_only": bool(read_only_published_mode or read_only_version_mode or empty_training_entry_mode),
        "can_publish": request.user.has_perm("training.change_trainingversion"),
        "can_clone_to_draft": request.user.has_perms(("training.add_trainingversion", "training.change_trainingversion")),
        "job_roles": metadata["job_roles"],
        "delivery_types": metadata["delivery_types"],
        "lesson_content_types": metadata["lesson_content_types"],
        "question_types": metadata["question_types"],
        "existing_categories": metadata["existing_categories"],
        "question_bank": builder_state.get("question_bank") or [],
        "attached_bank_ids": attached_bank_ids,
    }


def _strip_sensitive_preview_context(value):
    if isinstance(value, dict):
        return {
            key: _strip_sensitive_preview_context(val)
            for key, val in value.items()
            if key not in _SENSITIVE_PREVIEW_KEYS
        }
    if isinstance(value, list):
        return [_strip_sensitive_preview_context(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_strip_sensitive_preview_context(item) for item in value)
    return value


class CourseBuilderCreateView(BuilderAccessMixin, View):
    """Create a new Training + Draft v1 + Curriculum + Assessments in one builder flow."""

    permission_required = (
        "training.view_training",
        "training.add_training",
        "training.add_trainingversion",
    )

    def get(self, request):
        raw_state = build_empty_builder_state(include_question_bank=True)
        builder_state = _normalize_builder_state_for_ui(raw_state)
        context = _builder_template_context(
            request,
            builder_state=builder_state,
            builder_mode="create",
            submit_url=reverse("training:builder-create"),
        )
        return render(request, "training/course_builder.html", context)

    def post(self, request):
        submit_action = (request.POST.get("submit_action") or "").strip()
        if submit_action == "publish" and not request.user.has_perm("training.change_trainingversion"):
            raise PermissionDenied

        base_state = build_empty_builder_state(include_question_bank=True)
        parsed_payload = None
        uploaded_files = {}
        try:
            if submit_action not in _VALID_SUBMIT_ACTIONS:
                raise BuilderValidationError(
                    {"non_field_errors": ["Choose a valid builder action: Save draft, Save & Preview, or Publish."]}
                )
            parsed_payload, uploaded_files = parse_builder_request(request.POST, request.FILES)
            if submit_action == "save_draft":
                version = save_builder_draft(request.user, parsed_payload, uploaded_files=uploaded_files)
                messages.success(request, f"Saved draft {version.title} (v{version.version_number}).")
                return redirect("training:builder-version", version_pk=version.pk)
            if submit_action == "preview":
                version = save_builder_draft(request.user, parsed_payload, uploaded_files=uploaded_files)
                return redirect("training:builder-preview", version_pk=version.pk)

            version = publish_builder_version(
                request.user,
                payload=parsed_payload,
                uploaded_files=uploaded_files,
            )
            messages.success(request, f"Published {version.title} (v{version.version_number}).")
            return redirect("training:version-detail", pk=version.pk)
        except BuilderPermissionError:
            raise PermissionDenied from None
        except BuilderConflictError as exc:
            summary, section_errors = _extract_builder_errors(exc)
            preserved = _preserve_submitted_state(
                request, base_state, parsed_payload=parsed_payload, section_errors=section_errors,
            )
            context = _builder_template_context(
                request,
                builder_state=preserved,
                builder_mode="create",
                submit_url=reverse("training:builder-create"),
                errors=summary,
                section_errors=section_errors,
                reselect_videos_notice=bool(uploaded_files),
            )
            return render(request, "training/course_builder.html", context, status=409)
        except (BuilderValidationError, ValidationError) as exc:
            summary, section_errors = _extract_builder_errors(exc)
            preserved = _preserve_submitted_state(
                request, base_state, parsed_payload=parsed_payload, section_errors=section_errors,
            )
            context = _builder_template_context(
                request,
                builder_state=preserved,
                builder_mode="create",
                submit_url=reverse("training:builder-create"),
                errors=summary,
                section_errors=section_errors,
                reselect_videos_notice=bool(uploaded_files),
            )
            return render(request, "training/course_builder.html", context, status=400)
        except VideoStorageUnavailable:
            preserved = _preserve_submitted_state(request, base_state, parsed_payload=parsed_payload)
            context = _builder_template_context(
                request,
                builder_state=preserved,
                builder_mode="create",
                submit_url=reverse("training:builder-create"),
                errors=[_VIDEO_STORAGE_UNAVAILABLE_MESSAGE],
                reselect_videos_notice=bool(uploaded_files),
            )
            return render(request, "training/course_builder.html", context, status=503)


class CourseBuilderTrainingEntryView(BuilderAccessMixin, View):
    """Resolve an existing Training to its active draft or read-only clone/entry screen."""

    permission_required = ("training.view_training", "training.view_trainingversion")

    def get(self, request, training_pk):
        training = get_object_or_404(Training, pk=training_pk)
        target = resolve_training_builder_target(training)
        draft_version = target.get("draft_version")
        if draft_version is not None:
            return redirect("training:builder-version", version_pk=draft_version.pk)

        source_version = target.get("latest_published_version") or target.get("latest_version")
        if source_version is not None:
            builder_state = _normalize_builder_state_for_ui(
                load_builder_state(source_version, include_question_bank=False)
            )
            context = _builder_template_context(
                request,
                builder_state=builder_state,
                builder_mode="read_only_published",
                training=training,
                version=source_version,
                source_version=source_version,
                read_only_published_mode=True,
            )
            return render(request, "training/course_builder.html", context)

        starter_state = build_empty_builder_state(include_question_bank=False)
        starter_state["training"].update({
            "id": training.pk,
            "code": training.code,
            "catalog_title": training.catalog_title,
            "description": training.description,
            "category": training.category,
            "is_active": training.is_active,
            "target_job_role_ids": list(
                training.target_job_roles.order_by("pk").values_list("pk", flat=True)
            ),
        })
        starter_state["version"]["title"] = training.catalog_title
        builder_state = _normalize_builder_state_for_ui(starter_state)
        context = _builder_template_context(
            request,
            builder_state=builder_state,
            builder_mode="empty_training",
            training=training,
            submit_url=reverse("training:builder-training", kwargs={"training_pk": training.pk}),
            empty_training_entry_mode=True,
        )
        return render(request, "training/course_builder.html", context)

    def post(self, request, training_pk):
        _require_builder_access(request.user, ("training.add_trainingversion",))
        training = get_object_or_404(Training, pk=training_pk)
        target = resolve_training_builder_target(training)
        draft_version = target.get("draft_version")
        if draft_version is not None:
            return redirect("training:builder-version", version_pk=draft_version.pk)

        source_version = target.get("latest_published_version") or target.get("latest_version")
        try:
            if source_version is not None:
                draft, created = clone_published_version_to_draft(request.user, source_version.pk)
                if created:
                    messages.success(request, f"Created editable draft v{draft.version_number}.")
                else:
                    messages.info(request, f"Opened existing editable draft v{draft.version_number}.")
                return redirect("training:builder-version", version_pk=draft.pk)

            initial_payload = {
                "training": {"id": training.pk},
                "version": {
                    "title": training.catalog_title,
                    "delivery_type": TrainingVersion.DeliveryType.DIGITAL,
                },
                "modules": [],
                "final_assessment": None,
            }
            draft = save_builder_draft(request.user, initial_payload, training_id=training.pk)
            messages.success(request, f"Created editable draft v{draft.version_number}.")
            return redirect("training:builder-version", version_pk=draft.pk)
        except BuilderPermissionError:
            raise PermissionDenied from None
        except BuilderConflictError as exc:
            summary, section_errors = _extract_builder_errors(exc)
            builder_state = _normalize_builder_state_for_ui(
                load_builder_state(source_version, include_question_bank=False)
                if source_version
                else build_empty_builder_state(include_question_bank=False),
                section_errors=section_errors,
            )
            context = _builder_template_context(
                request,
                builder_state=builder_state,
                builder_mode="read_only_published" if source_version else "empty_training",
                training=training,
                version=source_version,
                source_version=source_version,
                errors=summary,
                section_errors=section_errors,
                read_only_published_mode=bool(source_version),
                empty_training_entry_mode=not bool(source_version),
            )
            return render(request, "training/course_builder.html", context, status=409)
        except (BuilderValidationError, ValidationError) as exc:
            summary, section_errors = _extract_builder_errors(exc)
            builder_state = _normalize_builder_state_for_ui(
                load_builder_state(source_version, include_question_bank=False)
                if source_version
                else build_empty_builder_state(include_question_bank=False),
                section_errors=section_errors,
            )
            context = _builder_template_context(
                request,
                builder_state=builder_state,
                builder_mode="read_only_published" if source_version else "empty_training",
                training=training,
                version=source_version,
                source_version=source_version,
                errors=summary,
                section_errors=section_errors,
                read_only_published_mode=bool(source_version),
                empty_training_entry_mode=not bool(source_version),
            )
            return render(request, "training/course_builder.html", context, status=400)


class CourseBuilderVersionView(BuilderAccessMixin, View):
    """Edit a DRAFT TrainingVersion in the unified builder, or view a read-only clone screen."""

    permission_required = (
        "training.view_training",
        "training.view_trainingversion",
        "training.change_trainingversion",
    )

    def get(self, request, version_pk):
        version = get_object_or_404(TrainingVersion.objects.select_related("training"), pk=version_pk)
        is_draft = version.status == TrainingVersion.Status.DRAFT
        publication_revision = builder_publication_revision(version) if is_draft else ""
        builder_state = _normalize_builder_state_for_ui(
            load_builder_state(version, include_question_bank=is_draft)
        )
        builder_state["publication_revision"] = publication_revision
        if not is_draft:
            context = _builder_template_context(
                request,
                builder_state=builder_state,
                builder_mode="read_only_version",
                training=version.training,
                version=version,
                source_version=version,
                read_only_version_mode=True,
            )
            return render(request, "training/course_builder.html", context)

        context = _builder_template_context(
            request,
            builder_state=builder_state,
            builder_mode="edit",
            training=version.training,
            version=version,
            submit_url=reverse("training:builder-version", kwargs={"version_pk": version.pk}),
        )
        return render(request, "training/course_builder.html", context)

    def post(self, request, version_pk):
        version = get_object_or_404(TrainingVersion.objects.select_related("training"), pk=version_pk)
        is_draft = version.status == TrainingVersion.Status.DRAFT
        base_state = load_builder_state(version, include_question_bank=is_draft)
        submit_url = reverse("training:builder-version", kwargs={"version_pk": version.pk})

        if not is_draft:
            builder_state = _normalize_builder_state_for_ui(base_state)
            context = _builder_template_context(
                request,
                builder_state=builder_state,
                builder_mode="read_only_version",
                training=version.training,
                version=version,
                source_version=version,
                errors=["This version is no longer a draft and cannot be edited. Create a new editable draft instead."],
                read_only_version_mode=True,
            )
            return render(request, "training/course_builder.html", context, status=409)

        submit_action = (request.POST.get("submit_action") or "").strip()
        parsed_payload = None
        uploaded_files = {}
        try:
            if submit_action not in _VALID_SUBMIT_ACTIONS:
                raise BuilderValidationError(
                    {"non_field_errors": ["Choose a valid builder action: Save draft, Save & Preview, or Publish."]}
                )
            parsed_payload, uploaded_files = parse_builder_request(request.POST, request.FILES)
            if submit_action == "save_draft":
                updated = save_builder_draft(
                    request.user, parsed_payload, uploaded_files=uploaded_files, version_id=version.pk,
                )
                messages.success(request, f"Saved draft {updated.title} (v{updated.version_number}).")
                return redirect("training:builder-version", version_pk=updated.pk)
            if submit_action == "preview":
                updated = save_builder_draft(
                    request.user, parsed_payload, uploaded_files=uploaded_files, version_id=version.pk,
                )
                return redirect("training:builder-preview", version_pk=updated.pk)

            published = publish_builder_version(
                request.user,
                payload=parsed_payload,
                uploaded_files=uploaded_files,
                version_id=version.pk,
                publication_revision=request.POST.get("publication_revision"),
            )
            messages.success(request, f"Published {published.title} (v{published.version_number}).")
            return redirect("training:version-detail", pk=published.pk)
        except BuilderPermissionError:
            raise PermissionDenied from None
        except BuilderConflictError as exc:
            version.refresh_from_db()
            summary, section_errors = _extract_builder_errors(exc)
            if version.status != TrainingVersion.Status.DRAFT:
                readonly_state = _normalize_builder_state_for_ui(
                    load_builder_state(version, include_question_bank=False),
                    section_errors=section_errors,
                )
                context = _builder_template_context(
                    request,
                    builder_state=readonly_state,
                    builder_mode="read_only_version",
                    training=version.training,
                    version=version,
                    source_version=version,
                    errors=summary,
                    section_errors=section_errors,
                    read_only_version_mode=True,
                )
                return render(request, "training/course_builder.html", context, status=409)

            refreshed_base = load_builder_state(version, include_question_bank=True)
            preserved = _preserve_submitted_state(
                request, refreshed_base, parsed_payload=parsed_payload, section_errors=section_errors,
            )
            context = _builder_template_context(
                request,
                builder_state=preserved,
                builder_mode="edit",
                training=version.training,
                version=version,
                submit_url=submit_url,
                errors=summary,
                section_errors=section_errors,
                reselect_videos_notice=bool(uploaded_files),
                publication_reload_url=submit_url,
            )
            return render(request, "training/course_builder.html", context, status=409)
        except (BuilderValidationError, ValidationError) as exc:
            summary, section_errors = _extract_builder_errors(exc)
            preserved = _preserve_submitted_state(
                request, base_state, parsed_payload=parsed_payload, section_errors=section_errors,
            )
            context = _builder_template_context(
                request,
                builder_state=preserved,
                builder_mode="edit",
                training=version.training,
                version=version,
                submit_url=submit_url,
                errors=summary,
                section_errors=section_errors,
                reselect_videos_notice=bool(uploaded_files),
            )
            return render(request, "training/course_builder.html", context, status=400)
        except VideoStorageUnavailable:
            preserved = _preserve_submitted_state(request, base_state, parsed_payload=parsed_payload)
            context = _builder_template_context(
                request,
                builder_state=preserved,
                builder_mode="edit",
                training=version.training,
                version=version,
                submit_url=submit_url,
                errors=[_VIDEO_STORAGE_UNAVAILABLE_MESSAGE],
                reselect_videos_notice=bool(uploaded_files),
            )
            return render(request, "training/course_builder.html", context, status=503)


@login_required
def clone_version_to_draft_view(request, version_pk):
    """Clone a published or retired TrainingVersion into an editable draft via POST."""
    _require_builder_access(request.user, ("training.view_trainingversion", "training.add_trainingversion"))
    if request.method != "POST":
        raise Http404

    source_version = get_object_or_404(TrainingVersion.objects.select_related("training"), pk=version_pk)
    try:
        draft_version, created = clone_published_version_to_draft(request.user, source_version.pk)
    except BuilderPermissionError:
        raise PermissionDenied from None
    except BuilderConflictError as exc:
        summary, section_errors = _extract_builder_errors(exc)
        builder_state = _normalize_builder_state_for_ui(
            load_builder_state(source_version, include_question_bank=False),
            section_errors=section_errors,
        )
        context = _builder_template_context(
            request,
            builder_state=builder_state,
            builder_mode="read_only_version",
            training=source_version.training,
            version=source_version,
            source_version=source_version,
            errors=summary,
            section_errors=section_errors,
            read_only_version_mode=True,
        )
        return render(request, "training/course_builder.html", context, status=409)
    except (BuilderValidationError, ValidationError) as exc:
        summary, section_errors = _extract_builder_errors(exc)
        builder_state = _normalize_builder_state_for_ui(
            load_builder_state(source_version, include_question_bank=False),
            section_errors=section_errors,
        )
        context = _builder_template_context(
            request,
            builder_state=builder_state,
            builder_mode="read_only_version",
            training=source_version.training,
            version=source_version,
            source_version=source_version,
            errors=summary,
            section_errors=section_errors,
            read_only_version_mode=True,
        )
        return render(request, "training/course_builder.html", context, status=400)

    if created:
        messages.success(request, f"Created editable draft v{draft_version.version_number}.")
    else:
        messages.info(request, f"Opened existing editable draft v{draft_version.version_number}.")
    return redirect("training:builder-version", version_pk=draft_version.pk)


@login_required
@require_GET
def course_builder_preview_view(request, version_pk):
    """Render learner-safe (default) or authorized author-review preview for a TrainingVersion."""
    _require_builder_access(request.user, ("training.view_trainingversion", "training.change_trainingversion"))
    version = get_object_or_404(TrainingVersion.objects.select_related("training"), pk=version_pk)

    requested_mode = (request.GET.get("mode") or "learner").strip().lower()
    can_author_preview = (
        request.user.has_perm("training.view_trainingversion")
        and request.user.has_perm("training.change_trainingversion")
    )
    mode = "author" if requested_mode == "author" and can_author_preview else "learner"

    publication_revision = builder_publication_revision(version) if version.status == TrainingVersion.Status.DRAFT else ""
    try:
        preview_context = build_course_preview_context(version, mode=mode, actor=request.user)
    except BuilderPermissionError:
        raise PermissionDenied from None

    if mode != "author":
        preview_context = _strip_sensitive_preview_context(preview_context)

    preview_context.pop("question_bank", None)
    preview_context.update({
        "preview_mode": mode,
        "publication_revision": publication_revision,
        "can_author_preview": can_author_preview,
        "can_clone_to_draft": request.user.has_perms(("training.add_trainingversion", "training.change_trainingversion")),
        "can_publish_draft": (
            version.status == TrainingVersion.Status.DRAFT
            and request.user.has_perm("training.change_trainingversion")
        ),
    })
    return render(request, "training/course_preview.html", preview_context)


@login_required
def course_builder_publish_view(request, version_pk):
    """Publish an existing saved DRAFT TrainingVersion via POST."""
    _require_builder_access(
        request.user,
        ("training.view_training", "training.view_trainingversion", "training.change_trainingversion"),
    )
    if request.method != "POST":
        raise Http404

    version = get_object_or_404(TrainingVersion.objects.select_related("training"), pk=version_pk)
    try:
        published = publish_builder_version(
            request.user, version_id=version.pk, publication_revision=request.POST.get("publication_revision"),
        )
        messages.success(request, f"Published {published.title} (v{published.version_number}).")
        return redirect("training:version-detail", pk=published.pk)
    except BuilderPermissionError:
        raise PermissionDenied from None
    except BuilderConflictError as exc:
        version.refresh_from_db()
        summary, section_errors = _extract_builder_errors(exc)
        is_draft = version.status == TrainingVersion.Status.DRAFT
        builder_state = _normalize_builder_state_for_ui(
            load_builder_state(version, include_question_bank=is_draft),
            section_errors=section_errors,
        )
        context = _builder_template_context(
            request,
            builder_state=builder_state,
            builder_mode="edit" if is_draft else "read_only_version",
            training=version.training,
            version=version,
            source_version=None if is_draft else version,
            submit_url=reverse("training:builder-version", kwargs={"version_pk": version.pk}) if is_draft else "",
            errors=summary,
            section_errors=section_errors,
            read_only_version_mode=not is_draft,
            publication_reload_url=reverse("training:builder-preview", args=[version.pk]) if is_draft else "",
        )
        return render(request, "training/course_builder.html", context, status=409)
    except (BuilderValidationError, ValidationError) as exc:
        summary, section_errors = _extract_builder_errors(exc)
        is_draft = version.status == TrainingVersion.Status.DRAFT
        builder_state = _normalize_builder_state_for_ui(
            load_builder_state(version, include_question_bank=is_draft),
            section_errors=section_errors,
        )
        context = _builder_template_context(
            request,
            builder_state=builder_state,
            builder_mode="edit" if is_draft else "read_only_version",
            training=version.training,
            version=version,
            source_version=None if is_draft else version,
            submit_url=reverse("training:builder-version", kwargs={"version_pk": version.pk}) if is_draft else "",
            errors=summary,
            section_errors=section_errors,
            read_only_version_mode=not is_draft,
        )
        return render(request, "training/course_builder.html", context, status=400)
    except VideoStorageUnavailable:
        is_draft = version.status == TrainingVersion.Status.DRAFT
        builder_state = _normalize_builder_state_for_ui(
            load_builder_state(version, include_question_bank=is_draft),
        )
        context = _builder_template_context(
            request,
            builder_state=builder_state,
            builder_mode="edit" if is_draft else "read_only_version",
            training=version.training,
            version=version,
            source_version=None if is_draft else version,
            submit_url=reverse("training:builder-version", kwargs={"version_pk": version.pk}) if is_draft else "",
            errors=[_VIDEO_STORAGE_UNAVAILABLE_MESSAGE],
            read_only_version_mode=not is_draft,
        )
        return render(request, "training/course_builder.html", context, status=503)
