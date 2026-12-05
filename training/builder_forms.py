"""Form parsing and metadata helpers for the unified training builder."""

import json

from assessments.models import QuestionRevision
from organization.models import JobRole

from .builder_services import (
    BuilderValidationError,
    normalize_builder_payload,
    parse_bool_value,
    parse_decimal_value,
    parse_int_list,
    parse_int_value,
    parse_str_value,
)
from .models import Lesson, Training, TrainingVersion


def get_available_job_roles():
    """Return active JobRoles ordered alphabetically for target-role pickers."""
    return JobRole.objects.filter(is_active=True).order_by("name", "pk")


def get_delivery_type_choices() -> list[dict]:
    """Return TrainingVersion delivery type options with publishability flags."""
    return [
        {
            "value": value,
            "label": label,
            "publishable": True,
        }
        for value, label in TrainingVersion.DeliveryType.choices
    ]


def get_lesson_content_type_choices() -> list[dict]:
    """Return Lesson content type choices."""
    return [
        {"value": value, "label": label}
        for value, label in Lesson.ContentType.choices
    ]


def get_question_type_choices() -> list[dict]:
    """Return QuestionRevision question type choices with Phase A7 publishability flags."""
    publishable_types = {
        QuestionRevision.QuestionType.SINGLE_CHOICE,
        QuestionRevision.QuestionType.TRUE_FALSE,
    }
    return [
        {
            "value": value,
            "label": label,
            "publishable": value in publishable_types,
        }
        for value, label in QuestionRevision.QuestionType.choices
    ]


def get_existing_training_categories() -> list[str]:
    """Return distinct non-empty catalog categories already used in Training."""
    return list(
        Training.objects.exclude(category="")
        .order_by("category")
        .values_list("category", flat=True)
        .distinct()
    )


def get_builder_metadata() -> dict:
    """Return all catalog/version/curriculum/assessment choices needed by the builder UI."""
    return {
        "job_roles": [
            {"id": role.pk, "code": role.code, "name": role.name}
            for role in get_available_job_roles()
        ],
        "delivery_types": get_delivery_type_choices(),
        "lesson_content_types": get_lesson_content_type_choices(),
        "question_types": get_question_type_choices(),
        "existing_categories": get_existing_training_categories(),
    }


def _extract_uploaded_files(files_data) -> dict:
    uploaded_files = {}
    if not files_data:
        return uploaded_files
    for key in files_data:
        file_obj = files_data[key]
        if file_obj is not None:
            uploaded_files[str(key)] = file_obj
    return uploaded_files


def _first_present(post_data, keys, *, default=None):
    for key in keys:
        if key in post_data:
            return post_data[key]
    return default


def _post_list_value(post_data, keys):
    for key in keys:
        if key in post_data:
            if hasattr(post_data, "getlist"):
                return post_data.getlist(key)
            return post_data[key]
    return None


def _parse_non_js_fallback(post_data, uploaded_files) -> dict:
    errors = {
        "training": {},
        "version": {},
        "modules": {},
        "final_assessment": {},
        "non_field_errors": [],
    }

    training_payload = {}
    for field_name, keys in (
        ("code", ("code", "training_code")),
        ("catalog_title", ("catalog_title", "training_catalog_title")),
        ("description", ("training_description", "catalog_description")),
        ("category", ("category", "training_category")),
    ):
        val = _first_present(post_data, keys)
        if val is not None:
            training_payload[field_name] = val

    if "training_id" in post_data:
        training_payload["id"] = post_data["training_id"]
    if "auto_generate_code" in post_data:
        training_payload["auto_generate_code"] = post_data["auto_generate_code"]

    is_active_val = _first_present(post_data, ("is_active", "training_is_active"))
    if is_active_val is not None:
        training_payload["is_active"] = is_active_val
    elif "is_active_present" in post_data or "training_is_active_present" in post_data:
        training_payload["is_active"] = False

    role_ids = _post_list_value(post_data, ("target_job_role_ids", "target_job_roles"))
    if role_ids is not None:
        training_payload["target_job_role_ids"] = role_ids
    elif "target_job_role_ids_present" in post_data:
        training_payload["target_job_role_ids"] = []

    version_payload = {}
    for field_name, keys in (
        ("title", ("version_title", "title")),
        ("description", ("version_description", "description")),
        ("learning_objectives", ("learning_objectives",)),
        ("change_summary", ("change_summary",)),
        ("delivery_type", ("delivery_type",)),
        ("physical_delivery_notes", ("physical_delivery_notes",)),
        ("practical_evaluation_criteria", ("practical_evaluation_criteria",)),
        ("practical_maximum_marks", ("practical_maximum_marks",)),
        ("practical_passing_marks", ("practical_passing_marks",)),
        ("version_lock_token", ("version_lock_token",)),
    ):
        val = _first_present(post_data, keys)
        if val is not None:
            version_payload[field_name] = val
    if "attendance_required_present" in post_data:
        version_payload["attendance_required"] = "attendance_required" in post_data
    if "version_id" in post_data:
        version_payload["id"] = post_data["version_id"]

    payload = {
        "training": training_payload,
        "version": version_payload,
    }
    if "version_lock_token" in post_data:
        payload["version_lock_token"] = post_data["version_lock_token"]

    # Optional non-JS single-module / single-lesson inputs
    has_module_fields = any(
        key in post_data and str(post_data.get(key, "")).strip() != ""
        for key in ("module_title", "lesson_title", "lesson_body")
    ) or any(key in uploaded_files for key in ("video_file", "lesson_video_file"))
    if has_module_fields:
        lessons = []
        has_lesson_fields = any(
            key in post_data and str(post_data.get(key, "")).strip() != ""
            for key in ("lesson_title", "lesson_body", "lesson_content_type")
        ) or any(key in uploaded_files for key in ("video_file", "lesson_video_file"))
        if has_lesson_fields:
            upload_key = None
            if "lesson_video_file" in uploaded_files:
                upload_key = "lesson_video_file"
            elif "video_file" in uploaded_files:
                upload_key = "video_file"

            lesson_entry = {
                "id": post_data.get("lesson_id") or None,
                "title": post_data.get("lesson_title", ""),
                "position": 1,
                "content_type": post_data.get("lesson_content_type") or (
                    Lesson.ContentType.VIDEO if upload_key else Lesson.ContentType.TEXT
                ),
                "body": post_data.get("lesson_body", ""),
            }
            if "lesson_is_required" in post_data:
                lesson_entry["is_required"] = post_data["lesson_is_required"]
            if "lesson_minimum_watch_percent" in post_data:
                lesson_entry["minimum_watch_percent"] = post_data["lesson_minimum_watch_percent"]
            if upload_key:
                lesson_entry["video_upload_key"] = upload_key
            lessons.append(lesson_entry)

        payload["modules"] = [
            {
                "id": post_data.get("module_id") or None,
                "title": post_data.get("module_title", ""),
                "description": post_data.get("module_description", ""),
                "position": 1,
                "lessons": lessons,
                "quiz": None,
            }
        ]

    # Optional non-JS final assessment fields
    final_keys = (
        "final_assessment_title",
        "final_pass_percentage",
        "final_max_attempts",
        "final_time_limit_minutes",
        "final_shuffle_questions",
        "final_shuffle_options",
    )
    if (
        version_payload.get("delivery_type") != TrainingVersion.DeliveryType.PHYSICAL
        and any(k in post_data for k in final_keys)
    ):
        final_data = {
            "title": parse_str_value(post_data.get("final_assessment_title", "Final Assessment"), strip=True),
            "is_required": True,
        }
        if "final_pass_percentage" in post_data:
            try:
                final_data["pass_percentage"] = str(
                    parse_decimal_value(
                        post_data["final_pass_percentage"],
                        allow_none=False,
                        min_value=0,
                        max_value=100,
                    )
                )
            except ValueError as exc:
                errors["final_assessment"]["pass_percentage"] = [str(exc)]
        else:
            final_data["pass_percentage"] = "100.00"

        if "final_max_attempts" in post_data:
            try:
                final_data["max_attempts"] = parse_int_value(
                    post_data["final_max_attempts"], allow_none=False, min_value=1,
                )
            except ValueError as exc:
                errors["final_assessment"]["max_attempts"] = [str(exc)]
        else:
            final_data["max_attempts"] = 3

        if "final_time_limit_minutes" in post_data:
            try:
                final_data["time_limit_minutes"] = parse_int_value(
                    post_data["final_time_limit_minutes"], allow_none=True, min_value=1,
                )
            except ValueError as exc:
                errors["final_assessment"]["time_limit_minutes"] = [str(exc)]

        if "final_shuffle_questions" in post_data:
            try:
                final_data["shuffle_questions"] = parse_bool_value(post_data["final_shuffle_questions"], default=False)
            except ValueError as exc:
                errors["final_assessment"]["shuffle_questions"] = [str(exc)]

        if "final_shuffle_options" in post_data:
            try:
                final_data["shuffle_options"] = parse_bool_value(post_data["final_shuffle_options"], default=False)
            except ValueError as exc:
                errors["final_assessment"]["shuffle_options"] = [str(exc)]

        if errors["final_assessment"]:
            raise BuilderValidationError(errors)
        payload["final_assessment"] = final_data

    return payload


def parse_builder_request(post_data, files_data=None) -> tuple[dict, dict]:
    """Parse structured JSON builder_payload or non-JS POST fields + uploaded files."""
    post_data = post_data if post_data is not None else {}
    uploaded_files = _extract_uploaded_files(files_data)

    raw_json = post_data.get("builder_payload") if hasattr(post_data, "get") else None
    if raw_json is not None and str(raw_json).strip() != "":
        if not isinstance(raw_json, str):
            raise BuilderValidationError({"non_field_errors": ["Builder payload must be valid JSON."]})
        try:
            decoded = json.loads(raw_json)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise BuilderValidationError({"non_field_errors": ["Builder payload must be valid JSON."]}) from exc
        if not isinstance(decoded, dict):
            raise BuilderValidationError({"non_field_errors": ["Builder payload must be a JSON object."]})

        if "version_lock_token" in post_data:
            form_token = post_data.get("version_lock_token")
            has_json_token = bool(decoded.get("version_lock_token")) or (
                isinstance(decoded.get("version"), dict) and bool(decoded["version"].get("version_lock_token"))
            )
            if form_token and not has_json_token:
                decoded["version_lock_token"] = str(form_token)

        normalized = normalize_builder_payload(decoded, require_dict=True)
        return normalized, uploaded_files

    fallback_payload = _parse_non_js_fallback(post_data, uploaded_files)
    normalized = normalize_builder_payload(fallback_payload, require_dict=True)
    return normalized, uploaded_files
