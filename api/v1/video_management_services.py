"""Private local uploads with an owned cleanup boundary around the DB commit."""

import tempfile

from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404

from audit.services import audit_snapshot, record_event
from training.forms import LessonForm
from training.models import Lesson, Module
from training.video_uploads import OwnedVideoUpload, VideoStorageUnavailable

from .training_management_services import _locked_draft


class _OwnedUpload(OwnedVideoUpload):
    """Preserve this module's tempfile patch target for API upload directory reservation."""

    def __init__(self, instance, uploaded):
        super().__init__(
            instance,
            uploaded,
            mkdtemp=lambda *args, **kwargs: tempfile.mkdtemp(*args, **kwargs),
        )


def _save_video(actor, version_id, module_id, values, lesson_id=None):
    owned = None
    commit_started = False
    try:
        # Finish the actual DB commit before reporting upload success. Reject
        # enclosing application transactions before any file can be created.
        with transaction.atomic(durable=True):
            _locked_draft(version_id)
            module = get_object_or_404(
                Module.objects.select_for_update(), pk=module_id, training_version_id=version_id,
            )
            creating = lesson_id is None
            if creating:
                instance = Lesson(module=module, content_type=Lesson.ContentType.VIDEO)
            else:
                instance = get_object_or_404(
                    Lesson.objects.select_for_update(), pk=lesson_id, module=module,
                    content_type=Lesson.ContentType.VIDEO,
                )
            before = {} if creating else audit_snapshot(instance)
            data = {field: getattr(instance, field) for field in LessonForm.Meta.fields}
            data.update({key: value for key, value in values.items() if key != "video_file"})
            data["content_type"] = Lesson.ContentType.VIDEO
            files = {"video_file": values["video_file"]} if "video_file" in values else None
            form = LessonForm(data=data, files=files, instance=instance)
            # Reuse the website's checksum, size/header and bounded ffprobe
            # inspection. It owns stream restoration and metadata validation.
            if not form.is_valid():
                raise ValidationError(dict(form.errors))
            changed = list(form.changed_data)
            if not creating and not changed:
                return instance
            instance = form.save(commit=False)
            if files:
                uploaded = form.cleaned_data["video_file"]
                try:
                    owned = _OwnedUpload(instance, uploaded)
                    name = owned.save(uploaded, instance._meta.get_field("video_file").max_length)
                    # Already stored through the configured storage abstraction;
                    # prevent FileField.pre_save() from writing a second copy.
                    instance.video_file = name
                except OSError as exc:
                    raise VideoStorageUnavailable from exc
            instance.save()
            form.save_playback_duration()
            record_event(
                actor, "training.lesson.created" if creating else "training.lesson.updated", instance,
                before=before, after={**audit_snapshot(instance), "changed_fields": changed},
            )
            commit_started = True
        return instance
    except BaseException:
        if owned is not None:
            owned.cleanup_if_unreferenced(commit_started=commit_started)
        raise


def create_video_lesson(actor, version_id, module_id, values):
    return _save_video(actor, version_id, module_id, values)


def update_video_lesson(actor, version_id, module_id, lesson_id, values):
    return _save_video(actor, version_id, module_id, values, lesson_id=lesson_id)
