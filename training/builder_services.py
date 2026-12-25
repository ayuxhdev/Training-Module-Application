"""Backend services for the unified training builder, cloning, preview, and publication."""

from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import math
import re
import secrets

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, router, transaction
from django.db.models import Max
from django.http import Http404
from django.utils import timezone
from django.utils.text import slugify
from django.utils.translation import gettext as _

from accounts.lifecycle_authorization import require_lifecycle_permission
from assessments.builder_services import (
    AssessmentBuilderError,
    build_question_bank_picker_items,
    clone_version_assessments,
    freeze_version_draft_revisions,
    scrub_assessment_for_learner_preview,
    serialize_version_assessments_for_builder,
    sync_version_assessments_locked,
    validate_builder_assessment_payload,
)
from assessments.models import AssessmentQuestion, Question, QuestionOption, QuestionRevision
from audit.services import audit_snapshot, record_event
from organization.models import JobRole

from .assignment_errors import is_mysql_unique_constraint_conflict
from .localization import copy_draft_translation
from .localization_models import TrainingVersionTranslation
from .models import Lesson, Module, Training, TrainingVersion
from .video_uploads import OwnedVideoUpload, VideoStorageUnavailable, save_video_duration, video_upload_metadata


SECTION_KEYS = ("training", "version", "modules", "final_assessment", "non_field_errors")
TEMP_POSITION_BASE = 1_000_000
REMOVED_TEMP_POSITION_BASE = 2_000_000
_SENSITIVE_PREVIEW_KEYS = {"is_correct", "correct_option_id", "correct_option_ids", "answer_key", "explanation"}

_LESSON_CLEAN_ERROR_TO_VIDEO_FIELD = {
    "Video checksum must be a lowercase SHA-256 digest.": "The saved video's integrity information is unavailable. Upload a replacement video.",
    "Video file size could not be determined.": "The saved video could not be read. Upload a replacement or contact your administrator.",
    "Video files cannot exceed 2GB.": "Choose a video no larger than 2 GB.",
    "Uploaded file must be a valid video format.": "The video could not be read as a supported format. Upload a new MP4, WebM or MOV video.",
    "Supported video formats are MP4, WebM, and MOV.": "Choose an MP4, WebM or MOV video file.",
}


class BuilderPermissionError(PermissionDenied):
    """Raised when the actor lacks granular or lifecycle permission for a builder action."""


class BuilderConflictError(ValidationError):
    """Raised on stale optimistic lock tokens or concurrent version status transitions."""

    def __init__(self, message=None, code="conflict"):
        super().__init__(
            message or _("This draft has changed since you loaded it. Refresh the builder and try again."),
            code=code,
        )


def _empty_section_errors():
    return {
        "training": {},
        "version": {},
        "modules": {},
        "final_assessment": {},
        "non_field_errors": [],
    }


def _flatten_error_value(prefix, value, out):
    if isinstance(value, dict):
        for key, nested in value.items():
            next_prefix = f"{prefix}.{key}" if prefix else str(key)
            _flatten_error_value(next_prefix, nested, out)
    elif isinstance(value, (list, tuple)):
        strings = []
        for idx, item in enumerate(value):
            if isinstance(item, dict):
                _flatten_error_value(f"{prefix}.{idx}" if prefix else str(idx), item, out)
            elif isinstance(item, ValidationError):
                strings.extend(str(msg) for msg in item.messages)
            elif item is not None:
                strings.append(str(item))
        if strings:
            out.setdefault(prefix or "__all__", []).extend(strings)
    elif isinstance(value, ValidationError):
        out.setdefault(prefix or "__all__", []).extend(str(msg) for msg in value.messages)
    elif value is not None:
        out.setdefault(prefix or "__all__", []).append(str(value))


def _normalize_section_errors(raw_errors):
    sections = _empty_section_errors()
    if raw_errors is None:
        return sections
    if isinstance(raw_errors, str):
        sections["non_field_errors"] = [raw_errors]
        return sections
    if isinstance(raw_errors, (list, tuple)):
        sections["non_field_errors"] = [str(item) for item in raw_errors if item is not None]
        return sections
    if isinstance(raw_errors, dict):
        for key, value in raw_errors.items():
            if key == "non_field_errors":
                if isinstance(value, (list, tuple)):
                    sections["non_field_errors"].extend(str(item) for item in value if item is not None)
                elif value is not None:
                    sections["non_field_errors"].append(str(value))
            elif key in ("training", "version", "modules", "final_assessment"):
                if isinstance(value, dict):
                    sections[key].update(value)
                elif isinstance(value, (list, tuple)):
                    sections[key]["__all__"] = [str(item) for item in value if item is not None]
                elif value is not None:
                    sections[key]["__all__"] = [str(value)]
            else:
                if isinstance(value, (list, tuple)):
                    sections["non_field_errors"].extend(str(item) for item in value if item is not None)
                elif value is not None:
                    sections["non_field_errors"].append(str(value))
        return sections
    sections["non_field_errors"] = [str(raw_errors)]
    return sections


class BuilderValidationError(ValidationError):
    """Structured validation error preserving section_errors across all builder sections."""

    def __init__(self, section_errors=None, message=None, code="invalid"):
        normalized = _normalize_section_errors(section_errors)
        if message:
            if isinstance(message, (list, tuple)):
                normalized["non_field_errors"].extend(str(m) for m in message)
            else:
                normalized["non_field_errors"].append(str(message))
        self.section_errors = normalized

        flat = {}
        for key in ("training", "version", "modules", "final_assessment"):
            if normalized[key]:
                _flatten_error_value(key, normalized[key], flat)
        if normalized["non_field_errors"]:
            flat.setdefault("__all__", []).extend(normalized["non_field_errors"])
        if not flat:
            flat["__all__"] = ["Validation failed."]
        super().__init__(flat, code=code)


def _has_section_errors(sections):
    return bool(
        sections["training"]
        or sections["version"]
        or sections["modules"]
        or sections["final_assessment"]
        or sections["non_field_errors"]
    )


def _add_field_error(target_dict, field, message):
    messages = message if isinstance(message, (list, tuple)) else [message]
    bucket = target_dict.setdefault(field, [])
    for msg in messages:
        text = str(msg)
        if text not in bucket:
            bucket.append(text)


def _add_module_error(sections, mod_key, field, message):
    mod_bucket = sections["modules"].setdefault(str(mod_key), {})
    _add_field_error(mod_bucket, field, message)


def _add_lesson_error(sections, mod_key, lesson_key, field, message):
    mod_bucket = sections["modules"].setdefault(str(mod_key), {})
    lessons_bucket = mod_bucket.setdefault("lessons", {})
    lesson_bucket = lessons_bucket.setdefault(str(lesson_key), {})
    _add_field_error(lesson_bucket, field, message)


def _error_dict_from_validation_error(exc, *, lesson_video_map=False):
    if hasattr(exc, "message_dict"):
        raw = exc.message_dict
    elif hasattr(exc, "error_dict"):
        raw = {
            k: [str(m) for m in (v if isinstance(v, (list, tuple)) else [v])]
            for k, v in exc.error_dict.items()
        }
    else:
        raw = {"__all__": [str(m) for m in exc.messages]}

    result = {}
    for field, msgs in raw.items():
        msg_list = [str(m) for m in (msgs if isinstance(msgs, (list, tuple)) else [msgs])]
        if lesson_video_map and field == "__all__":
            for msg in msg_list:
                mapped = _LESSON_CLEAN_ERROR_TO_VIDEO_FIELD.get(msg)
                if mapped:
                    _add_field_error(result, "video_file", mapped)
                else:
                    _add_field_error(result, "__all__", msg)
        else:
            _add_field_error(result, field, msg_list)
    return result


def _merge_assessment_builder_errors(sections, exc, *, module_id_to_key=None):
    raw_sections = getattr(exc, "section_errors", None)
    if not isinstance(raw_sections, dict):
        sections["non_field_errors"].extend(str(m) for m in exc.messages)
        return

    final_err = raw_sections.get("final_assessment") or raw_sections.get("final")
    if isinstance(final_err, dict):
        for field, msgs in final_err.items():
            if isinstance(msgs, (list, tuple)):
                _add_field_error(sections["final_assessment"], field, msgs)
            else:
                sections["final_assessment"][field] = msgs
    elif final_err:
        _add_field_error(sections["final_assessment"], "__all__", final_err)

    for quiz_key_name in ("quizzes", "module_quizzes"):
        quiz_errors = raw_sections.get(quiz_key_name)
        if isinstance(quiz_errors, dict):
            for mod_key, err in quiz_errors.items():
                mod_bucket = sections["modules"].setdefault(str(mod_key), {})
                mod_bucket["quiz"] = err

    mod_errors = raw_sections.get("modules")
    if isinstance(mod_errors, dict):
        for mod_key, err in mod_errors.items():
            mod_bucket = sections["modules"].setdefault(str(mod_key), {})
            if isinstance(err, dict):
                if "quiz" in err:
                    mod_bucket["quiz"] = err["quiz"]
                else:
                    for k, v in err.items():
                        mod_bucket[k] = v
            else:
                mod_bucket["quiz"] = err

    for key, val in raw_sections.items():
        if key.startswith("quiz_") and val:
            raw_suffix = key[len("quiz_"):]
            if module_id_to_key and raw_suffix.isdigit() and int(raw_suffix) in module_id_to_key:
                mod_key = str(module_id_to_key[int(raw_suffix)])
            else:
                mod_key = raw_suffix
            mod_bucket = sections["modules"].setdefault(mod_key, {})
            if isinstance(val, dict):
                mod_bucket["quiz"] = val
            elif isinstance(val, (list, tuple)):
                mod_bucket["quiz"] = {"__all__": [str(m) for m in val]}
            else:
                mod_bucket["quiz"] = {"__all__": [str(val)]}

    for non_field_key in ("non_field_errors", "__all__"):
        non_field = raw_sections.get(non_field_key)
        if isinstance(non_field, (list, tuple)):
            sections["non_field_errors"].extend(str(m) for m in non_field)
        elif non_field:
            sections["non_field_errors"].append(str(non_field))

    handled = {"final_assessment", "final", "quizzes", "module_quizzes", "modules", "non_field_errors", "__all__"}
    for key, val in raw_sections.items():
        if key not in handled and not key.startswith("quiz_") and val:
            if isinstance(val, (list, tuple)):
                sections["non_field_errors"].extend(str(m) for m in val)
            else:
                sections["non_field_errors"].append(str(val))


def parse_bool_value(value, *, default=None):
    """Parse boolean strictly without Python's bool('false') == True pitfall."""
    if value is None:
        if default is not None:
            return default
        raise ValueError("Boolean value is required.")
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        if value in (0, 1):
            return bool(value)
        raise ValueError("Invalid boolean value.")
    if isinstance(value, str):
        cleaned = value.strip().lower()
        if cleaned == "" and default is not None:
            return default
        if cleaned in ("true", "1", "yes", "on"):
            return True
        if cleaned in ("false", "0", "no", "off", ""):
            return False
    raise ValueError("Invalid boolean value.")


def parse_int_value(value, *, allow_none=True, min_value=None, max_value=None):
    """Parse an integer strictly, rejecting booleans and non-integer strings."""
    if value is None or (isinstance(value, str) and value.strip() == ""):
        if allow_none:
            return None
        raise ValueError("Enter a whole number.")
    if isinstance(value, bool):
        raise ValueError("Enter a whole number.")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str):
        stripped = value.strip()
        if not re.fullmatch(r"[+-]?\d+", stripped):
            raise ValueError("Enter a whole number.")
        parsed = int(stripped)
    else:
        raise ValueError("Enter a whole number.")

    if min_value is not None and parsed < min_value:
        raise ValueError(f"Ensure this value is greater than or equal to {min_value}.")
    if max_value is not None and parsed > max_value:
        raise ValueError(f"Ensure this value is less than or equal to {max_value}.")
    return parsed


def parse_decimal_value(value, *, allow_none=False, min_value=None, max_value=None, max_decimal_places=2):
    """Parse a finite Decimal safely, rejecting booleans and non-numeric input."""
    if value is None or (isinstance(value, str) and value.strip() == ""):
        if allow_none:
            return None
        raise ValueError("Enter a valid number.")
    if isinstance(value, bool):
        raise ValueError("Enter a valid number.")
    try:
        parsed = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValueError("Enter a valid number.") from None
    if not parsed.is_finite():
        raise ValueError("Enter a finite number.")
    if max_decimal_places is not None:
        exponent = parsed.as_tuple().exponent
        if isinstance(exponent, int) and exponent < -max_decimal_places:
            raise ValueError(f"Ensure that there are no more than {max_decimal_places} decimal places.")
    if min_value is not None and parsed < min_value:
        raise ValueError(f"Ensure this value is greater than or equal to {min_value}.")
    if max_value is not None and parsed > max_value:
        raise ValueError(f"Ensure this value is less than or equal to {max_value}.")
    return parsed


def parse_str_value(value, *, default="", strip=False):
    if value is None:
        return default
    if isinstance(value, (dict, list, tuple)):
        raise ValueError("Must be a text value.")
    text = value if isinstance(value, str) else str(value)
    return text.strip() if strip else text


def parse_int_list(value):
    if value is None or value == "":
        return []
    if isinstance(value, str):
        raw_items = [part.strip() for part in value.split(",") if part.strip()]
    elif isinstance(value, (list, tuple)):
        raw_items = list(value)
    else:
        raise ValueError("Must be a list of numeric identifiers.")

    seen = set()
    result = []
    for item in raw_items:
        parsed = parse_int_value(item, allow_none=False, min_value=1)
        if parsed not in seen:
            seen.add(parsed)
            result.append(parsed)
    return result


def _normalize_builder_payload_with_meta(raw_payload, *, require_dict=True):
    """Validate and normalize a raw builder payload into JSON-safe types plus presence flags."""
    sections = _empty_section_errors()
    if not isinstance(raw_payload, dict):
        if require_dict:
            raise BuilderValidationError({"non_field_errors": ["Builder payload must be a JSON object."]})
        raw_payload = {}

    meta = {
        "has_training": False,
        "has_version": False,
        "has_modules": False,
        "has_final_assessment": "final_assessment" in raw_payload,
    }
    normalized = {
        "version_lock_token": None,
    }
    if "final_assessment" in raw_payload:
        normalized["final_assessment"] = raw_payload.get("final_assessment")

    # Lock token at top-level or inside version
    top_token = raw_payload.get("version_lock_token")
    if top_token is not None and not isinstance(top_token, str):
        if isinstance(top_token, (dict, list)):
            _add_field_error(sections["version"], "version_lock_token", "Version lock token must be a string.")
            top_token = None
        else:
            top_token = str(top_token)

    # 1. Training section
    if "training" in raw_payload and raw_payload["training"] is not None:
        raw_training = raw_payload["training"]
        if not isinstance(raw_training, dict):
            _add_field_error(sections["training"], "__all__", "Training metadata must be an object.")
        else:
            meta["has_training"] = True
            t_out = {}
            if "id" in raw_training:
                try:
                    t_out["id"] = parse_int_value(raw_training["id"], allow_none=True, min_value=1)
                except ValueError as exc:
                    _add_field_error(sections["training"], "id", str(exc))
            if "code" in raw_training:
                try:
                    t_out["code"] = parse_str_value(raw_training["code"], strip=True)
                except ValueError as exc:
                    _add_field_error(sections["training"], "code", str(exc))
            if "auto_generate_code" in raw_training:
                try:
                    t_out["auto_generate_code"] = parse_bool_value(raw_training["auto_generate_code"], default=False)
                except ValueError as exc:
                    _add_field_error(sections["training"], "code", str(exc))
            if "catalog_title" in raw_training:
                try:
                    t_out["catalog_title"] = parse_str_value(raw_training["catalog_title"], strip=True)
                except ValueError as exc:
                    _add_field_error(sections["training"], "catalog_title", str(exc))
            if "description" in raw_training:
                try:
                    t_out["description"] = parse_str_value(raw_training["description"])
                except ValueError as exc:
                    _add_field_error(sections["training"], "description", str(exc))
            if "category" in raw_training:
                try:
                    t_out["category"] = parse_str_value(raw_training["category"], strip=True)
                except ValueError as exc:
                    _add_field_error(sections["training"], "category", str(exc))
            if "is_active" in raw_training:
                try:
                    t_out["is_active"] = parse_bool_value(raw_training["is_active"], default=True)
                except ValueError as exc:
                    _add_field_error(sections["training"], "is_active", str(exc))
            if "target_job_role_ids" in raw_training:
                try:
                    t_out["target_job_role_ids"] = parse_int_list(raw_training["target_job_role_ids"])
                except ValueError as exc:
                    _add_field_error(sections["training"], "target_job_role_ids", str(exc))
            normalized["training"] = t_out

    # 2. Version section
    ver_token = None
    if "version" in raw_payload and raw_payload["version"] is not None:
        raw_version = raw_payload["version"]
        if not isinstance(raw_version, dict):
            _add_field_error(sections["version"], "__all__", "Version metadata must be an object.")
        else:
            meta["has_version"] = True
            v_out = {}
            if "id" in raw_version:
                try:
                    v_out["id"] = parse_int_value(raw_version["id"], allow_none=True, min_value=1)
                except ValueError as exc:
                    _add_field_error(sections["version"], "id", str(exc))
            if "title" in raw_version:
                try:
                    v_out["title"] = parse_str_value(raw_version["title"], strip=True)
                except ValueError as exc:
                    _add_field_error(sections["version"], "title", str(exc))
            if "description" in raw_version:
                try:
                    v_out["description"] = parse_str_value(raw_version["description"])
                except ValueError as exc:
                    _add_field_error(sections["version"], "description", str(exc))
            if "learning_objectives" in raw_version:
                try:
                    v_out["learning_objectives"] = parse_str_value(raw_version["learning_objectives"])
                except ValueError as exc:
                    _add_field_error(sections["version"], "learning_objectives", str(exc))
            if "change_summary" in raw_version:
                try:
                    v_out["change_summary"] = parse_str_value(raw_version["change_summary"])
                except ValueError as exc:
                    _add_field_error(sections["version"], "change_summary", str(exc))
            if "delivery_type" in raw_version:
                try:
                    dt = parse_str_value(raw_version["delivery_type"], default=TrainingVersion.DeliveryType.DIGITAL, strip=True)
                    v_out["delivery_type"] = dt or TrainingVersion.DeliveryType.DIGITAL
                except ValueError as exc:
                    _add_field_error(sections["version"], "delivery_type", str(exc))
            if "physical_delivery_notes" in raw_version:
                try:
                    v_out["physical_delivery_notes"] = parse_str_value(raw_version["physical_delivery_notes"])
                except ValueError as exc:
                    _add_field_error(sections["version"], "physical_delivery_notes", str(exc))
            parsers = {
                "attendance_required": parse_bool_value,
                "practical_evaluation_criteria": parse_str_value,
                "practical_maximum_marks": lambda value: parse_decimal_value(value, allow_none=True),
                "practical_passing_marks": lambda value: parse_decimal_value(value, allow_none=True),
            }
            for name, parse in parsers.items():
                if name in raw_version:
                    try:
                        v_out[name] = parse(raw_version[name])
                    except ValueError as exc:
                        _add_field_error(sections["version"], name, str(exc))
            if "version_lock_token" in raw_version:
                raw_vt = raw_version["version_lock_token"]
                if raw_vt is not None and not isinstance(raw_vt, str):
                    if isinstance(raw_vt, (dict, list)):
                        _add_field_error(sections["version"], "version_lock_token", "Version lock token must be a string.")
                    else:
                        ver_token = str(raw_vt)
                else:
                    ver_token = raw_vt
            normalized["version"] = v_out

    if top_token and ver_token and top_token != ver_token:
        raise BuilderConflictError("Conflicting version lock tokens supplied. Refresh the builder and try again.")
    normalized["version_lock_token"] = ver_token if ver_token not in (None, "") else top_token

    # 3. Modules & Lessons
    if "modules" in raw_payload and raw_payload["modules"] is not None:
        raw_modules = raw_payload["modules"]
        if not isinstance(raw_modules, list):
            _add_field_error(sections["modules"], "__all__", "Modules must be a list.")
        else:
            meta["has_modules"] = True
            modules_out = []
            seen_module_ids = set()
            for mod_idx, raw_mod in enumerate(raw_modules):
                mod_key = str(mod_idx)
                if not isinstance(raw_mod, dict):
                    _add_module_error(sections, mod_key, "__all__", "Each module must be an object.")
                    continue
                mod_out = {
                    "id": None,
                    "title": "",
                    "description": "",
                    "position": mod_idx + 1,
                    "lessons": [],
                    "quiz": raw_mod.get("quiz"),
                }
                if raw_mod.get("client_key") not in (None, ""):
                    try:
                        mod_out["client_key"] = parse_str_value(raw_mod["client_key"], strip=True)
                    except ValueError as exc:
                        _add_module_error(sections, mod_key, "client_key", str(exc))
                if "id" in raw_mod:
                    try:
                        mod_id = parse_int_value(raw_mod["id"], allow_none=True, min_value=1)
                        if mod_id is not None:
                            if mod_id in seen_module_ids:
                                _add_module_error(sections, mod_key, "id", "Duplicate module identifier in payload.")
                            seen_module_ids.add(mod_id)
                        mod_out["id"] = mod_id
                    except ValueError as exc:
                        _add_module_error(sections, mod_key, "id", str(exc))
                if "title" in raw_mod:
                    try:
                        mod_out["title"] = parse_str_value(raw_mod["title"], strip=True)
                    except ValueError as exc:
                        _add_module_error(sections, mod_key, "title", str(exc))
                if "description" in raw_mod:
                    try:
                        mod_out["description"] = parse_str_value(raw_mod["description"])
                    except ValueError as exc:
                        _add_module_error(sections, mod_key, "description", str(exc))
                if "position" in raw_mod and raw_mod["position"] is not None and raw_mod["position"] != "":
                    try:
                        parse_int_value(raw_mod["position"], allow_none=False, min_value=1)
                    except ValueError as exc:
                        _add_module_error(sections, mod_key, "position", str(exc))

                raw_lessons = raw_mod.get("lessons", [])
                if raw_lessons is None:
                    raw_lessons = []
                if not isinstance(raw_lessons, list):
                    _add_module_error(sections, mod_key, "lessons", "Module lessons must be a list.")
                else:
                    seen_lesson_ids = set()
                    for lesson_idx, raw_lesson in enumerate(raw_lessons):
                        lesson_key = str(lesson_idx)
                        if not isinstance(raw_lesson, dict):
                            _add_lesson_error(sections, mod_key, lesson_key, "__all__", "Each lesson must be an object.")
                            continue
                        lesson_out = {
                            "id": None,
                            "title": "",
                            "position": lesson_idx + 1,
                            "content_type": Lesson.ContentType.VIDEO,
                            "body": "",
                            "is_required": True,
                            "minimum_watch_percent": "90.00",
                            "video_upload_key": None,
                            "keep_existing_video": True,
                        }
                        if raw_lesson.get("client_key") not in (None, ""):
                            try:
                                lesson_out["client_key"] = parse_str_value(raw_lesson["client_key"], strip=True)
                            except ValueError as exc:
                                _add_lesson_error(sections, mod_key, lesson_key, "video_file", str(exc))
                        if "id" in raw_lesson:
                            try:
                                lesson_id = parse_int_value(raw_lesson["id"], allow_none=True, min_value=1)
                                if lesson_id is not None:
                                    if lesson_id in seen_lesson_ids:
                                        _add_lesson_error(sections, mod_key, lesson_key, "id", "Duplicate lesson identifier in payload.")
                                    seen_lesson_ids.add(lesson_id)
                                lesson_out["id"] = lesson_id
                            except ValueError as exc:
                                _add_lesson_error(sections, mod_key, lesson_key, "id", str(exc))
                        if "title" in raw_lesson:
                            try:
                                lesson_out["title"] = parse_str_value(raw_lesson["title"], strip=True)
                            except ValueError as exc:
                                _add_lesson_error(sections, mod_key, lesson_key, "title", str(exc))
                        if "position" in raw_lesson and raw_lesson["position"] is not None and raw_lesson["position"] != "":
                            try:
                                parse_int_value(raw_lesson["position"], allow_none=False, min_value=1)
                            except ValueError as exc:
                                _add_lesson_error(sections, mod_key, lesson_key, "position", str(exc))
                        if "content_type" in raw_lesson:
                            try:
                                ct = parse_str_value(raw_lesson["content_type"], strip=True)
                                if ct not in Lesson.ContentType.values:
                                    _add_lesson_error(
                                        sections, mod_key, lesson_key, "content_type",
                                        "Choose a valid lesson type (VIDEO or TEXT).",
                                    )
                                lesson_out["content_type"] = ct
                            except ValueError as exc:
                                _add_lesson_error(sections, mod_key, lesson_key, "content_type", str(exc))
                        if "body" in raw_lesson:
                            try:
                                lesson_out["body"] = parse_str_value(raw_lesson["body"])
                            except ValueError as exc:
                                _add_lesson_error(sections, mod_key, lesson_key, "body", str(exc))
                        if "is_required" in raw_lesson:
                            try:
                                lesson_out["is_required"] = parse_bool_value(raw_lesson["is_required"], default=True)
                            except ValueError as exc:
                                _add_lesson_error(sections, mod_key, lesson_key, "is_required", str(exc))
                        if "minimum_watch_percent" in raw_lesson:
                            raw_mwp = raw_lesson["minimum_watch_percent"]
                            if raw_mwp is None or (isinstance(raw_mwp, str) and raw_mwp.strip() == ""):
                                lesson_out["minimum_watch_percent"] = "90.00"
                            else:
                                try:
                                    parsed_mwp = parse_decimal_value(
                                        raw_mwp, allow_none=False, min_value=Decimal("0"), max_value=Decimal("100"),
                                    )
                                    lesson_out["minimum_watch_percent"] = f"{parsed_mwp:.2f}"
                                except ValueError as exc:
                                    _add_lesson_error(sections, mod_key, lesson_key, "minimum_watch_percent", str(exc))
                        for key_name in ("video_upload_key", "upload_field", "upload_key", "file_key"):
                            if key_name in raw_lesson and raw_lesson[key_name] not in (None, ""):
                                try:
                                    lesson_out["video_upload_key"] = parse_str_value(raw_lesson[key_name], strip=True)
                                except ValueError as exc:
                                    _add_lesson_error(sections, mod_key, lesson_key, "video_file", str(exc))
                                break
                        if "keep_existing_video" in raw_lesson:
                            try:
                                lesson_out["keep_existing_video"] = parse_bool_value(raw_lesson["keep_existing_video"], default=True)
                            except ValueError as exc:
                                _add_lesson_error(sections, mod_key, lesson_key, "video_file", str(exc))
                        mod_out["lessons"].append(lesson_out)

                if mod_out["quiz"] is not None:
                    if not isinstance(mod_out["quiz"], dict):
                        _add_module_error(sections, mod_key, "quiz", "Module quiz must be an object.")
                    elif "enabled" in mod_out["quiz"]:
                        try:
                            quiz_enabled = parse_bool_value(mod_out["quiz"]["enabled"], default=True)
                        except ValueError as exc:
                            _add_module_error(sections, mod_key, "quiz", str(exc))
                        else:
                            if not quiz_enabled:
                                mod_out["quiz"] = None
                modules_out.append(mod_out)
            normalized["modules"] = modules_out

    if meta["has_final_assessment"] and normalized.get("final_assessment") is not None and not isinstance(normalized["final_assessment"], dict):
        _add_field_error(sections["final_assessment"], "__all__", "Final assessment must be an object.")

    if _has_section_errors(sections):
        raise BuilderValidationError(sections)

    return normalized, meta


def normalize_builder_payload(raw_payload, *, require_dict=True):
    """Validate and normalize a raw builder payload into a clean JSON-serializable dict."""
    normalized, _ = _normalize_builder_payload_with_meta(raw_payload, require_dict=require_dict)
    return normalized


def build_empty_builder_state(*, include_question_bank=True) -> dict:
    """Return the starter unified builder payload contract."""
    return {
        "training": {
            "id": None,
            "code": "",
            "catalog_title": "",
            "description": "",
            "category": "",
            "is_active": True,
            "target_job_role_ids": [],
        },
        "version": {
            "id": None,
            "version_number": 1,
            "status": TrainingVersion.Status.DRAFT,
            "is_editable": True,
            "title": "",
            "description": "",
            "learning_objectives": "",
            "change_summary": "",
            "delivery_type": TrainingVersion.DeliveryType.DIGITAL,
            "physical_delivery_notes": "",
            "attendance_required": False,
            "practical_evaluation_criteria": "",
            "practical_maximum_marks": "",
            "practical_passing_marks": "",
            "version_lock_token": "",
        },
        "version_lock_token": "",
        "modules": [
            {
                "id": None,
                "client_key": "module-1",
                "title": "",
                "description": "",
                "position": 1,
                "lessons": [],
                "quiz": None,
            }
        ],
        "final_assessment": {
            "id": None,
            "title": "Final Assessment",
            "pass_percentage": "100.00",
            "max_attempts": 3,
            "time_limit_minutes": None,
            "is_required": True,
            "shuffle_questions": True,
            "shuffle_options": True,
            "questions": [],
        },
        "question_bank": build_question_bank_picker_items() if include_question_bank else [],
    }


def _serialize_lesson_for_builder(lesson):
    is_video = lesson.content_type == Lesson.ContentType.VIDEO
    return {
        "id": lesson.pk,
        "title": lesson.title,
        "position": lesson.position,
        "content_type": lesson.content_type,
        "body": lesson.body if lesson.content_type == Lesson.ContentType.TEXT else "",
        "is_required": lesson.is_required,
        "minimum_watch_percent": str(lesson.minimum_watch_percent),
        "has_video": bool(is_video and lesson.video_file),
        "video_duration_seconds": lesson.video_duration_seconds if is_video else None,
        "keep_existing_video": bool(is_video and lesson.video_file),
    }


def builder_publication_revision(version, *, lock_questions=False):
    """Fingerprint the saved authoring inputs for publication."""
    using = version._state.db
    items = AssessmentQuestion.objects.using(using).filter(assessment__training_version=version)
    revisions = QuestionRevision.objects.using(using).filter(pk__in=items.values("question_revision_id"))
    questions = Question.objects.using(using).filter(pk__in=revisions.values("question_id"))
    if lock_questions:
        # Hold legacy question-bank writers out through validation and freeze.
        # This is the same Question -> QuestionRevision order as freezing.
        questions = questions.select_for_update()
        revisions = revisions.select_for_update()

    def versions(rows):
        return list(rows.order_by("pk").values_list("pk", "updated_at"))

    question_state = versions(questions)
    revision_state = versions(revisions)
    snapshot = [
        version.pk, version.updated_at, version.training.updated_at,
        list(version.training.target_job_roles.order_by("pk").values_list("pk", flat=True)),
        versions(version.modules),
        versions(Lesson.objects.using(using).filter(module__training_version=version)),
        versions(version.assessments), versions(items), question_state, revision_state,
        versions(QuestionOption.objects.using(using).filter(question_revision_id__in=[pk for pk, _ in revision_state])),
        versions(version.practical_checklist), versions(version.feedback_questions),
        versions(TrainingVersionTranslation.objects.using(using).filter(training_version=version)),
    ]
    encoded = json.dumps(snapshot, default=lambda timestamp: timestamp.isoformat())
    return sha256(encoded.encode()).hexdigest()


def lock_builder_version(version_id, *, using, training_id=None):
    """Lock the catalog before its version, as Builder writes do."""
    parent_id = TrainingVersion.objects.using(using).filter(pk=version_id).values_list("training_id", flat=True).first()
    if parent_id is None or (training_id is not None and training_id != parent_id):
        raise Http404("Training version not found.")
    training = get_object_or_404_using(Training, parent_id, using=using, select_for_update=True)
    version = get_object_or_404_using(
        TrainingVersion, version_id, using=using, select_for_update=True, training_id=training.pk,
    )
    version.training = training
    return version


def publication_revision_conflict():
    return BuilderConflictError(_("The draft changed. Reload and review the saved draft before publishing."))


def require_publication_revision(version, revision):
    if not revision:
        raise BuilderValidationError({"publication_revision": [_("Refresh the draft before publishing.")]})
    if revision != builder_publication_revision(version, lock_questions=True):
        raise publication_revision_conflict()


def load_builder_state(version, *, include_question_bank=True) -> dict:
    """Hydrate a TrainingVersion and its catalog/modules/lessons/assessments for the builder."""
    training = version.training
    lock_token = version.updated_at.isoformat() if version.updated_at else ""
    target_job_role_ids = list(
        training.target_job_roles.order_by("pk").values_list("pk", flat=True)
    )
    assessments_data = serialize_version_assessments_for_builder(version)
    quizzes_by_module_id = assessments_data.get("quizzes_by_module_id") or {}

    modules_payload = []
    modules = list(
        version.modules.prefetch_related("lessons").order_by("position", "pk")
    )
    for module in modules:
        lessons = sorted(module.lessons.all(), key=lambda item: (item.position, item.pk))
        quiz_data = quizzes_by_module_id.get(module.pk)
        if quiz_data is None:
            quiz_data = quizzes_by_module_id.get(str(module.pk))
        modules_payload.append({
            "id": module.pk,
            "client_key": f"module-{module.pk}",
            "title": module.title,
            "description": module.description,
            "position": module.position,
            "lessons": [_serialize_lesson_for_builder(lesson) for lesson in lessons],
            "quiz": quiz_data,
        })

    return {
        "training": {
            "id": training.pk,
            "code": training.code,
            "catalog_title": training.catalog_title,
            "description": training.description,
            "category": training.category,
            "is_active": training.is_active,
            "target_job_role_ids": target_job_role_ids,
        },
        "version": {
            "id": version.pk,
            "version_number": version.version_number,
            "status": version.status,
            "is_editable": version.status == TrainingVersion.Status.DRAFT,
            "title": version.title,
            "description": version.description,
            "learning_objectives": version.learning_objectives,
            "change_summary": version.change_summary,
            "delivery_type": version.delivery_type,
            "physical_delivery_notes": version.physical_delivery_notes,
            "attendance_required": version.attendance_required,
            "practical_evaluation_criteria": version.practical_evaluation_criteria,
            "practical_maximum_marks": str(version.practical_maximum_marks) if version.practical_maximum_marks is not None else "",
            "practical_passing_marks": str(version.practical_passing_marks) if version.practical_passing_marks is not None else "",
            "version_lock_token": lock_token,
        },
        "version_lock_token": lock_token,
        "modules": modules_payload,
        "final_assessment": assessments_data.get("final_assessment"),
        "question_bank": build_question_bank_picker_items() if include_question_bank else [],
    }


def resolve_training_builder_target(training) -> dict:
    """Read-only helper resolving draft, latest published, and latest version for a training."""
    versions = list(training.versions.all())
    versions.sort(key=lambda version: (-version.version_number, -version.pk))
    draft_version = next(
        (v for v in versions if v.status == TrainingVersion.Status.DRAFT),
        None,
    )
    latest_published_version = next(
        (v for v in versions if v.status == TrainingVersion.Status.PUBLISHED),
        None,
    )
    latest_version = versions[0] if versions else None
    return {
        "draft_version": draft_version,
        "latest_published_version": latest_published_version,
        "latest_version": latest_version,
    }


def _coerce_pk(value, *, label="Record"):
    try:
        pk = parse_int_value(value, allow_none=False, min_value=1)
    except ValueError as exc:
        raise Http404(f"{label} not found.") from exc
    return pk


def _require_actor(actor, permission=None):
    if actor is None or not getattr(actor, "is_authenticated", False) or not getattr(actor, "is_active", False):
        raise BuilderPermissionError("Authentication is required.")
    if permission and not actor.has_perm(permission):
        raise BuilderPermissionError(f"Missing required permission: {permission}.")


def _resolve_uploaded_file(uploaded_files, lesson_data, mod_idx, lesson_idx):
    if not uploaded_files:
        return None
    candidates = []
    if lesson_data.get("video_upload_key"):
        candidates.append(lesson_data["video_upload_key"])
    candidates.extend([
        f"video_{mod_idx}_{lesson_idx}",
        f"lesson_video_{mod_idx}_{lesson_idx}",
        f"modules.{mod_idx}.lessons.{lesson_idx}.video_file",
    ])
    if lesson_data.get("id"):
        candidates.extend([
            f"lesson_{lesson_data['id']}_video",
            f"video_lesson_{lesson_data['id']}",
        ])
    for key in candidates:
        if key in uploaded_files and uploaded_files[key] is not None:
            candidate = uploaded_files[key]
            if isinstance(candidate, (list, tuple)):
                candidate = candidate[0] if candidate else None
            if candidate is not None:
                return candidate
    return None


def _generate_unique_training_code(catalog_title, *, using):
    base = slugify(catalog_title or "").upper().replace("-", "_")
    base = re.sub(r"[^A-Z0-9_]", "", base)[:28] or "COURSE"
    for _ in range(10):
        suffix = secrets.token_hex(3).upper()
        candidate = f"{base}-{suffix}"[:40]
        if not Training.objects.using(using).filter(code__iexact=candidate).exists():
            return candidate
    raise BuilderValidationError({"training": {"code": ["Could not generate a unique training code. Enter one manually."]}})


def _is_training_code_conflict(exc, code, *, using, exclude_pk=None):
    if not isinstance(exc, IntegrityError) or not exc.args or exc.args[0] != 1062:
        return False
    qs = Training.objects.using(using).filter(code__iexact=code)
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    return qs.exists() or is_mysql_unique_constraint_conflict(exc, Training, "code")


def _lesson_changed(existing_lesson, lesson_data, new_position, *, has_new_upload):
    if has_new_upload:
        return True
    if (
        existing_lesson.title != lesson_data["title"]
        or existing_lesson.position != new_position
        or existing_lesson.content_type != lesson_data["content_type"]
        or existing_lesson.is_required != lesson_data["is_required"]
        or existing_lesson.minimum_watch_percent != Decimal(str(lesson_data["minimum_watch_percent"]))
    ):
        return True
    if lesson_data["content_type"] == Lesson.ContentType.TEXT and existing_lesson.body != lesson_data["body"]:
        return True
    return False


def _check_draft_permissions(
    actor,
    *,
    creating_training,
    creating_version,
    updating_training,
    modules_data,
    has_modules,
    existing_modules,
    existing_lessons,
    uploaded_files,
    publish,
):
    if creating_training:
        _require_actor(actor, "training.add_training")
    elif updating_training:
        _require_actor(actor, "training.change_training")

    if creating_version:
        _require_actor(actor, "training.add_trainingversion")
    else:
        _require_actor(actor, "training.change_trainingversion")

    if publish:
        _require_actor(actor, "training.change_trainingversion")

    if has_modules:
        kept_module_ids = set()
        kept_lesson_ids = set()
        for mod_idx, mod_data in enumerate(modules_data):
            mod_id = mod_data.get("id")
            if mod_id is None:
                _require_actor(actor, "training.add_module")
            else:
                kept_module_ids.add(mod_id)
                existing_mod = existing_modules.get(mod_id)
                if existing_mod is None or (
                    existing_mod.title != mod_data["title"]
                    or existing_mod.description != mod_data["description"]
                    or existing_mod.position != mod_idx + 1
                ):
                    _require_actor(actor, "training.change_module")

            for lesson_idx, lesson_data in enumerate(mod_data["lessons"]):
                lesson_id = lesson_data.get("id")
                if lesson_id is None:
                    _require_actor(actor, "training.add_lesson")
                else:
                    kept_lesson_ids.add(lesson_id)
                    existing_lesson = existing_lessons.get(lesson_id)
                    has_new_upload = _resolve_uploaded_file(uploaded_files, lesson_data, mod_idx, lesson_idx) is not None
                    if existing_lesson is None or _lesson_changed(
                        existing_lesson, lesson_data, lesson_idx + 1, has_new_upload=has_new_upload,
                    ):
                        _require_actor(actor, "training.change_lesson")

        if any(mid not in kept_module_ids for mid in existing_modules):
            _require_actor(actor, "training.change_module")
        if any(lid not in kept_lesson_ids for lid in existing_lessons):
            _require_actor(actor, "training.change_lesson")


def _validate_and_stage_lesson_uploads(
    sections,
    modules_data,
    uploaded_files,
    existing_modules,
    existing_lessons,
):
    """Validate all modules, lessons, and video uploads before any storage or DB write."""
    staged_videos = {}
    for mod_idx, mod_data in enumerate(modules_data):
        mod_key = str(mod_idx)
        mod_id = mod_data.get("id")
        if mod_id is not None and mod_id not in existing_modules:
            _add_module_error(sections, mod_key, "id", "This module does not belong to the active draft version.")
        if not mod_data["title"]:
            _add_module_error(sections, mod_key, "title", "Enter a module title.")
        elif len(mod_data["title"]) > 200:
            _add_module_error(sections, mod_key, "title", "Ensure this value has at most 200 characters.")

        for lesson_idx, lesson_data in enumerate(mod_data["lessons"]):
            lesson_key = str(lesson_idx)
            lesson_id = lesson_data.get("id")
            existing_lesson = None
            if lesson_id is not None:
                existing_lesson = existing_lessons.get(lesson_id)
                if existing_lesson is None:
                    _add_lesson_error(
                        sections, mod_key, lesson_key, "id",
                        "This lesson does not belong to the active draft version.",
                    )
                elif mod_id is None or existing_lesson.module_id != mod_id:
                    _add_lesson_error(
                        sections, mod_key, lesson_key, "id",
                        "Existing lessons cannot be moved to a different module.",
                    )

            if not lesson_data["title"]:
                _add_lesson_error(sections, mod_key, lesson_key, "title", "Enter a lesson title.")
            elif len(lesson_data["title"]) > 200:
                _add_lesson_error(sections, mod_key, lesson_key, "title", "Ensure this value has at most 200 characters.")

            content_type = lesson_data["content_type"]
            if content_type == Lesson.ContentType.TEXT:
                if not lesson_data["body"].strip():
                    _add_lesson_error(sections, mod_key, lesson_key, "body", "Enter the written lesson content.")
            elif content_type == Lesson.ContentType.VIDEO:
                uploaded = _resolve_uploaded_file(uploaded_files, lesson_data, mod_idx, lesson_idx)
                if uploaded is not None:
                    if not hasattr(uploaded, "read") or not hasattr(uploaded, "name"):
                        _add_lesson_error(sections, mod_key, lesson_key, "video_file", "Choose a valid video file.")
                    else:
                        if hasattr(uploaded, "seek"):
                            try:
                                uploaded.seek(0)
                            except OSError:
                                pass
                        try:
                            checksum, duration = video_upload_metadata(uploaded)
                        except ValidationError as exc:
                            _add_lesson_error(sections, mod_key, lesson_key, "video_file", exc.messages)
                        else:
                            staged_videos[(mod_idx, lesson_idx)] = (uploaded, checksum, duration)
                else:
                    can_keep = (
                        existing_lesson is not None
                        and lesson_data.get("keep_existing_video", True)
                        and existing_lesson.content_type == Lesson.ContentType.VIDEO
                        and bool(existing_lesson.video_file)
                        and bool(existing_lesson.video_duration_seconds)
                        and bool(existing_lesson.video_checksum)
                    )
                    if not can_keep:
                        _add_lesson_error(sections, mod_key, lesson_key, "video_file", "Choose a video file for this lesson.")
    return staged_videos


def _resolve_target_job_roles(sections, training_data, existing_role_ids, *, using):
    if "target_job_role_ids" not in training_data:
        return None
    requested_ids = training_data["target_job_role_ids"]
    if not requested_ids:
        return []
    roles_by_id = {
        role.pk: role
        for role in JobRole.objects.using(using).filter(pk__in=requested_ids).order_by("pk")
    }
    missing = [rid for rid in requested_ids if rid not in roles_by_id]
    if missing:
        _add_field_error(sections["training"], "target_job_role_ids", "One or more selected job roles do not exist.")
        return []
    inactive_new = [
        rid for rid in requested_ids
        if not roles_by_id[rid].is_active and rid not in existing_role_ids
    ]
    if inactive_new:
        _add_field_error(sections["training"], "target_job_role_ids", "Select only active job roles.")
        return []
    return [roles_by_id[rid] for rid in requested_ids]


def _save_and_maybe_publish(
    actor,
    payload,
    uploaded_files=None,
    *,
    training_id=None,
    version_id=None,
    using=None,
    publish=False,
    publication_revision=None,
):
    _require_actor(actor)
    if training_id is not None:
        training_id = _coerce_pk(training_id, label="Training")
    if version_id is not None:
        version_id = _coerce_pk(version_id, label="Training version")

    if payload is None and not publish:
        raise BuilderValidationError({"non_field_errors": ["Builder payload is required."]})
    if payload is None and version_id is None:
        raise BuilderValidationError({"non_field_errors": ["Provide a draft version or builder payload to publish."]})

    if payload is not None:
        normalized, payload_meta = _normalize_builder_payload_with_meta(payload, require_dict=True)
    else:
        normalized, payload_meta = None, None
    using = using or router.db_for_write(TrainingVersion)

    # Pre-check payload vs URL identifier consistency before touching DB locks.
    if normalized is not None:
        payload_training_id = (normalized.get("training") or {}).get("id")
        if training_id is not None and payload_training_id is not None and payload_training_id != training_id:
            raise BuilderValidationError({"training": {"id": ["Training identifier does not match target training."]}})
        payload_version_id = (normalized.get("version") or {}).get("id")
        if version_id is not None and payload_version_id is not None and payload_version_id != version_id:
            raise BuilderValidationError({"version": {"id": ["Version identifier does not match target version."]}})
        if training_id is None and payload_training_id is not None and version_id is None:
            training_id = payload_training_id

    # Entry permission fast-fail before opening the durable transaction.
    if training_id is None and version_id is None:
        _require_actor(actor, "training.add_training")
        _require_actor(actor, "training.add_trainingversion")
    elif version_id is None:
        _require_actor(actor, "training.add_trainingversion")
    else:
        _require_actor(actor, "training.change_trainingversion")
    if publish:
        _require_actor(actor, "training.change_trainingversion")

    pending_uploads: list[OwnedVideoUpload] = []
    commit_started = False
    try:
        with transaction.atomic(durable=True, using=using):
            creating_training = training_id is None and version_id is None
            creating_version = version_id is None

            # 1. Canonical lock order: Training -> TrainingVersion
            if version_id is not None:
                version = lock_builder_version(version_id, using=using, training_id=training_id)
                training = version.training
                if version.status != TrainingVersion.Status.DRAFT:
                    raise BuilderConflictError(_("This training version is no longer a draft and cannot be modified."))
            elif training_id is not None:
                training = get_object_or_404_using(Training, training_id, using=using, select_for_update=True)
                version = None
            else:
                training = None
                version = None

            if publish:
                try:
                    actor = require_lifecycle_permission(actor, "training.change_trainingversion", using=using)
                except PermissionDenied as exc:
                    raise BuilderPermissionError("You do not have permission to publish training versions.") from exc

            # Optimistic concurrency token verification on existing DRAFT edits.
            if version is not None and normalized is not None:
                expected_token = version.updated_at.isoformat() if version.updated_at else ""
                supplied_token = normalized.get("version_lock_token")
                if supplied_token not in (None, "") and supplied_token != expected_token:
                    if publish:
                        raise publication_revision_conflict()
                    raise BuilderConflictError()

            # 2. Lock existing Modules (ordered by pk) -> existing Lessons (ordered by pk)
            if version is not None:
                existing_modules = {
                    mod.pk: mod
                    for mod in Module.objects.using(using)
                    .filter(training_version_id=version.pk)
                    .order_by("pk")
                    .select_for_update()
                }
                existing_lessons = {
                    lesson.pk: lesson
                    for lesson in Lesson.objects.using(using)
                    .filter(module__training_version_id=version.pk)
                    .order_by("pk")
                    .select_for_update()
                }
            else:
                existing_modules = {}
                existing_lessons = {}

            if publish and version is not None:
                require_publication_revision(version, publication_revision)

            # Publish-only path when payload is None (no edits, just publish existing draft).
            if normalized is None:
                _publish_existing_draft_locked(actor, version, existing_modules, existing_lessons, using=using)
                commit_started = True
                return version

            # 3. Validate Training + Version + Modules + Lessons + Assessments BEFORE mutating DB or storage.
            sections = _empty_section_errors()
            training_data = normalized.get("training", {})
            version_data = normalized.get("version", {})
            has_training = payload_meta["has_training"]
            has_version = payload_meta["has_version"]
            has_modules = payload_meta["has_modules"] or creating_version
            modules_data = normalized.get("modules", [])

            existing_role_ids = (
                set(training.target_job_roles.using(using).values_list("pk", flat=True))
                if training is not None
                else set()
            )
            resolved_roles = _resolve_target_job_roles(sections, training_data, existing_role_ids, using=using)

            # Determine effective Training fields
            if creating_training:
                if not has_training:
                    _add_field_error(sections["training"], "code", "Enter a training code.")
                    _add_field_error(sections["training"], "catalog_title", "Enter a catalog title.")
                t_catalog_title = training_data.get("catalog_title", "")
                if not t_catalog_title:
                    _add_field_error(sections["training"], "catalog_title", "Enter a catalog title.")
                elif len(t_catalog_title) > 200:
                    _add_field_error(sections["training"], "catalog_title", "Ensure this value has at most 200 characters.")

                t_code = training_data.get("code", "")
                if not t_code:
                    if training_data.get("auto_generate_code"):
                        t_code = _generate_unique_training_code(t_catalog_title, using=using)
                    else:
                        _add_field_error(sections["training"], "code", "Enter a training code.")
                elif len(t_code) > 40:
                    _add_field_error(sections["training"], "code", "Ensure this value has at most 40 characters.")
                elif Training.objects.using(using).filter(code__iexact=t_code).exists():
                    _add_field_error(sections["training"], "code", "A training with this code already exists.")

                t_description = training_data.get("description", "")
                t_category = training_data.get("category", "")
                if len(t_category) > 120:
                    _add_field_error(sections["training"], "category", "Ensure this value has at most 120 characters.")
                t_is_active = training_data.get("is_active", True)
                training_will_change = True
            else:
                t_code = training_data.get("code", training.code) if has_training else training.code
                t_catalog_title = training_data.get("catalog_title", training.catalog_title) if has_training else training.catalog_title
                t_description = training_data.get("description", training.description) if has_training else training.description
                t_category = training_data.get("category", training.category) if has_training else training.category
                t_is_active = training_data.get("is_active", training.is_active) if has_training else training.is_active

                if has_training:
                    if not t_code:
                        _add_field_error(sections["training"], "code", "Enter a training code.")
                    elif len(t_code) > 40:
                        _add_field_error(sections["training"], "code", "Ensure this value has at most 40 characters.")
                    elif t_code != training.code and Training.objects.using(using).filter(code__iexact=t_code).exclude(pk=training.pk).exists():
                        _add_field_error(sections["training"], "code", "A training with this code already exists.")
                    if not t_catalog_title:
                        _add_field_error(sections["training"], "catalog_title", "Enter a catalog title.")
                    elif len(t_catalog_title) > 200:
                        _add_field_error(sections["training"], "catalog_title", "Ensure this value has at most 200 characters.")
                    if len(t_category) > 120:
                        _add_field_error(sections["training"], "category", "Ensure this value has at most 120 characters.")

                roles_changed = (
                    resolved_roles is not None
                    and sorted(role.pk for role in resolved_roles) != sorted(existing_role_ids)
                )
                training_will_change = bool(
                    t_code != training.code
                    or t_catalog_title != training.catalog_title
                    or t_description != training.description
                    or t_category != training.category
                    or t_is_active != training.is_active
                    or roles_changed
                )

            # Determine effective TrainingVersion fields
            if creating_version:
                v_title = version_data.get("title", "") if has_version else ""
                v_description = version_data.get("description", "") if has_version else ""
                v_objectives = version_data.get("learning_objectives", "") if has_version else ""
                v_change_summary = version_data.get("change_summary", "") if has_version else ""
                v_delivery_type = version_data.get("delivery_type", TrainingVersion.DeliveryType.DIGITAL) if has_version else TrainingVersion.DeliveryType.DIGITAL
            else:
                v_title = version_data.get("title", version.title) if has_version else version.title
                v_description = version_data.get("description", version.description) if has_version else version.description
                v_objectives = version_data.get("learning_objectives", version.learning_objectives) if has_version else version.learning_objectives
                v_change_summary = version_data.get("change_summary", version.change_summary) if has_version else version.change_summary
                v_delivery_type = version_data.get("delivery_type", version.delivery_type) if has_version else version.delivery_type
            physical_values = {
                name: version_data.get(name, getattr(version, name, default))
                for name, default in (
                    ("physical_delivery_notes", ""),
                    ("attendance_required", False),
                    ("practical_evaluation_criteria", ""),
                    ("practical_maximum_marks", None),
                    ("practical_passing_marks", None),
                )
            }
            delivery = TrainingVersion(delivery_type=v_delivery_type, **physical_values)

            if not v_title:
                _add_field_error(sections["version"], "title", "Enter a version title.")
            elif len(v_title) > 200:
                _add_field_error(sections["version"], "title", "Ensure this value has at most 200 characters.")

            if v_delivery_type not in TrainingVersion.DeliveryType.values:
                _add_field_error(sections["version"], "delivery_type", "Choose a valid delivery type.")
            elif publish:
                try:
                    delivery.validate_physical_configuration()
                except ValidationError as exc:
                    sections["non_field_errors"].extend(exc.messages)

            # Granular permission enforcement based on attempted mutations
            _check_draft_permissions(
                actor,
                creating_training=creating_training,
                creating_version=creating_version,
                updating_training=(not creating_training and training_will_change),
                modules_data=modules_data,
                has_modules=has_modules,
                existing_modules=existing_modules,
                existing_lessons=existing_lessons,
                uploaded_files=uploaded_files,
                publish=publish,
            )

            # Validate modules, lessons, and stage video metadata
            staged_videos = {}
            if has_modules:
                staged_videos = _validate_and_stage_lesson_uploads(
                    sections,
                    modules_data,
                    uploaded_files,
                    existing_modules,
                    existing_lessons,
                )

            # Validate publish-readiness module/lesson requirements.
            if publish and delivery.uses_digital_delivery:
                if has_modules:
                    if not modules_data:
                        sections["non_field_errors"].append("Publication requires at least one module.")
                    for mod_idx, mod_data in enumerate(modules_data):
                        if not mod_data["lessons"]:
                            _add_module_error(sections, str(mod_idx), "lessons", "Every published module must contain at least one lesson.")
                else:
                    if not existing_modules:
                        sections["non_field_errors"].append("Publication requires at least one module.")
                    else:
                        lesson_counts = {mid: 0 for mid in existing_modules}
                        for lesson in existing_lessons.values():
                            if lesson.module_id in lesson_counts:
                                lesson_counts[lesson.module_id] += 1
                        for mid, count in lesson_counts.items():
                            if count == 0:
                                sections["non_field_errors"].append("Every published module must contain at least one lesson.")
                                break

            # Validate assessments BEFORE writing anything to DB or media storage
            final_payload = normalized.get("final_assessment")
            quiz_payloads_by_key = {}
            should_sync_assessments = has_modules or payload_meta["has_final_assessment"] or creating_version
            serialized = (
                serialize_version_assessments_for_builder(version)
                if version is not None and (should_sync_assessments or publish)
                else {}
            )
            if not payload_meta["has_final_assessment"]:
                final_payload = serialized.get("final_assessment")
            if has_modules:
                for mod_idx, mod_data in enumerate(modules_data):
                    if mod_data.get("quiz") is not None:
                        quiz_payloads_by_key[str(mod_idx)] = mod_data["quiz"]
            elif serialized:
                # Partial payload omitted modules: preserve existing module quizzes.
                for mod_id, quiz_data in (serialized.get("quizzes_by_module_id") or {}).items():
                    if quiz_data is not None:
                        quiz_payloads_by_key[str(mod_id)] = quiz_data

            if publish and v_delivery_type == TrainingVersion.DeliveryType.PHYSICAL:
                modules_remain = modules_data if has_modules else existing_modules
                if modules_remain or final_payload is not None or quiz_payloads_by_key:
                    sections["non_field_errors"].append(
                        "Physical-only training cannot include online lessons or assessments. Choose Hybrid to keep them."
                    )
            require_assessment = publish and delivery.uses_digital_delivery
            if should_sync_assessments or require_assessment:
                try:
                    validate_builder_assessment_payload(
                        final_payload,
                        quiz_items_by_key=quiz_payloads_by_key,
                        require_complete=require_assessment,
                    )
                except AssessmentBuilderError as exc:
                    _merge_assessment_builder_errors(sections, exc)
                except ValidationError as exc:
                    sections["non_field_errors"].extend(str(m) for m in exc.messages)

            if _has_section_errors(sections):
                raise BuilderValidationError(sections)

            # 4. Persist Training
            if creating_training:
                training = Training(
                    code=t_code,
                    catalog_title=t_catalog_title,
                    description=t_description,
                    category=t_category,
                    is_active=t_is_active,
                    created_by=actor,
                )
                training._state.db = using
                try:
                    training.save(using=using)
                except IntegrityError as exc:
                    if _is_training_code_conflict(exc, t_code, using=using):
                        raise BuilderValidationError({"training": {"code": ["A training with this code already exists."]}}) from exc
                    raise
                except ValidationError as exc:
                    raise BuilderValidationError({"training": _error_dict_from_validation_error(exc)}) from exc

                if resolved_roles:
                    training.target_job_roles.set(resolved_roles)
                record_event(
                    actor,
                    "training.training.created",
                    training,
                    before={},
                    after={
                        **audit_snapshot(training),
                        "category": training.category,
                        "target_job_role_count": len(resolved_roles or []),
                    },
                )
            elif training_will_change:
                before_training = audit_snapshot(training)
                changed_training_fields = []
                for attr, new_val in (
                    ("code", t_code),
                    ("catalog_title", t_catalog_title),
                    ("description", t_description),
                    ("category", t_category),
                    ("is_active", t_is_active),
                ):
                    if getattr(training, attr) != new_val:
                        setattr(training, attr, new_val)
                        changed_training_fields.append(attr)

                if changed_training_fields:
                    try:
                        training.save(using=using)
                    except IntegrityError as exc:
                        if _is_training_code_conflict(exc, t_code, using=using, exclude_pk=training.pk):
                            raise BuilderValidationError({"training": {"code": ["A training with this code already exists."]}}) from exc
                        raise
                    except ValidationError as exc:
                        raise BuilderValidationError({"training": _error_dict_from_validation_error(exc)}) from exc

                if roles_changed:
                    training.target_job_roles.set(resolved_roles)
                    changed_training_fields.append("target_job_roles")

                record_event(
                    actor,
                    "training.training.updated",
                    training,
                    before=before_training,
                    after={**audit_snapshot(training), "changed_fields": changed_training_fields},
                )

            # 5. Persist TrainingVersion
            version_fields_changed = []
            if creating_version:
                latest_number = (
                    training.versions.using(using)
                    .aggregate(number=Max("version_number"))["number"]
                    or 0
                )
                version = TrainingVersion(
                    training=training,
                    version_number=latest_number + 1,
                    title=v_title,
                    description=v_description,
                    learning_objectives=v_objectives,
                    change_summary=v_change_summary,
                    delivery_type=v_delivery_type,
                    **physical_values,
                    status=TrainingVersion.Status.DRAFT,
                    created_by=actor,
                )
                version._state.db = using
                try:
                    version.save(using=using)
                except ValidationError as exc:
                    raise BuilderValidationError({"version": _error_dict_from_validation_error(exc)}) from exc
                record_event(
                    actor,
                    "training.trainingversion.created",
                    version,
                    before={},
                    after={**audit_snapshot(version), "delivery_type": version.delivery_type},
                )
            else:
                before_version = audit_snapshot(version)
                for attr, new_val in (
                    ("title", v_title),
                    ("description", v_description),
                    ("learning_objectives", v_objectives),
                    ("change_summary", v_change_summary),
                    ("delivery_type", v_delivery_type),
                    *physical_values.items(),
                ):
                    if getattr(version, attr) != new_val:
                        setattr(version, attr, new_val)
                        version_fields_changed.append(attr)

                if version_fields_changed:
                    try:
                        version.save(using=using)
                    except ValidationError as exc:
                        raise BuilderValidationError({"version": _error_dict_from_validation_error(exc)}) from exc
                    record_event(
                        actor,
                        "training.trainingversion.updated",
                        version,
                        before=before_version,
                        after={**audit_snapshot(version), "changed_fields": version_fields_changed},
                    )

            # 6. Persist Modules & Lessons (leaves-first deletions + two-phase repositioning + OwnedVideoUpload)
            curriculum_mutated = False
            if has_modules:
                module_map, removed_modules, curriculum_mutated = _sync_modules_and_lessons(
                    actor,
                    version,
                    modules_data,
                    existing_modules,
                    existing_lessons,
                    staged_videos,
                    pending_uploads,
                    using=using,
                )
            else:
                module_map = {str(mod.pk): mod for mod in existing_modules.values()}
                removed_modules = []

            # 7. Sync Assessments (creates/updates module quizzes & final assessment, deletes removed quizzes)
            assessments_mutated = False
            if should_sync_assessments:
                try:
                    sync_version_assessments_locked(
                        actor,
                        version,
                        module_map,
                        final_payload,
                        quiz_payloads_by_key=quiz_payloads_by_key,
                        require_complete=require_assessment,
                        using=using,
                    )
                    assessments_mutated = True
                except AssessmentBuilderError as exc:
                    err_sections = _empty_section_errors()
                    _merge_assessment_builder_errors(err_sections, exc)
                    raise BuilderValidationError(err_sections) from exc
                except PermissionDenied as exc:
                    raise BuilderPermissionError("You do not have permission to update assessments.") from exc
                except ValidationError as exc:
                    raise BuilderValidationError({"non_field_errors": [str(m) for m in exc.messages]}) from exc

            # 8. Delete removed draft modules AFTER their lessons and quizzes have been deleted (PROTECT-safe)
            for removed_mod in removed_modules:
                before_mod = audit_snapshot(removed_mod)
                record_event(
                    actor,
                    "training.module.deleted",
                    removed_mod,
                    before=before_mod,
                    after={},
                )
                removed_mod.delete(using=using)
                curriculum_mutated = True

            # Advance version.updated_at when any curriculum/assessment change occurred without a version field write,
            # so version_lock_token stays strictly monotonic across all draft edits.
            if not creating_version and not version_fields_changed and (curriculum_mutated or assessments_mutated):
                version.save(using=using)

            # 9. Atomic Publication (if requested)
            if publish:
                module_id_to_key = {mod.pk: key for key, mod in module_map.items()}
                _freeze_and_publish_locked(actor, version, using=using, module_id_to_key=module_id_to_key)

            commit_started = True
        return version
    except BaseException:
        for owned in reversed(pending_uploads):
            owned.cleanup_if_unreferenced(commit_started=commit_started)
        raise


def get_object_or_404_using(model, pk, *, using, select_for_update=False, **filters):
    qs = model.objects.using(using)
    if select_for_update:
        qs = qs.select_for_update()
    try:
        return qs.get(pk=pk, **filters)
    except model.DoesNotExist as exc:
        raise Http404(f"{model._meta.verbose_name} not found.") from exc


def _sync_modules_and_lessons(
    actor,
    version,
    modules_data,
    existing_modules,
    existing_lessons,
    staged_videos,
    pending_uploads,
    *,
    using,
):
    mutated = False
    kept_module_ids = {mod["id"] for mod in modules_data if mod.get("id") is not None}
    kept_lesson_ids = {
        lesson["id"]
        for mod in modules_data
        for lesson in mod["lessons"]
        if lesson.get("id") is not None
    }

    # Step 1: Delete removed draft lessons first (leaves-first).
    removed_lessons = [
        existing_lessons[lid]
        for lid in sorted(existing_lessons)
        if lid not in kept_lesson_ids
    ]
    for removed_lesson in removed_lessons:
        before_lesson = audit_snapshot(removed_lesson)
        record_event(
            actor,
            "training.lesson.deleted",
            removed_lesson,
            before=before_lesson,
            after={},
        )
        removed_lesson.delete(using=using)
        mutated = True

    # Step 2: Two-phase module repositioning.
    # Capture original snapshots before temporary moves so unchanged modules aren't falsely audited.
    original_module_state = {
        mid: {
            "snapshot": audit_snapshot(mod),
            "title": mod.title,
            "description": mod.description,
            "position": mod.position,
        }
        for mid, mod in existing_modules.items()
        if mid in kept_module_ids
    }
    removed_modules = [
        existing_modules[mid]
        for mid in sorted(existing_modules)
        if mid not in kept_module_ids
    ]
    target_module_positions = {
        mod["id"]: mod_idx + 1
        for mod_idx, mod in enumerate(modules_data)
        if mod.get("id") is not None
    }
    needed_positions = set(range(1, len(modules_data) + 1))

    # Move removed modules out of 1..N so new/reordered modules cannot collide on unique_module_position.
    for idx, rem_mod in enumerate(removed_modules):
        if rem_mod.position in needed_positions or rem_mod.position >= TEMP_POSITION_BASE:
            rem_mod.position = REMOVED_TEMP_POSITION_BASE + idx
            rem_mod.save(using=using)

    # Move kept modules whose position changes or collides with another target position to TEMP_POSITION_BASE.
    kept_modules_to_shift = [
        existing_modules[mid]
        for mid in sorted(kept_module_ids)
        if existing_modules[mid].position != target_module_positions[mid]
    ]
    if kept_modules_to_shift:
        for idx, mod in enumerate(kept_modules_to_shift):
            mod.position = TEMP_POSITION_BASE + idx
            mod.save(using=using)

    # Step 3: Create/update modules in final 1..N order.
    module_map = {}
    for mod_idx, mod_data in enumerate(modules_data):
        final_pos = mod_idx + 1
        mod_id = mod_data.get("id")
        if mod_id is None:
            module = Module(
                training_version=version,
                title=mod_data["title"],
                description=mod_data["description"],
                position=final_pos,
            )
            module._state.db = using
            try:
                module.save(using=using)
            except ValidationError as exc:
                raise BuilderValidationError({
                    "modules": {str(mod_idx): _error_dict_from_validation_error(exc)},
                }) from exc
            record_event(
                actor,
                "training.module.created",
                module,
                before={},
                after=audit_snapshot(module),
            )
            mutated = True
        else:
            module = existing_modules[mod_id]
            orig = original_module_state[mod_id]
            changed_mod_fields = []
            for attr, new_val in (
                ("title", mod_data["title"]),
                ("description", mod_data["description"]),
                ("position", final_pos),
            ):
                if orig[attr] != new_val:
                    changed_mod_fields.append(attr)

            if changed_mod_fields or module.position != final_pos:
                module.title = mod_data["title"]
                module.description = mod_data["description"]
                module.position = final_pos
                try:
                    module.save(using=using)
                except ValidationError as exc:
                    raise BuilderValidationError({
                        "modules": {str(mod_idx): _error_dict_from_validation_error(exc)},
                    }) from exc
                if changed_mod_fields:
                    record_event(
                        actor,
                        "training.module.updated",
                        module,
                        before=orig["snapshot"],
                        after={**audit_snapshot(module), "changed_fields": changed_mod_fields},
                    )
                    mutated = True

        module_map[str(mod_idx)] = module

        # Step 4: Two-phase lesson repositioning and creation/updating within this module.
        lessons_data = mod_data["lessons"]
        module_kept_lessons = {
            lesson_data["id"]: existing_lessons[lesson_data["id"]]
            for lesson_data in lessons_data
            if lesson_data.get("id") is not None
        }
        original_lesson_state = {
            lid: {
                "snapshot": audit_snapshot(lesson),
                "title": lesson.title,
                "position": lesson.position,
                "content_type": lesson.content_type,
                "body": lesson.body,
                "is_required": lesson.is_required,
                "minimum_watch_percent": lesson.minimum_watch_percent,
            }
            for lid, lesson in module_kept_lessons.items()
        }
        target_lesson_positions = {
            lesson_data["id"]: l_idx + 1
            for l_idx, lesson_data in enumerate(lessons_data)
            if lesson_data.get("id") is not None
        }
        lessons_to_shift = [
            module_kept_lessons[lid]
            for lid in sorted(module_kept_lessons)
            if module_kept_lessons[lid].position != target_lesson_positions[lid]
        ]
        for idx, lesson in enumerate(lessons_to_shift):
            lesson.position = TEMP_POSITION_BASE + idx
            try:
                lesson.save(using=using)
            except ValidationError as exc:
                raise BuilderValidationError({
                    "modules": {
                        str(mod_idx): {
                            "lessons": {
                                str(next(i for i, d in enumerate(lessons_data) if d.get("id") == lesson.pk)): _error_dict_from_validation_error(
                                    exc, lesson_video_map=True,
                                ),
                            },
                        },
                    },
                }) from exc

        for lesson_idx, lesson_data in enumerate(lessons_data):
            final_lesson_pos = lesson_idx + 1
            lesson_id = lesson_data.get("id")
            creating_lesson = lesson_id is None
            staged_video = staged_videos.get((mod_idx, lesson_idx))

            if creating_lesson:
                lesson = Lesson(module=module)
                lesson._state.db = using
                changed_lesson_fields = [
                    "title", "position", "content_type", "is_required", "minimum_watch_percent",
                ]
                orig_lesson = None
            else:
                lesson = module_kept_lessons[lesson_id]
                orig_lesson = original_lesson_state[lesson_id]
                changed_lesson_fields = []
                lesson_watch_pct = Decimal(str(lesson_data["minimum_watch_percent"]))
                for attr, new_val in (
                    ("title", lesson_data["title"]),
                    ("position", final_lesson_pos),
                    ("content_type", lesson_data["content_type"]),
                    ("is_required", lesson_data["is_required"]),
                    ("minimum_watch_percent", lesson_watch_pct),
                ):
                    if orig_lesson[attr] != new_val:
                        changed_lesson_fields.append(attr)
                if lesson_data["content_type"] == Lesson.ContentType.TEXT and orig_lesson["body"] != lesson_data["body"]:
                    changed_lesson_fields.append("body")
                if staged_video is not None:
                    changed_lesson_fields.append("video_file")

            if creating_lesson or changed_lesson_fields or lesson.position != final_lesson_pos:
                lesson.title = lesson_data["title"]
                lesson.position = final_lesson_pos
                lesson.content_type = lesson_data["content_type"]
                lesson.is_required = lesson_data["is_required"]
                lesson.minimum_watch_percent = Decimal(str(lesson_data["minimum_watch_percent"]))

                if lesson_data["content_type"] == Lesson.ContentType.TEXT:
                    lesson.body = lesson_data["body"]
                    lesson.video_file = ""
                    lesson.video_duration_seconds = None
                    lesson.video_checksum = ""
                else:
                    lesson.body = ""
                    if staged_video is not None:
                        uploaded, checksum, duration = staged_video
                        lesson.video_checksum = checksum
                        lesson.video_duration_seconds = math.ceil(duration)
                        try:
                            owned = OwnedVideoUpload(lesson, uploaded)
                            pending_uploads.append(owned)
                            name = owned.save(uploaded, lesson._meta.get_field("video_file").max_length)
                            # Already stored via OwnedVideoUpload; assign path string directly.
                            lesson.video_file = name
                        except OSError as exc:
                            raise VideoStorageUnavailable from exc

                try:
                    lesson.save(using=using)
                    if staged_video is not None:
                        save_video_duration(checksum, duration, using=using)
                except ValidationError as exc:
                    raise BuilderValidationError({
                        "modules": {
                            str(mod_idx): {
                                "lessons": {
                                    str(lesson_idx): _error_dict_from_validation_error(exc, lesson_video_map=True),
                                },
                            },
                        },
                    }) from exc

                if creating_lesson:
                    record_event(
                        actor,
                        "training.lesson.created",
                        lesson,
                        before={},
                        after=audit_snapshot(lesson),
                    )
                    mutated = True
                elif changed_lesson_fields:
                    record_event(
                        actor,
                        "training.lesson.updated",
                        lesson,
                        before=orig_lesson["snapshot"],
                        after={**audit_snapshot(lesson), "changed_fields": changed_lesson_fields},
                    )
                    mutated = True

    return module_map, removed_modules, mutated


def _publish_existing_draft_locked(actor, version, existing_modules, existing_lessons, *, using):
    if not version.uses_digital_delivery:
        # The version validates the persisted physical rules and lack of digital content.
        _freeze_and_publish_locked(actor, version, using=using)
        return

    sections = _empty_section_errors()
    if not existing_modules:
        sections["non_field_errors"].append("Publication requires at least one module.")
    else:
        lesson_counts = {mid: 0 for mid in existing_modules}
        for lesson in existing_lessons.values():
            if lesson.module_id in lesson_counts:
                lesson_counts[lesson.module_id] += 1
        if any(count == 0 for count in lesson_counts.values()):
            sections["non_field_errors"].append("Every published module must contain at least one lesson.")

    validate_saved_builder_assessments(version, sections)

    if _has_section_errors(sections):
        raise BuilderValidationError(sections)

    _freeze_and_publish_locked(
        actor,
        version,
        using=using,
        module_id_to_key={mid: str(mid) for mid in existing_modules},
    )


def validate_saved_builder_assessments(version, sections=None):
    sections = sections if sections is not None else _empty_section_errors()
    serialized = serialize_version_assessments_for_builder(version)
    quizzes = {
        str(k): v
        for k, v in (serialized.get("quizzes_by_module_id") or {}).items()
        if v is not None
    }
    try:
        validate_builder_assessment_payload(
            serialized.get("final_assessment"),
            quiz_items_by_key=quizzes,
            require_complete=True,
        )
    except AssessmentBuilderError as exc:
        _merge_assessment_builder_errors(sections, exc)
    except ValidationError as exc:
        sections["non_field_errors"].extend(str(m) for m in exc.messages)

    if _has_section_errors(sections):
        raise BuilderValidationError(sections)


def _freeze_and_publish_locked(actor, version, *, using, module_id_to_key=None):
    if version.uses_digital_delivery:
        try:
            freeze_version_draft_revisions(actor, version, using=using)
        except AssessmentBuilderError as exc:
            sections = _empty_section_errors()
            _merge_assessment_builder_errors(sections, exc, module_id_to_key=module_id_to_key)
            raise BuilderValidationError(sections) from exc
        except PermissionDenied as exc:
            raise BuilderPermissionError("You do not have permission to freeze question revisions.") from exc
        except ValidationError as exc:
            raise BuilderValidationError({"non_field_errors": [str(m) for m in exc.messages]}) from exc

    try:
        publish_locked_version(actor, version)
    except ValidationError as exc:
        raise BuilderValidationError({"non_field_errors": [str(m) for m in exc.messages]}) from exc


def publish_locked_version(actor, version):
    """Validate publication and audit it within the caller's transaction."""
    before_publish = audit_snapshot(version)
    version.status = TrainingVersion.Status.PUBLISHED
    version.published_at = timezone.now()
    version.published_by = actor
    version.save(using=version._state.db)
    record_event(
        actor,
        "training.trainingversion.published",
        version,
        before=before_publish,
        after=audit_snapshot(version),
    )


def save_builder_draft(
    actor,
    payload,
    uploaded_files=None,
    *,
    training_id=None,
    version_id=None,
    using=None,
) -> TrainingVersion:
    """Create or update a training catalog + draft version + curriculum + assessments atomically."""
    return _save_and_maybe_publish(
        actor,
        payload,
        uploaded_files=uploaded_files,
        training_id=training_id,
        version_id=version_id,
        using=using,
        publish=False,
    )


def publish_builder_version(
    actor,
    payload=None,
    uploaded_files=None,
    *,
    training_id=None,
    version_id=None,
    using=None,
    publication_revision=None,
) -> TrainingVersion:
    """Atomically save any edits, freeze draft revisions, validate readiness, and publish."""
    return _save_and_maybe_publish(
        actor,
        payload,
        uploaded_files=uploaded_files,
        training_id=training_id,
        version_id=version_id,
        using=using,
        publish=True,
        publication_revision=publication_revision,
    )


def clone_published_version_to_draft(actor, source_version_id, *, using=None) -> tuple[TrainingVersion, bool]:
    """Reuse an existing active draft or clone a published/retired version into a new draft."""
    _require_actor(actor, "training.add_trainingversion")
    source_version_id = _coerce_pk(source_version_id, label="Training version")
    using = using or router.db_for_write(TrainingVersion)

    with transaction.atomic(durable=True, using=using):
        source_ref = (
            TrainingVersion.objects.using(using)
            .values("pk", "training_id")
            .filter(pk=source_version_id)
            .first()
        )
        if source_ref is None:
            raise Http404("Source training version not found.")

        training = get_object_or_404_using(
            Training, source_ref["training_id"], using=using, select_for_update=True,
        )
        try:
            actor = require_lifecycle_permission(actor, "training.add_trainingversion", using=using)
        except PermissionDenied as exc:
            raise BuilderPermissionError("You do not have permission to create a draft version.") from exc

        existing_draft = (
            training.versions.using(using)
            .select_for_update()
            .filter(status=TrainingVersion.Status.DRAFT)
            .order_by("-version_number", "-pk")
            .first()
        )
        if existing_draft is not None:
            return existing_draft, False

        source_version = get_object_or_404_using(
            TrainingVersion, source_version_id, using=using, select_for_update=True, training_id=training.pk,
        )
        if source_version.status not in (TrainingVersion.Status.PUBLISHED, TrainingVersion.Status.RETIRED):
            raise BuilderConflictError("Only published or retired versions can be cloned into a new draft.")

        source_modules = list(
            Module.objects.using(using)
            .filter(training_version_id=source_version.pk)
            .order_by("pk")
            .select_for_update()
        )
        source_lessons = list(
            Lesson.objects.using(using)
            .filter(module__training_version_id=source_version.pk)
            .order_by("pk")
            .select_for_update()
        )

        latest_number = (
            training.versions.using(using)
            .aggregate(number=Max("version_number"))["number"]
            or 0
        )
        new_draft = TrainingVersion(
            training=training,
            version_number=latest_number + 1,
            title=source_version.title,
            description=source_version.description,
            learning_objectives=source_version.learning_objectives,
            change_summary=source_version.change_summary,
            delivery_type=source_version.delivery_type,
            physical_delivery_notes=source_version.physical_delivery_notes,
            attendance_required=source_version.attendance_required,
            practical_evaluation_criteria=source_version.practical_evaluation_criteria,
            practical_maximum_marks=source_version.practical_maximum_marks,
            practical_passing_marks=source_version.practical_passing_marks,
            status=TrainingVersion.Status.DRAFT,
            created_by=actor,
        )
        new_draft._state.db = using
        new_draft.save(using=using)
        _clone_delivery_definitions(source_version, new_draft, using=using)

        lessons_by_module = {}
        for lesson in source_lessons:
            lessons_by_module.setdefault(lesson.module_id, []).append(lesson)

        module_clone_map = {}
        lesson_ids = {}
        for src_mod in sorted(source_modules, key=lambda m: (m.position, m.pk)):
            new_mod = Module(
                training_version=new_draft,
                title=src_mod.title,
                description=src_mod.description,
                position=src_mod.position,
            )
            new_mod._state.db = using
            new_mod.save(using=using)
            module_clone_map[src_mod.pk] = new_mod

            for src_lesson in sorted(lessons_by_module.get(src_mod.pk, []), key=lambda l: (l.position, l.pk)):
                is_video = src_lesson.content_type == Lesson.ContentType.VIDEO
                new_lesson = Lesson(
                    module=new_mod,
                    title=src_lesson.title,
                    position=src_lesson.position,
                    content_type=src_lesson.content_type,
                    body="" if is_video else src_lesson.body,
                    video_file=src_lesson.video_file.name if is_video else "",
                    video_duration_seconds=src_lesson.video_duration_seconds if is_video else None,
                    video_checksum=src_lesson.video_checksum if is_video else "",
                    is_required=src_lesson.is_required,
                    minimum_watch_percent=src_lesson.minimum_watch_percent,
                )
                new_lesson._state.db = using
                new_lesson.save(using=using)
                lesson_ids[src_lesson.pk] = new_lesson.pk

        try:
            assessment_ids, item_ids = clone_version_assessments(
                actor, source_version, new_draft, module_clone_map, using=using,
            )
        except AssessmentBuilderError as exc:
            err_sections = _empty_section_errors()
            _merge_assessment_builder_errors(err_sections, exc)
            raise BuilderValidationError(err_sections) from exc
        except PermissionDenied as exc:
            raise BuilderPermissionError("You do not have permission to clone assessments.") from exc

        copy_draft_translation(actor, source_version, new_draft, {
            "module": {source_id: module.pk for source_id, module in module_clone_map.items()},
            "lesson": lesson_ids,
            "assessment": assessment_ids,
            "question": item_ids,
        }, using=using)

        record_event(
            actor,
            "training.trainingversion.created",
            new_draft,
            before={},
            after={
                **audit_snapshot(new_draft),
                "cloned_from_version_id": source_version.pk,
                "cloned_from_version_number": source_version.version_number,
            },
        )
        return new_draft, True


def _clone_delivery_definitions(source, draft, *, using):
    common = ("position", "prompt", "prompt_hi", "kind", "required", "maximum_rating")
    for manager, fields in (
        (source.practical_checklist, (*common, "minimum_rating")),
        (source.feedback_questions, common),
    ):
        for definition in manager.using(using).all():
            manager.model.objects.using(using).create(
                training_version=draft, **{field: getattr(definition, field) for field in fields},
            )


def _strip_sensitive_preview_keys(value):
    if isinstance(value, dict):
        return {
            k: _strip_sensitive_preview_keys(v)
            for k, v in value.items()
            if k not in _SENSITIVE_PREVIEW_KEYS
        }
    if isinstance(value, list):
        return [_strip_sensitive_preview_keys(item) for item in value]
    return value


def _build_preview_status_banners(version, *, mode):
    banners = []
    if version.status == TrainingVersion.Status.DRAFT:
        banners.append({
            "level": "warning",
            "code": "draft",
            "title": "Draft Preview",
            "message": "This training version is a draft and is not yet published for learner assignments.",
        })
    elif version.status == TrainingVersion.Status.PUBLISHED:
        banners.append({
            "level": "info",
            "code": "published",
            "title": "Published Version",
            "message": f"Viewing published version v{version.version_number} (read-only).",
        })
    elif version.status == TrainingVersion.Status.RETIRED:
        banners.append({
            "level": "secondary",
            "code": "retired",
            "title": "Retired Version",
            "message": f"Viewing retired version v{version.version_number} (historical read-only).",
        })

    if mode == "learner":
        banners.append({
            "level": "info",
            "code": "learner_preview",
            "title": "Learner Preview",
            "message": "Answer keys and explanations are hidden in learner preview mode.",
        })
    else:
        banners.append({
            "level": "info",
            "code": "author_preview",
            "title": "Author Preview",
            "message": "Showing full author review data including answer keys and explanations.",
        })
    return banners


def build_course_preview_context(version, *, mode="learner", actor=None) -> dict:
    """Build course preview context in either 'learner' (scrubbed) or 'author' mode."""
    normalized_mode = (mode or "learner").strip().lower()
    if normalized_mode not in ("learner", "author"):
        raise BuilderValidationError({"non_field_errors": ["Preview mode must be 'learner' or 'author'."]})

    if normalized_mode == "author":
        if (
            actor is None
            or not getattr(actor, "is_authenticated", False)
            or not getattr(actor, "is_active", False)
            or not actor.has_perm("training.view_trainingversion")
            or not actor.has_perm("training.change_trainingversion")
        ):
            raise BuilderPermissionError("Author preview requires training version view and change permissions.")

    training = version.training
    target_job_roles = list(training.target_job_roles.order_by("name", "pk"))
    assessments_data = serialize_version_assessments_for_builder(version)
    quizzes_by_module_id = assessments_data.get("quizzes_by_module_id") or {}

    def _prepare_assessment(assessment_data):
        if assessment_data is None:
            return None
        if normalized_mode == "learner":
            scrubbed = scrub_assessment_for_learner_preview(assessment_data)
            return _strip_sensitive_preview_keys(scrubbed)
        return assessment_data

    preview_modules = []
    lesson_count = 0
    quiz_count = 0
    modules = list(version.modules.prefetch_related("lessons").order_by("position", "pk"))
    for module in modules:
        lessons = sorted(module.lessons.all(), key=lambda item: (item.position, item.pk))
        lesson_count += len(lessons)
        raw_quiz = quizzes_by_module_id.get(module.pk)
        if raw_quiz is None:
            raw_quiz = quizzes_by_module_id.get(str(module.pk))
        prepared_quiz = _prepare_assessment(raw_quiz)
        if prepared_quiz is not None:
            quiz_count += 1
        preview_modules.append({
            "id": module.pk,
            "title": module.title,
            "description": module.description,
            "position": module.position,
            "lessons": [
                {
                    "id": lesson.pk,
                    "title": lesson.title,
                    "position": lesson.position,
                    "content_type": lesson.content_type,
                    "body": lesson.body if lesson.content_type == Lesson.ContentType.TEXT else "",
                    "is_required": lesson.is_required,
                    "minimum_watch_percent": str(lesson.minimum_watch_percent),
                    "has_video": bool(lesson.content_type == Lesson.ContentType.VIDEO and lesson.video_file),
                    "video_duration_seconds": lesson.video_duration_seconds if lesson.content_type == Lesson.ContentType.VIDEO else None,
                }
                for lesson in lessons
            ],
            "quiz": prepared_quiz,
        })

    prepared_final = _prepare_assessment(assessments_data.get("final_assessment"))
    return {
        "training": training,
        "version": version,
        "mode": normalized_mode,
        "is_author_preview": normalized_mode == "author",
        "is_learner_preview": normalized_mode == "learner",
        "status_banners": _build_preview_status_banners(version, mode=normalized_mode),
        "delivery_type": version.delivery_type,
        "delivery_type_label": version.get_delivery_type_display(),
        "physical_delivery_notes": version.physical_delivery_notes,
        "attendance_required": version.attendance_required,
        "practical_evaluation_criteria": version.practical_evaluation_criteria,
        "practical_maximum_marks": version.practical_maximum_marks,
        "practical_passing_marks": version.practical_passing_marks,
        "category": training.category,
        "target_job_roles": target_job_roles,
        "modules": preview_modules,
        "final_assessment": prepared_final,
        "lesson_count": lesson_count,
        "quiz_count": quiz_count,
        "has_final_assessment": prepared_final is not None,
    }
