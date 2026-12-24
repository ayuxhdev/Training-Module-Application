"""Measure existing immutable assets without writing curriculum or learner history."""
import re
import stat
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.core.management.base import BaseCommand, CommandError
from django.db import DEFAULT_DB_ALIAS, connections, transaction

from training.models import Lesson, VideoAssetDuration
from training.video_uploads import save_video_duration, video_upload_metadata


def verify_asset(lesson):
    field = lesson.video_file
    if not re.fullmatch(r"[0-9a-f]{64}", lesson.video_checksum):
        raise ValidationError("Missing or invalid stored checksum.")
    if not isinstance(field.storage, FileSystemStorage):
        raise ValidationError("Backfill requires private filesystem storage.")
    root = Path(field.storage.location).absolute()
    path = Path(field.path).absolute()
    if not path.is_relative_to(root) or path.resolve(strict=True) != path:
        raise ValidationError("Invalid private media location.")
    for component in (path, *path.parents):
        attributes = getattr(component.lstat(), "st_file_attributes", 0)
        if component.is_symlink() or attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
            raise ValidationError("Video or parent is a filesystem link.")
    if not path.is_file():
        raise ValidationError("Video file is missing.")
    with field.open("rb") as uploaded:
        checksum, duration = video_upload_metadata(uploaded)
    if checksum != lesson.video_checksum:
        raise ValidationError("Media bytes do not match the stored checksum.")
    return duration


class Command(BaseCommand):
    help = "Verify precise durations for existing video assets. Preview by default."

    def add_arguments(self, parser):
        parser.add_argument("--database", choices=tuple(connections), default=DEFAULT_DB_ALIAS)
        parser.add_argument("--version-id", type=int, help="Limit verification to one training version.")
        parser.add_argument("--apply", action="store_true", help="Insert verified metadata.")
        parser.add_argument("--expect-database", help="Exact configured schema name required for --apply.")

    def handle(self, *, database, version_id, apply, expect_database, **options):
        if apply and (not expect_database or expect_database != connections[database].settings_dict["NAME"]):
            raise CommandError("--apply requires --expect-database to match the selected database.")
        lessons = Lesson.objects.using(database).filter(content_type=Lesson.ContentType.VIDEO)
        if version_id is not None:
            lessons = lessons.filter(module__training_version_id=version_id)
        existing = VideoAssetDuration.objects.using(database).values_list("checksum", flat=True)
        lessons = lessons.exclude(video_checksum__in=existing).only("video_checksum", "video_file").order_by("pk")
        verified = {}
        seen = set()
        for lesson in lessons.iterator(chunk_size=200):
            checksum = lesson.video_checksum
            key = (checksum, lesson.video_file.name)
            if key in seen:
                continue
            try:
                duration = verify_asset(lesson)
            except (OSError, ValueError, ValidationError):
                raise CommandError(f"Could not verify video for lesson {lesson.pk}. No durations inserted.") from None
            if checksum in verified and int(verified[checksum] * 1000) != int(duration * 1000):
                raise CommandError("Probes for the same checksum disagreed. No durations inserted.")
            verified[checksum] = duration
            seen.add(key)

        if not apply:
            self.stdout.write(f"Preview: {len(verified)} verified asset(s) would be inserted.")
            return
        with transaction.atomic(using=database):
            try:
                inserted = sum(
                    save_video_duration(checksum, verified[checksum], using=database)
                    for checksum in sorted(verified)
                )
            except ValidationError as exc:
                raise CommandError("Conflicting asset metadata. No durations inserted.") from exc
        self.stdout.write(f"Inserted {inserted} verified asset duration(s).")
