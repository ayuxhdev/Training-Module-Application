"""Build and approve Hindi projections without cloning any learning entity."""

from dataclasses import dataclass
import hashlib
import json

from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext as _

from accounts.lifecycle_authorization import require_lifecycle_permission
from accounts.website_access import website_account_is_eligible
from audit.services import record_event

from .models import TrainingVersion


AUTHOR_TRANSLATION = "training.change_training_translation"
APPROVE_TRANSLATION = "training.approve_training_translation"
ENGLISH_EXAM_INSTRUCTIONS = "Review the questions before submitting your answers."
MAX_TRANSLATION_LENGTH = 30_000


@dataclass(frozen=True)
class TranslationRow:
    key: str
    label: str
    source: str
    maximum_length: int


def translation_source(version):
    rows = {}
    metadata = {"delivery": version.delivery_type, "video": {}, "assessment": {}, "item": {}, "option": {}}

    def add(key, label, source, *, limit=MAX_TRANSLATION_LENGTH):
        rows[key] = TranslationRow(key, label, source, limit)

    add("version.title", _("Training title"), version.title, limit=200)
    add("version.description", _("Training description"), version.description)
    add("version.learning_objectives", _("Learning objectives"), version.learning_objectives)
    if version.uses_physical_delivery:
        add("version.physical_delivery_notes", _("Physical training instructions"), version.physical_delivery_notes)
        add("version.practical_evaluation_criteria", _("Practical evaluation criteria"), version.practical_evaluation_criteria)

    for module in version.modules.prefetch_related("lessons"):
        add(f"module.{module.pk}.title", _("Module title"), module.title, limit=200)
        add(f"module.{module.pk}.description", _("Module description"), module.description)
        for lesson in module.lessons.all():
            add(f"lesson.{lesson.pk}.title", _("Lesson title"), lesson.title, limit=200)
            if lesson.content_type == "TEXT":
                add(f"lesson.{lesson.pk}.body", _("Written lesson"), lesson.body)
            else:
                metadata["video"][lesson.pk] = lesson.video_checksum

    for assessment in version.assessments.prefetch_related("questions__question_revision__options"):
        add(f"assessment.{assessment.pk}.title", _("Assessment title"), assessment.title, limit=200)
        add(f"assessment.{assessment.pk}.instructions", _("Assessment instructions"), ENGLISH_EXAM_INSTRUCTIONS)
        metadata["assessment"][assessment.pk] = [assessment.kind, assessment.time_limit_minutes, assessment.max_attempts]
        for question in assessment.questions.all():
            revision = question.question_revision
            add(f"question.{question.pk}.prompt", _("Question text"), revision.prompt)
            if revision.question_type == "DESCRIPTIVE":
                add(f"question.{question.pk}.evaluation_criteria", _("Descriptive evaluation criteria"), question.evaluation_criteria)
            metadata["item"][question.pk] = [
                revision.pk, revision.question_type, str(question.points), str(question.minimum_passing_points),
            ]
            for option in revision.options.all():
                add(f"option.{option.pk}.text", _("Answer option"), option.text)
                metadata["option"][option.pk] = option.is_correct

    serialized = json.dumps(
        {"text": {key: row.source for key, row in rows.items()}, "metadata": metadata},
        ensure_ascii=False, separators=(",", ":"), sort_keys=True,
    )
    return tuple(rows.values()), hashlib.sha256(serialized.encode()).hexdigest()


def validate_content(content, rows, *, complete=False):
    fields = {row.key: row for row in rows}
    if not isinstance(content, dict) or set(content) - fields.keys():
        raise ValidationError(_("A translation contains fields outside the selected training version."))
    for key, text in content.items():
        if not isinstance(text, str) or len(text) > fields[key].maximum_length or "\0" in text:
            raise ValidationError(_("A Hindi translation field is invalid or too long."))
    if not complete:
        return
    missing = [row for row in rows if row.source.strip() and not content.get(row.key, "").strip()]
    if missing:
        raise ValidationError(_("Translate every field that contains English source text before approval."))


def _remap_cloned_content(content, source_rows, draft_rows, cloned_ids):
    validate_content(content, source_rows)
    source_text = {row.key: row.source for row in source_rows}
    draft_text = {row.key: row.source for row in draft_rows}
    remapped = {}
    for key, text in content.items():
        parts = key.split(".")
        ids = cloned_ids.get(parts[0])
        if ids is not None:
            target_id = ids.get(int(parts[1]))
            if target_id is None:
                raise ValidationError(_("A translation contains fields outside the selected training version."))
            parts[1] = str(target_id)
        # Option IDs stay pinned to the same frozen question revision.
        draft_key = ".".join(parts)
        if draft_key in remapped or draft_text.get(draft_key) != source_text[key]:
            raise ValidationError(_("A translation contains fields outside the selected training version."))
        remapped[draft_key] = text
    return remapped


def copy_draft_translation(actor, source, draft, cloned_ids, *, using):
    """Carry current text into an authorized version clone without carrying approval."""
    from .localization_models import TrainingVersionTranslation

    translation = TrainingVersionTranslation.objects.using(using).filter(training_version=source).first()
    if translation is None or not translation.content:
        return
    source_rows, source_digest = translation_source(source)
    if source_digest != translation.source_digest:
        # An older digest cannot identify which fields still match the source.
        return
    draft_rows, draft_digest = translation_source(draft)
    content = _remap_cloned_content(translation.content, source_rows, draft_rows, cloned_ids)
    copied = TrainingVersionTranslation.objects.using(using).create(
        training_version=draft, content=content, source_digest=draft_digest,
    )
    record_event(actor, "training.hindi_translation.copied", copied, after={
        "revision": copied.revision, "cloned_from_version_id": source.pk,
    })


def approved_hindi_content(version):
    if version.status not in (TrainingVersion.Status.PUBLISHED, TrainingVersion.Status.RETIRED):
        return None
    try:
        translation = version.hindi_translation
    except ObjectDoesNotExist:
        return None
    return translation.content if translation.approved_at is not None else None


def validate_hindi_publication(version):
    """Under the TrainingVersion lock, verify any claimed approval before publishing."""
    from .localization_models import TrainingVersionTranslation

    translation = TrainingVersionTranslation.objects.filter(
        training_version=version, approved_at__isnull=False,
    ).first()
    if translation is None:
        return
    rows, digest = translation_source(version)
    if translation.source_digest != digest:
        raise ValidationError(_("The Hindi approval is stale. Save and review the translation before publishing."))
    validate_content(translation.content, rows, complete=True)


class TranslationConflict(ValidationError):
    """The source, revision, or lifecycle changed before a translation write."""


def _checked_draft(actor, version_pk, permission):
    if not website_account_is_eligible(actor) or not actor.has_perm(permission):
        raise PermissionDenied
    version = get_object_or_404(TrainingVersion.objects.select_for_update(), pk=version_pk)
    current = require_lifecycle_permission(actor, permission, using=version._state.db)
    if not website_account_is_eligible(current):
        raise PermissionDenied
    if version.status != TrainingVersion.Status.DRAFT:
        raise TranslationConflict(_("Published translations are locked. Work from a new draft."))
    return version, current


@transaction.atomic
def save_translation(actor, version_pk, *, content, expected_revision, expected_source_digest):
    from .localization_models import TrainingVersionTranslation

    version, current = _checked_draft(actor, version_pk, AUTHOR_TRANSLATION)
    rows, digest = translation_source(version)
    translation = TrainingVersionTranslation.objects.filter(training_version=version).first()
    if digest != expected_source_digest or (translation.revision if translation else 0) != expected_revision:
        raise TranslationConflict(_("The draft changed. Reload before saving your translation."))
    validate_content(content, rows)
    if translation is None:
        translation = TrainingVersionTranslation(training_version=version, source_digest=digest, content=content)
    else:
        if translation.content == content and translation.source_digest == digest:
            return translation
        translation.revision += 1
        translation.approved_at = None
        translation.approved_by = None
        translation.content = content
        translation.source_digest = digest
    translation.save()
    record_event(current, "training.hindi_translation.saved", translation, after={"revision": translation.revision})
    return translation


@transaction.atomic
def review_translation(actor, version_pk, *, expected_revision):
    from .localization_models import TrainingVersionTranslation

    version, current = _checked_draft(actor, version_pk, APPROVE_TRANSLATION)
    translation = get_object_or_404(TrainingVersionTranslation, training_version=version)
    rows, digest = translation_source(version)
    if expected_revision != translation.revision or translation.source_digest != digest:
        raise TranslationConflict(_("The translation or source curriculum changed. Save and review the current draft."))
    validate_content(translation.content, rows, complete=True)
    if translation.approved_at is not None:
        return translation
    translation.approved_at = timezone.now()
    translation.approved_by = current
    translation.save()
    record_event(current, "training.hindi_translation.approved", translation, after={"revision": translation.revision})
    return translation
