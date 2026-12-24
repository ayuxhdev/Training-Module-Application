"""Bounded metadata extraction and owned storage for administrator video uploads."""
import hashlib
import json
import logging
import shutil
import stat
import subprocess
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.db import connections, router, transaction
from django.utils.translation import gettext as _

MAX_VIDEO_BYTES = 2 * 1024 * 1024 * 1024
VIDEO_EXTENSIONS = ("mp4", "webm", "mov")

logger = logging.getLogger(__name__)


class VideoStorageUnavailable(Exception):
    pass


def _directory_identity(path):
    info = path.lstat()
    reparse_point = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    if (
        not stat.S_ISDIR(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & reparse_point
        or not info.st_ino
    ):
        raise VideoStorageUnavailable
    return info.st_dev, info.st_ino


class OwnedVideoUpload:
    """Own a new directory, including any partial storage writes.

    Use only private, application-controlled storage. Canonical paths and
    directory identities detect substitutions before storage or cleanup.
    """

    def __init__(self, instance, uploaded, *, mkdtemp=None):
        self.storage = instance.video_file.storage
        if not isinstance(self.storage, FileSystemStorage):
            raise VideoStorageUnavailable
        self.root = Path(self.storage.path(""))
        extension = uploaded.name.rsplit(".", 1)[-1].lower()
        if not extension or "/" in extension or "\\" in extension or ".." in extension:
            raise VideoStorageUnavailable
        field = instance._meta.get_field("video_file")
        generated = field.generate_filename(instance, "video." + extension).replace("\\", "/")
        self.parent = Path(self.storage.path(str(PurePosixPath(generated).parent)))
        if not self.parent.is_relative_to(self.root) or self.parent == self.root:
            raise VideoStorageUnavailable
        # Permit a missing media root, but check each existing component
        # before mkdir or resolve can follow a junction or other reparse point.
        for component in reversed((self.parent, *self.parent.parents)):
            try:
                _directory_identity(component)
            except FileNotFoundError:
                break
        if self.parent.resolve() != self.parent:
            raise VideoStorageUnavailable
        self.extension = extension
        self.directory = None
        self.prefix = None
        self._namespace_clear = False
        self._connection = None
        self._mkdtemp = tempfile.mkdtemp if mkdtemp is None else mkdtemp
        self.using = getattr(instance._state, "db", None) or router.db_for_write(type(instance), instance=instance)

    def _verify_reservation(self):
        if (
            _directory_identity(self.root) != self._root_id
            or _directory_identity(self.parent) != self._parent_id
            or _directory_identity(self.directory) != self._directory_id
            or self.directory.resolve(strict=True) != self.directory
        ):
            raise VideoStorageUnavailable

    def _log_retained(self, reason):
        logger.error(
            "Video upload cleanup requires investigation: operation %s (%s)",
            self.directory.name, reason,
        )

    def save(self, uploaded, max_length):
        Lesson = apps.get_model("training", "Lesson")
        self.parent.mkdir(parents=True, exist_ok=True)
        self._root_id = _directory_identity(self.root)
        self._parent_id = _directory_identity(self.parent)
        for _ in range(3):
            candidate = Path(self._mkdtemp(prefix="upload-", dir=self.parent))
            if candidate.parent != self.parent or not candidate.name.startswith("upload-"):
                raise VideoStorageUnavailable
            self._directory_id = _directory_identity(candidate)
            if candidate.resolve(strict=True) != candidate:
                raise VideoStorageUnavailable
            self.directory = candidate
            self.prefix = candidate.relative_to(self.root).as_posix() + "/"

            # Record the reservation before asking the database to verify its
            # key space. A failed lookup leaves it for inspection, unwritten.
            if not Lesson.objects.using(self.using).filter(video_file__startswith=self.prefix).exists():
                self._namespace_clear = True
                break
            self._verify_reservation()
            self.directory.rmdir()
            self.directory = self.prefix = None
        else:
            raise VideoStorageUnavailable

        self._verify_reservation()
        self._connection = connections[self.using].connection
        key = self.prefix + "video." + self.extension
        name = self.storage.save(key, uploaded, max_length=max_length)
        if not name.startswith(self.prefix):
            raise VideoStorageUnavailable
        return name

    def cleanup_if_unreferenced(self, *, commit_started=False):
        if self.directory is None:
            return
        if commit_started or not self._namespace_clear:
            reason = "commit outcome unknown" if commit_started else "namespace unverified"
            self._log_retained(reason)
            return
        try:
            # Keep the write session as the rollback witness. If Django
            # discarded it, a new session cannot establish the same outcome.
            connection = connections[self.using]
            if (
                self._connection is None
                or connection.connection is not self._connection
                or connection.closed_in_transaction
                or connection.needs_rollback
                or (connection.health_check_enabled and not connection.health_check_done)
            ):
                raise VideoStorageUnavailable
            Lesson = apps.get_model("training", "Lesson")
            with transaction.atomic(using=self.using):
                if Lesson.objects.using(self.using).select_for_update().filter(
                    video_file__startswith=self.prefix
                ).exists():
                    return
                self._verify_reservation()
                if Lesson.objects.using(self.using).filter(
                    video_file__startswith=self.prefix
                ).exists():
                    return
                if connection.connection is not self._connection:
                    raise VideoStorageUnavailable
                self._verify_reservation()
                shutil.rmtree(self.directory)
        except Exception:
            self._log_retained("rollback or directory ownership could not be verified")


def has_video_signature(header):
    return header.startswith(b"\x1a\x45\xdf\xa3") or (
        len(header) >= 8 and header[4:8] in (b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide")
    )


def _probe_video_duration(path):
    command = [settings.VIDEO_FFPROBE_PATH, "-v", "error", "-max_alloc", "67108864",
        "-protocol_whitelist", "file", "-format_whitelist", "mov,matroska,webm",
        "-probesize", "5000000", "-analyzeduration", "5000000", "-select_streams", "v:0",
        "-show_entries", "format=duration:stream=codec_type", "-of", "json"]
    if path.suffix.lower() in (".mp4", ".mov"):
        command.extend(["-enable_drefs", "0", "-use_absolute_path", "0"])
    command.extend(["-i", str(path)])
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, check=True, timeout=15, shell=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:
        raise ValidationError(_("Automatic video processing is unavailable. Contact your administrator and try again.")) from None
    except subprocess.TimeoutExpired:
        raise ValidationError(_("Video inspection took too long. Try a different video export or contact your administrator.")) from None
    except subprocess.CalledProcessError:
        raise ValidationError(_("This video could not be read. Export a new MP4, WebM or MOV file and try again.")) from None
    try:
        metadata = json.loads(result.stdout)
        if not isinstance(metadata, dict):
            raise ValueError
        streams = metadata.get("streams", [])
        if not streams or not isinstance(streams[0], dict) or streams[0].get("codec_type") != "video":
            raise ValueError
        duration = Decimal(str(metadata["format"]["duration"]))
        if not duration.is_finite() or not Decimal("0.001") <= duration <= 4294967295:
            raise ValueError
        return duration
    except (KeyError, TypeError, ValueError, InvalidOperation):
        raise ValidationError(_("We could not determine this video's length. Export a new MP4, WebM or MOV file and try again.")) from None


def video_upload_metadata(uploaded):
    """Hash and stage bytes in one pass; never close the request-owned stream."""
    extension = uploaded.name.rsplit(".", 1)[-1].lower()
    if extension not in VIDEO_EXTENSIONS:
        raise ValidationError(_("Choose an MP4, WebM or MOV video file."))
    try:
        size = uploaded.size
        if size is None:
            raise ValidationError(_("The upload size could not be read. Choose the file again."))
        if size <= 0:
            raise ValidationError(_("The selected file is empty. Choose a video file."))
        if size > MAX_VIDEO_BYTES:
            raise ValidationError(_("Choose a video no larger than 2 GB."))
        with tempfile.TemporaryDirectory(prefix="training-video-") as directory:
            path = Path(directory) / ("video." + extension)
            position = uploaded.tell()
            try:
                uploaded.seek(0)
                header = uploaded.read(12)
                if not has_video_signature(header):
                    raise ValidationError(_("The file does not contain a supported video. Choose an MP4, WebM or MOV video."))
                digest = hashlib.sha256()
                total = 0
                with path.open("xb") as staged:
                    chunk = header
                    while chunk:
                        total += len(chunk)
                        if total > MAX_VIDEO_BYTES:
                            raise ValidationError(_("Choose a video no larger than 2 GB."))
                        digest.update(chunk)
                        staged.write(chunk)
                        chunk = uploaded.read(64 * 1024)
                if total != size:
                    raise ValidationError(_("The upload could not be read completely. Choose the file again."))
            finally:
                uploaded.seek(position)
            duration = _probe_video_duration(path)
            return digest.hexdigest(), duration
    except (OSError, ValueError, AttributeError, TypeError):
        raise ValidationError(_("The upload could not be read or processed. Choose the file again or contact your administrator.")) from None


def save_video_duration(checksum, duration, *, using):
    """Keep one immutable millisecond timeline per verified asset."""
    duration_ms = int(duration * 1000)
    model = apps.get_model("training", "VideoAssetDuration")
    asset, created = model.objects.using(using).get_or_create(
        checksum=checksum, defaults={"duration_ms": duration_ms},
    )
    if asset.duration_ms != duration_ms:
        raise ValidationError(_("We could not determine this video's length. Export a new MP4, WebM or MOV file and try again."))
    return created
