"""D04 upload lifecycle regressions.

Run the database-free class with its isolated entry point:
    python -B -m training.test_website_video_upload_lifecycle
Select the database classes explicitly with the guarded integration runner.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, nullcontext
import copy
import hashlib
import os
from pathlib import Path, PurePosixPath
import shutil
import socket
import stat
import sys
import tempfile
from threading import Event, local
from types import SimpleNamespace
import unittest
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4


def _block_external_io(*args, **kwargs):
    raise AssertionError("External I/O is forbidden in database-free video upload tests.")


def _audit_external_io(event, args):
    if event.startswith(("socket.", "sqlite3.connect", "subprocess.")):
        _block_external_io()


def _configure_offline_django(stack):
    from django.apps import apps
    from django.conf import settings

    if "DJANGO_SETTINGS_MODULE" in os.environ or settings.configured or apps.ready:
        raise RuntimeError("Run offline video upload tests in a fresh process without inherited Django settings.")

    # The audit hook lasts for this dedicated process.
    sys.addaudithook(_audit_external_io)
    for name in ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex",
                 "gethostbyaddr", "getnameinfo", "getfqdn"):
        stack.enter_context(patch.object(socket, name, _block_external_io))

    import MySQLdb
    from MySQLdb import _mysql, connections as mysql_connections
    from django.db.backends.base.base import BaseDatabaseWrapper

    for module, names in (
        (MySQLdb, ("connect", "Connect", "Connection")),
        (_mysql, ("connect", "connection")),
        (mysql_connections, ("Connection",)),
        (BaseDatabaseWrapper, ("connect",)),
    ):
        for name in names:
            stack.enter_context(patch.object(module, name, _block_external_io))

    import django
    from config import isolated_test_defaults as defaults

    secret = "database-free-test-only-" + "x" * 50
    media = stack.enter_context(tempfile.TemporaryDirectory(prefix="web-video-bootstrap-"))
    settings.configure(
        BASE_DIR=defaults.BASE_DIR,
        DEBUG=False,
        SECRET_KEY=secret,
        ALLOWED_HOSTS=defaults.ALLOWED_HOSTS,
        INSTALLED_APPS=defaults.INSTALLED_APPS,
        MIDDLEWARE=defaults.MIDDLEWARE,
        TEMPLATES=defaults.TEMPLATES,
        ROOT_URLCONF=defaults.ROOT_URLCONF,
        STORAGES=defaults.STORAGES,
        MEDIA_URL=defaults.MEDIA_URL,
        STATIC_URL=defaults.STATIC_URL,
        DEFAULT_AUTO_FIELD=defaults.DEFAULT_AUTO_FIELD,
        USE_TZ=defaults.USE_TZ,
        TIME_ZONE=defaults.TIME_ZONE,
        REST_FRAMEWORK=defaults.REST_FRAMEWORK,
        SIMPLE_JWT=defaults.jwt_settings(secret),
        EMAIL_BACKEND=defaults.EMAIL_BACKEND,
        VIDEO_FFPROBE_PATH="ffprobe",
        MEDIA_ROOT=media,
        DATABASES={"default": {"ENGINE": "django.db.backends.dummy"}},
    )
    django.setup()


OFFLINE_ONLY = __name__ == "__main__"
if OFFLINE_ONLY:
    _offline_stack = ExitStack()
    try:
        _configure_offline_django(_offline_stack)
    except BaseException:
        _offline_stack.close()
        raise

from django.apps import apps
from django.conf import settings

if not apps.ready:
    raise RuntimeError("Use the isolated module entry point or the guarded Django integration runner.")

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage, Storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import (
    DatabaseError,
    IntegrityError,
    OperationalError,
    close_old_connections,
    connection,
    connections,
    models,
    transaction,
)
from django.db.backends.base.base import BaseDatabaseWrapper
from django.db.backends.mysql.features import DatabaseFeatures as MySQLFeatures
from django.db.backends.mysql.operations import DatabaseOperations as MySQLOperations
from django.db.models.fields.files import FieldFile
from django.db.transaction import TransactionManagementError
from django.db.utils import ConnectionHandler
from django.http import Http404
from django.test import Client, RequestFactory, SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from rest_framework.test import APIRequestFactory, force_authenticate

from api.v1 import video_management_services as api_services
from api.v1.video_management_views import VideoLessonCreateView, VideoLessonDetailView
from assessments.models import (
    Assessment,
    AssessmentQuestion,
    Question,
    QuestionOption,
    QuestionRevision,
)
from audit.models import AuditLog
from audit.services import AuditWriteError
from config.model_test_utils import CurriculumTestCase, load_pre_premium_certificate_fixture
from config.role_requirement_test_config import (
    ENGINE, INTEGRATION_PROFILE, INTEGRATION_RUNNER, IntegrationConfig, UnsafeTestTarget,
    require_verified_database, validate_settings,
)
from config.role_requirement_test_runner import require_authorized_connection
from notifications.models import Notification
from organization.models import Employee
from training.models import (
    Lesson,
    LessonProgress,
    Module,
    Training,
    TrainingAssignment,
    TrainingVersion,
    VideoWatchSession,
)
from training.video_uploads import OwnedVideoUpload, VideoStorageUnavailable
from training.builder_services import builder_publication_revision
from training.views import LessonCreateView, LessonUpdateView, publish_version


SYNTHETIC_MP4_HEADER = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 16


def _has_guarded_integration_profile():
    return (
        getattr(settings, "SETTINGS_MODULE", None) == INTEGRATION_PROFILE
        and settings.TEST_RUNNER == INTEGRATION_RUNNER
        and type(getattr(settings, "INTEGRATION_TEST_CONFIG", None)) is IntegrationConfig
        and settings.DATABASES.get("default", {}).get("ENGINE") == ENGINE
    )


def _require_guarded_database():
    if type(validate_settings(settings)) is not IntegrationConfig:
        raise UnsafeTestTarget("Video upload fixtures require the guarded integration profile.")
    require_authorized_connection(connection)
    require_verified_database(connection, settings)


_GUARDED_PROFILE = _has_guarded_integration_profile()
# Django gathers aliases even for skipped classes.
_GUARDED_DATABASES = {"default"} if _GUARDED_PROFILE else set()


# ---------------------------------------------------------------------------
# Database-free fakes for GROUP A
# ---------------------------------------------------------------------------

class _FakeTransactionConnection:
    """In-memory connection state supporting real django.db.transaction.atomic."""

    alias = "default"
    vendor = "mysql"

    def __init__(self, db_store):
        self.db_store = db_store
        self.connection = object()
        self.health_check_enabled = False
        self.health_check_done = True
        self.atomic_blocks = []
        self.in_atomic_block = False
        self.needs_rollback = False
        self.commit_on_exit = True
        self.closed_in_transaction = False
        self.savepoint_ids = []
        self.autocommit = True
        self.features = MySQLFeatures(self)
        self.ops = MySQLOperations(self)
        self._snapshots = []
        self.commit_count = 0
        self.rollback_count = 0
        self.commit_hook = None
        self.closed = False

    def get_autocommit(self):
        return self.autocommit

    def set_autocommit(self, autocommit, force_begin_transaction_with_broken_autocommit=False):
        was_autocommit = self.autocommit
        self.autocommit = autocommit
        if was_autocommit and not autocommit:
            self._snapshots.append(self.db_store.take_snapshot())

    def savepoint(self):
        sid = f"sp_{len(self.savepoint_ids) + 1}"
        self._snapshots.append(self.db_store.take_snapshot())
        return sid

    def savepoint_commit(self, sid):
        if self._snapshots:
            self._snapshots.pop()

    def savepoint_rollback(self, sid):
        self.rollback_count += 1
        if self._snapshots:
            self.db_store.restore_snapshot(self._snapshots.pop())

    def commit(self):
        self.commit_count += 1
        if self.commit_hook is not None:
            self.commit_hook()
        self._snapshots.clear()

    def rollback(self):
        self.rollback_count += 1
        if self._snapshots:
            self.db_store.restore_snapshot(self._snapshots.pop(0))
        self._snapshots.clear()

    def set_rollback(self, rollback):
        self.needs_rollback = rollback

    def validate_no_broken_transaction(self):
        if self.needs_rollback:
            raise TransactionManagementError(
                "An error occurred in the current transaction. You can't execute queries until the end of the 'atomic' block."
            )

    def close(self):
        self.closed = True


def _field_file_value(value):
    if hasattr(value, "name") and hasattr(value, "storage"):
        return value.name or ""
    return value or ""


def _resolve_lookup(obj, key):
    if "__" in key:
        parts = key.split("__")
        if parts[-1] == "startswith":
            attr_path, lookup = parts[:-1], "startswith"
        else:
            attr_path, lookup = parts, "exact"
    else:
        attr_path, lookup = [key], "exact"
    current = obj
    for part in attr_path:
        if current is None:
            return None, lookup
        if part == "pk":
            part = "id"
        current = getattr(current, part)
    if hasattr(current, "name") and hasattr(current, "storage"):
        current = current.name or ""
    return current, lookup


def _matches_filters(obj, filters):
    for key, expected in filters.items():
        actual, lookup = _resolve_lookup(obj, key)
        if lookup == "startswith":
            if not str(actual or "").startswith(str(expected)):
                return False
            continue
        if isinstance(expected, models.Model) and isinstance(actual, models.Model):
            if actual.pk != expected.pk:
                return False
        elif isinstance(expected, models.Model):
            if actual != expected.pk:
                return False
        elif isinstance(actual, models.Model):
            if actual.pk != expected:
                return False
        elif actual != expected:
            return False
    return True


class _FakeQuerySet:
    """Minimal QuerySet double preserving filter/lock/values_list semantics without SQL."""

    def __init__(self, manager, *, filters=None, excludes=None, locked=False, values_field=None, flat=False, empty=False):
        self.manager = manager
        self.model = manager.model
        self.filters = list(filters or [])
        self.excludes = list(excludes or [])
        self.locked = locked
        self.values_field = values_field
        self.flat = flat
        self.empty = empty

    def _clone(self, **updates):
        return _FakeQuerySet(
            self.manager,
            filters=updates.get("filters", self.filters),
            excludes=updates.get("excludes", self.excludes),
            locked=updates.get("locked", self.locked),
            values_field=updates.get("values_field", self.values_field),
            flat=updates.get("flat", self.flat),
            empty=updates.get("empty", self.empty),
        )

    def none(self):
        return self._clone(empty=True)

    def complex_filter(self, filter_obj):
        if not filter_obj:
            return self._clone()
        if isinstance(filter_obj, dict):
            return self.filter(**filter_obj)
        return self._clone()

    def using(self, alias):
        return self._clone()

    def select_related(self, *fields):
        return self._clone()

    def prefetch_related(self, *fields):
        return self._clone()

    def order_by(self, *fields):
        return self._clone()

    def only(self, *fields):
        return self._clone()

    def defer(self, *fields):
        return self._clone()

    def all(self):
        return self._clone()

    def filter(self, *args, **kwargs):
        return self._clone(filters=[*self.filters, kwargs])

    def exclude(self, *args, **kwargs):
        return self._clone(excludes=[*self.excludes, kwargs])

    def select_for_update(self, *args, **kwargs):
        self.manager.select_for_update_called = True
        return self._clone(locked=True)

    def values_list(self, *fields, flat=False):
        if len(fields) != 1 or not flat:
            raise NotImplementedError("Only single-field flat values_list is supported in unit fake.")
        return self._clone(values_field=fields[0], flat=True)

    def _evaluate_items(self):
        self.manager.db.connection.validate_no_broken_transaction()
        if self.empty:
            return []
        if self.locked:
            self.manager.db.lock_order.append(self.model.__name__)
        items = []
        for obj in self.manager.records_fn():
            if all(_matches_filters(obj, f) for f in self.filters) and not any(
                _matches_filters(obj, e) for e in self.excludes
            ):
                items.append(self.manager.clone_fn(obj))
        return items

    def get(self, *args, **kwargs):
        qs = self.filter(**kwargs) if kwargs else self
        items = qs._evaluate_items()
        if not items:
            raise self.model.DoesNotExist(f"{self.model.__name__} matching query does not exist.")
        if len(items) > 1:
            raise self.model.MultipleObjectsReturned(f"Multiple {self.model.__name__} objects returned.")
        obj = items[0]
        if self.values_field is not None:
            return getattr(obj, self.values_field)
        return obj

    def first(self):
        items = self._evaluate_items()
        return items[0] if items else None

    def exists(self):
        if self.manager.exists_hook is not None:
            return self.manager.exists_hook(self)
        return bool(self._evaluate_items())

    def count(self):
        return len(self._evaluate_items())

    def aggregate(self, **kwargs):
        items = self._evaluate_items()
        result = {}
        for key, expr in kwargs.items():
            field_name = getattr(getattr(expr, "source_expressions", [None])[0], "name", "position")
            vals = [getattr(item, field_name) for item in items if getattr(item, field_name, None) is not None]
            result[key] = max(vals) if vals else None
        return result

    def __iter__(self):
        return iter(self._evaluate_items())


class _FakeManager:
    def __init__(self, db, model, records_fn, clone_fn=None):
        self.db = db
        self.model = model
        self.records_fn = records_fn
        self.clone_fn = clone_fn or (lambda obj: obj)
        self.select_for_update_called = False
        self.exists_hook = None
        self.create_hook = None

    def get_queryset(self):
        return _FakeQuerySet(self)

    def none(self):
        return self.get_queryset().none()

    def db_manager(self, using):
        return self

    def using(self, alias):
        return self.get_queryset().using(alias)

    def select_related(self, *fields):
        return self.get_queryset().select_related(*fields)

    def select_for_update(self, *args, **kwargs):
        return self.get_queryset().select_for_update(*args, **kwargs)

    def filter(self, *args, **kwargs):
        return self.get_queryset().filter(*args, **kwargs)

    def exclude(self, *args, **kwargs):
        return self.get_queryset().exclude(*args, **kwargs)

    def values_list(self, *fields, flat=False):
        return self.get_queryset().values_list(*fields, flat=flat)

    def get(self, *args, **kwargs):
        return self.get_queryset().get(*args, **kwargs)

    def exists(self):
        return self.get_queryset().exists()

    def count(self):
        return self.get_queryset().count()

    def aggregate(self, **kwargs):
        return self.get_queryset().aggregate(**kwargs)

    def create(self, **values):
        self.db.connection.validate_no_broken_transaction()
        if self.create_hook is not None:
            return self.create_hook(**values)
        self.db.audits.append(values)
        return SimpleNamespace(pk=len(self.db.audits), **values)


class _FakeCurriculumDB:
    """Isolated in-memory curriculum + transaction/lock state for Group A view & service tests."""

    def __init__(self):
        self.connection = _FakeTransactionConnection(self)
        self.training = Training(id=1, code="SAFETY", catalog_title="Safety")
        self.training._state.adding = False
        self.training._state.db = "default"
        self.version = TrainingVersion(
            id=10,
            training=self.training,
            version_number=1,
            title="Draft v1",
            status=TrainingVersion.Status.DRAFT,
        )
        self.version._state.adding = False
        self.version._state.db = "default"
        self.module = Module(
            id=20,
            training_version=self.version,
            title="Module 1",
            position=1,
        )
        self.module._state.adding = False
        self.module._state.db = "default"
        self.lessons = {}
        self.audits = []
        self.lock_order = []
        self._next_lesson_id = 100
        self.lesson_save_hook = None

        self.version_manager = _FakeManager(self, TrainingVersion, lambda: [self.version])
        self.module_manager = _FakeManager(self, Module, lambda: [self.module])
        self.lesson_manager = _FakeManager(
            self,
            Lesson,
            lambda: list(self.lessons.values()),
            clone_fn=self._clone_lesson,
        )
        self.audit_manager = _FakeManager(self, AuditLog, lambda: list(self.audits))
        self.employee_manager = _FakeManager(self, Employee, lambda: [])
        self.notification_manager = _FakeManager(self, Notification, lambda: [])

    @staticmethod
    def _clone_lesson(lesson):
        cloned = copy.copy(lesson)
        cloned._state = copy.copy(lesson._state)
        field = Lesson._meta.get_field("video_file")
        cloned.__dict__["video_file"] = FieldFile(cloned, field, _field_file_value(lesson.video_file))
        return cloned

    def take_snapshot(self):
        return (
            {pk: self._clone_lesson(lesson) for pk, lesson in self.lessons.items()},
            list(self.audits),
        )

    def restore_snapshot(self, snapshot):
        lessons_snap, audits_snap = snapshot
        self.lessons = {pk: self._clone_lesson(lesson) for pk, lesson in lessons_snap.items()}
        self.audits = list(audits_snap)

    def add_lesson(self, **kwargs):
        self._next_lesson_id += 1
        lesson = Lesson(id=self._next_lesson_id, module=self.module, **kwargs)
        lesson._state.adding = False
        lesson._state.db = "default"
        self.lessons[lesson.pk] = self._clone_lesson(lesson)
        return self._clone_lesson(lesson)

    def fake_lesson_save(self, instance, *args, **kwargs):
        using = kwargs.get("using") or "default"
        with transaction.atomic(using=using):
            instance.lock_parents(using)
            if not instance._state.adding:
                Lesson.objects.using(using).select_for_update().get(pk=instance.pk)
            instance.full_clean()
            if self.lesson_save_hook is not None:
                self.lesson_save_hook(instance)
            if instance._state.adding:
                self._next_lesson_id += 1
                instance.pk = self._next_lesson_id
            instance._state.adding = False
            instance._state.db = using
            self.lessons[instance.pk] = self._clone_lesson(instance)

    @staticmethod
    def fake_validate_constraints(instance, exclude=None):
        exclude = set(exclude or ())
        if "position" not in exclude and instance.position is not None and instance.position < 1:
            raise ValidationError({"position": ["Ensure this value is greater than or equal to 1."]})
        if (
            "minimum_watch_percent" not in exclude
            and instance.minimum_watch_percent is not None
            and not (0 <= instance.minimum_watch_percent <= 100)
        ):
            raise ValidationError({"minimum_watch_percent": ["Ensure this value is between 0 and 100."]})
        if instance.content_type == Lesson.ContentType.TEXT:
            if _field_file_value(instance.video_file) or instance.video_duration_seconds is not None or instance.video_checksum or not instance.body:
                raise ValidationError("Constraint lesson_content_fields failed.")
        elif instance.content_type == Lesson.ContentType.VIDEO:
            if not _field_file_value(instance.video_file) or not instance.video_checksum or not instance.video_duration_seconds or instance.video_duration_seconds <= 0:
                raise ValidationError("Constraint lesson_content_fields failed.")

    def activate(self, stack):
        orig_getitem = ConnectionHandler.__getitem__
        stack.enter_context(
            patch.object(
                ConnectionHandler,
                "__getitem__",
                lambda handler, alias: self.connection if alias == "default" else orig_getitem(handler, alias),
            )
        )
        for model, manager in (
            (TrainingVersion, self.version_manager),
            (Module, self.module_manager),
            (Lesson, self.lesson_manager),
            (AuditLog, self.audit_manager),
            (Employee, self.employee_manager),
            (Notification, self.notification_manager),
        ):
            stack.enter_context(patch.object(model, "objects", manager))
            stack.enter_context(patch.object(model._meta, "default_manager", manager))
            stack.enter_context(patch.object(model._meta, "base_manager", manager))
        stack.enter_context(patch.object(Lesson, "validate_constraints", autospec=True, side_effect=self.fake_validate_constraints))
        stack.enter_context(patch.object(Lesson, "save", autospec=True, side_effect=self.fake_lesson_save))


class _UnsupportedStorage(Storage):
    pass


# ---------------------------------------------------------------------------
# GROUP A — Database-free isolated unit tests
# ---------------------------------------------------------------------------

@skipUnless(OFFLINE_ONLY, "Use the isolated module entry point for the database-free group.")
class WebsiteVideoUploadUnitTests(unittest.TestCase):
    """Database-free unit tests for OwnedVideoUpload and website lesson upload views."""

    def setUp(self):
        self.media = self.enterContext(tempfile.TemporaryDirectory(prefix="web-video-unit-"))
        self.enterContext(override_settings(MEDIA_ROOT=self.media, VIDEO_FFPROBE_PATH="ffprobe"))
        self.factory = RequestFactory()
        self.payload = SYNTHETIC_MP4_HEADER + b"unit-video-payload"

    def test_offline_bootstrap_blocks_database_driver_socket_and_dns(self):
        import MySQLdb
        from MySQLdb import _mysql

        self.assertEqual(settings.DATABASES["default"]["ENGINE"], "django.db.backends.dummy")
        for denied in (BaseDatabaseWrapper.connect, MySQLdb.connect, _mysql.connect, socket.getaddrinfo):
            with self.assertRaisesRegex(AssertionError, "External I/O"):
                denied(None)
        with self.assertRaisesRegex(AssertionError, "(?i)external I/O"):
            sys.audit("socket.connect", None, ("127.0.0.1", 3306))
        with patch.object(os, "environ", {"DJANGO_SETTINGS_MODULE": "config.settings"}), ExitStack() as stack:
            with self.assertRaisesRegex(RuntimeError, "without inherited Django settings"):
                _configure_offline_django(stack)

    def test_django_database_classes_decline_ordinary_and_inactive_runners(self):
        for test_class in (WebsiteVideoUploadDBRegressionTests, WebsiteVideoUploadConcurrencyTests):
            self.assertFalse(test_class.databases)
            self.assertTrue(test_class.__unittest_skip__)
            with patch("config.role_requirement_test_config.verify_identity") as identify:
                with self.assertRaises(UnsafeTestTarget):
                    test_class.setUpClass()
                identify.assert_not_called()
        config = object.__new__(IntegrationConfig)
        with patch.object(sys.modules[__name__], "validate_settings", return_value=config):
            with self.assertRaisesRegex(UnsafeTestTarget, "active guarded runner"):
                _require_guarded_database()

    def test_namespace_lookup_failure_retains_empty_reservation_and_propagates_original_error(self):
        db = self._activate_fake_db()
        self.enterContext(patch("training.video_uploads._probe_video_duration", return_value=42))
        original = OperationalError("synthetic namespace lookup error")

        def exists(query):
            if any("video_file__startswith" in filters for filters in query.filters):
                raise original
            return bool(query._evaluate_items())

        db.lesson_manager.exists_hook = exists
        request = self._post_request(f"/modules/{db.module.pk}/lessons/new/", {
            "title": "New video", "position": "1", "content_type": "VIDEO",
            "minimum_watch_percent": "90.00", "video_file": self._uploaded(),
        })
        with (
            patch.object(FileSystemStorage, "save") as storage,
            self.assertLogs("training.video_uploads", "ERROR") as logs,
        ):
            with self.assertRaises(OperationalError) as failure:
                LessonCreateView.as_view()(request, module_pk=db.module.pk)
        self.assertIs(failure.exception, original)
        storage.assert_not_called()
        reservations = list(Path(self.media).rglob("upload-*"))
        self.assertEqual(len(reservations), 1)
        self.assertEqual(list(reservations[0].iterdir()), [])
        self.assertIn(reservations[0].name, "\n".join(logs.output))
        self.assertNotIn(str(original), "\n".join(logs.output))

    def test_cleanup_retains_directory_substituted_at_reserved_path(self):
        db = self._activate_fake_db()
        uploaded = self._uploaded()
        owned = OwnedVideoUpload(Lesson(module=db.module), uploaded)
        key = owned.save(uploaded, 255)
        directory = Path(owned.storage.path(key)).parent
        original = directory.with_name("retained-original")
        directory.rename(original)
        directory.mkdir()
        unrelated = directory / "keep.mp4"
        unrelated.write_bytes(b"unrelated")
        with self.assertLogs("training.video_uploads", "ERROR"):
            owned.cleanup_if_unreferenced()
        self.assertEqual(unrelated.read_bytes(), b"unrelated")
        self.assertEqual((original / "video.mp4").read_bytes(), self.payload)

    def test_cleanup_failure_preserves_original_write_error_and_upload_evidence(self):
        db = self._activate_fake_db()
        self.enterContext(patch("training.video_uploads._probe_video_duration", return_value=42))
        original = OperationalError("synthetic lesson write error")

        def save(instance):
            raise original

        db.lesson_save_hook = save
        request = self._post_request(f"/modules/{db.module.pk}/lessons/new/", {
            "title": "New video", "position": "1", "content_type": "VIDEO",
            "minimum_watch_percent": "90.00", "video_file": self._uploaded(),
        })
        rmtree = shutil.rmtree

        def fail_owned_cleanup(path, *args, **kwargs):
            if Path(path).name.startswith("upload-"):
                raise OSError("synthetic delete error")
            return rmtree(path, *args, **kwargs)

        with (
            patch("training.video_uploads.shutil.rmtree", side_effect=fail_owned_cleanup),
            self.assertLogs("training.video_uploads", "ERROR") as logs,
        ):
            with self.assertRaises(OperationalError) as failure:
                LessonCreateView.as_view()(request, module_pk=db.module.pk)
        self.assertIs(failure.exception, original)
        self.assertEqual(list(self._all_files().values()), [self.payload])
        self.assertNotIn("synthetic delete error", "\n".join(logs.output))
        self.assertFalse(db.lessons)
        self.assertFalse(db.audits)

    def _uploaded(self, name="lesson.mp4", data=None, content_type="video/mp4"):
        return SimpleUploadedFile(name, self.payload if data is None else data, content_type=content_type)

    def _coordinator_user(self):
        return SimpleNamespace(
            pk=99,
            is_authenticated=True,
            is_active=True,
            is_superuser=True,
            get_username=lambda: "coordinator",
            get_full_name=lambda: "Training Coordinator",
            has_perm=lambda perm: True,
            has_perms=lambda perms: True,
            groups=SimpleNamespace(filter=lambda **kw: SimpleNamespace(exists=lambda: False)),
            employee=SimpleNamespace(is_active=True),
            _state=SimpleNamespace(db="default"),
        )

    def _post_request(self, path, data, *, url_name="lesson-create", view_name="training:lesson-create"):
        request = self.factory.post(path, data)
        request.user = self._coordinator_user()
        request.session = {}
        request.META["CSRF_COOKIE"] = "a" * 32
        request.resolver_match = SimpleNamespace(url_name=url_name, view_name=view_name, namespace="training")
        return request

    def _activate_fake_db(self):
        db = _FakeCurriculumDB()
        stack = self.enterContext(ExitStack())
        db.activate(stack)
        return db

    def _all_files(self):
        root = Path(self.media)
        return {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*")
            if path.is_file()
        }

    def _seed_existing_video_file(self, rel_path="training/videos/2026/01/upload-existing/video.mp4", data=b"existing-video"):
        target = Path(self.media) / PurePosixPath(rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target

    # 1. Operation ownership & storage isolation
    def test_01_owned_upload_isolation_rejects_non_filesystem_and_path_escapes(self):
        db = self._activate_fake_db()
        sibling_file = self._seed_existing_video_file(
            "training/videos/2026/01/upload-sibling/video.mp4",
            data=b"sibling-must-stay-intact",
        )
        root_sibling = self._seed_existing_video_file("training/videos/root-sibling.mp4", data=b"keep-me")

        for ext in ("mp4", "webm", "mov"):
            with self.subTest(extension=ext):
                instance = Lesson(module=db.module, content_type=Lesson.ContentType.VIDEO)
                uploaded = self._uploaded(name=f"../../Untrusted Path.{ext.upper()}")
                owned = OwnedVideoUpload(instance, uploaded)
                key = owned.save(uploaded, Lesson._meta.get_field("video_file").max_length)
                saved_path = Path(instance.video_file.storage.path(key)).resolve()
                media_root = Path(self.media).resolve()

                self.assertTrue(saved_path.is_relative_to(media_root))
                self.assertTrue(saved_path.parent.name.startswith("upload-"))
                self.assertEqual(saved_path.name, f"video.{ext}")
                self.assertNotIn("Untrusted", key)
                self.assertNotIn("..", key)
                self.assertEqual(saved_path.read_bytes(), self.payload)

                # Cleanup removes only this unreferenced operation directory, never siblings.
                owned.cleanup_if_unreferenced()
                self.assertFalse(saved_path.parent.exists())
                self.assertEqual(sibling_file.read_bytes(), b"sibling-must-stay-intact")
                self.assertEqual(root_sibling.read_bytes(), b"keep-me")

        # Non-FileSystemStorage is rejected fail-closed.
        non_fs_field = copy.copy(Lesson._meta.get_field("video_file"))
        non_fs_field.storage = _UnsupportedStorage()
        bad_instance = Lesson(module=db.module, content_type=Lesson.ContentType.VIDEO)
        bad_instance.__dict__["video_file"] = FieldFile(bad_instance, non_fs_field, "")
        with self.assertRaises(VideoStorageUnavailable):
            OwnedVideoUpload(bad_instance, self._uploaded())

        # Path-escape parent or root-level parent is rejected before creating directories.
        video_field = Lesson._meta.get_field("video_file")
        with patch.object(video_field, "generate_filename", return_value="video.mp4"):
            with self.assertRaises(VideoStorageUnavailable):
                OwnedVideoUpload(Lesson(module=db.module), self._uploaded())
        with patch.object(video_field, "generate_filename", return_value="../outside/video.mp4"):
            with self.assertRaises(Exception) as exc_ctx:
                OwnedVideoUpload(Lesson(module=db.module), self._uploaded())
            self.assertIn(exc_ctx.exception.__class__.__name__, ("SuspiciousFileOperation", "VideoStorageUnavailable"))
        outside_parent = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="escape-parent-"))).resolve()
        with patch.object(FileSystemStorage, "path", autospec=True, side_effect=lambda s, name="": str(Path(self.media).resolve()) if name == "" else str(outside_parent)):
            with self.assertRaises(VideoStorageUnavailable):
                OwnedVideoUpload(Lesson(module=db.module), self._uploaded())

        # Symlink candidate directory returned by mkdtemp is rejected.
        outside_dir = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="outside-target-"))).resolve()
        outside_marker = outside_dir / "secret.txt"
        outside_marker.write_text("untouched", encoding="utf-8")
        instance = Lesson(module=db.module)
        owned = OwnedVideoUpload(instance, self._uploaded())
        fake_symlink = owned.parent / "upload-symlink"
        original_lstat = Path.lstat

        def simulated_link(path):
            if path == fake_symlink:
                return SimpleNamespace(st_mode=stat.S_IFLNK)
            return original_lstat(path)

        with (
            patch.object(Path, "lstat", autospec=True, side_effect=simulated_link),
            patch.object(owned, "_mkdtemp", return_value=str(fake_symlink)),
            self.assertRaises(VideoStorageUnavailable),
        ):
            owned.save(self._uploaded(), 255)
        self.assertEqual(outside_marker.read_text(encoding="utf-8"), "untouched")

        # storage.save returning a key outside owned prefix fails closed.
        instance = Lesson(module=db.module)
        owned = OwnedVideoUpload(instance, self._uploaded())
        with patch.object(FileSystemStorage, "save", return_value="training/videos/wrong-dir/video.mp4"):
            with self.assertRaises(VideoStorageUnavailable):
                owned.save(self._uploaded(), 255)
        owned.cleanup_if_unreferenced()

        # Symlink/resolve escape during cleanup_if_unreferenced logs and never removes outside target.
        escape_owned = OwnedVideoUpload(Lesson(module=db.module), self._uploaded())
        escape_key = escape_owned.save(self._uploaded(), 255)
        escape_dir = Path(Lesson._meta.get_field("video_file").storage.path(escape_key)).parent
        for metadata in (
            SimpleNamespace(st_mode=stat.S_IFLNK),
            SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400),
        ):
            with (
                self.subTest(metadata=metadata),
                patch.object(Path, "lstat", autospec=True,
                             side_effect=lambda path: metadata if path == escape_dir else original_lstat(path)),
                patch("training.video_uploads.shutil.rmtree") as rmtree_mock,
                self.assertLogs("training.video_uploads", level="ERROR"),
            ):
                escape_owned.cleanup_if_unreferenced()
                rmtree_mock.assert_not_called()

        original_resolve = Path.resolve
        with (
            patch.object(Path, "resolve", autospec=True,
                         side_effect=lambda path, **kwargs:
                         outside_dir if path == escape_dir else original_resolve(path, **kwargs)),
            patch("training.video_uploads.shutil.rmtree") as rmtree_mock,
            self.assertLogs("training.video_uploads", level="ERROR"),
        ):
            escape_owned.cleanup_if_unreferenced()
        rmtree_mock.assert_not_called()
        self.assertEqual(outside_marker.read_text(encoding="utf-8"), "untouched")

        self.assertEqual(sibling_file.read_bytes(), b"sibling-must-stay-intact")
        self.assertEqual(root_sibling.read_bytes(), b"keep-me")

    # 2. Partial storage write cleanup + HTTP 503 without path leakage
    def test_02_partial_storage_write_cleans_up_and_returns_503_without_path_leaks(self):
        db = self._activate_fake_db()
        self.enterContext(patch("training.video_uploads._probe_video_duration", return_value=42))
        existing_key = "training/videos/2026/01/upload-existing/video.mp4"
        existing_bytes = SYNTHETIC_MP4_HEADER + b"original-persisted-bytes"
        existing_file = self._seed_existing_video_file(existing_key, data=existing_bytes)
        lesson = db.add_lesson(
            title="Existing Video",
            position=1,
            content_type=Lesson.ContentType.VIDEO,
            video_file=existing_key,
            video_duration_seconds=42,
            video_checksum=hashlib.sha256(existing_bytes).hexdigest(),
        )

        # Direct OwnedVideoUpload partial write -> OSError -> cleanup removes partial dir.
        owned = OwnedVideoUpload(Lesson(module=db.module), self._uploaded())
        orig_save = FileSystemStorage.save
        partial_dirs = []

        def write_partial_then_fail(storage_self, name, content, max_length=None):
            written = orig_save(storage_self, name, ContentFile(b"partial-bytes"), max_length=max_length)
            partial_dirs.append(Path(storage_self.path(written)).parent)
            raise OSError(f"Disk error inside {self.media}\\secret-mount")

        with patch.object(FileSystemStorage, "save", autospec=True, side_effect=write_partial_then_fail):
            with self.assertRaises(OSError):
                owned.save(self._uploaded(), 255)
        self.assertTrue(partial_dirs[0].exists())
        owned.cleanup_if_unreferenced()
        self.assertFalse(partial_dirs[0].exists())
        self.assertEqual(existing_file.read_bytes(), existing_bytes)

        # Website LessonCreateView & LessonUpdateView return 503 without leaking paths.
        partial_dirs.clear()
        for label, view_cls, path, kwargs, post_data in (
            (
                "create",
                LessonCreateView,
                f"/modules/{db.module.pk}/lessons/new/",
                {"module_pk": db.module.pk},
                {
                    "title": "New Video",
                    "content_type": "VIDEO",
                    "position": "2",
                    "minimum_watch_percent": "90.00",
                    "is_required": "on",
                    "video_file": self._uploaded("new.mp4"),
                },
            ),
            (
                "update",
                LessonUpdateView,
                f"/lessons/{lesson.pk}/edit/",
                {"pk": lesson.pk},
                {
                    "title": "Existing Video",
                    "content_type": "VIDEO",
                    "position": "1",
                    "minimum_watch_percent": "90.00",
                    "is_required": "on",
                    "video_file": self._uploaded("replacement.mp4", data=self.payload + b"v2"),
                },
            ),
        ):
            with self.subTest(operation=label):
                request = self._post_request(path, post_data, url_name=f"lesson-{label}")
                with patch.object(FileSystemStorage, "save", autospec=True, side_effect=write_partial_then_fail):
                    response = view_cls.as_view()(request, **kwargs)
                if hasattr(response, "render"):
                    response.render()
                body = response.content.decode("utf-8", errors="replace")
                self.assertEqual(response.status_code, 503)
                self.assertIn("Video storage is unavailable", body)
                for forbidden in (self.media, Path(self.media).name, "secret-mount", "upload-", "training/videos"):
                    self.assertNotIn(forbidden, body)
                self.assertFalse(partial_dirs[-1].exists())
                self.assertEqual(existing_file.read_bytes(), existing_bytes)
                self.assertEqual(db.audits, [])
                self.assertEqual(len(db.lessons), 1)
                self.assertEqual(db.lessons[lesson.pk].video_file.name, existing_key)

    # 3. Failure before SQL persistence leaves zero orphan bytes
    def test_03_failure_before_sql_persistence_leaves_zero_orphan_bytes(self):
        db = self._activate_fake_db()
        existing = self._seed_existing_video_file("training/videos/keep.mp4", data=b"keep")

        # Cleanup before save/directory reservation is a safe no-op.
        owned = OwnedVideoUpload(Lesson(module=db.module), self._uploaded())
        owned.cleanup_if_unreferenced()
        self.assertEqual(self._all_files(), {"training/videos/keep.mp4": b"keep"})

        # mkdtemp failure before storage write leaves zero upload-* dirs.
        owned_fail = OwnedVideoUpload(
            Lesson(module=db.module),
            self._uploaded(),
            mkdtemp=lambda **kwargs: (_ for _ in ()).throw(OSError("no space")),
        )
        with self.assertRaises(OSError):
            owned_fail.save(self._uploaded(), 255)
        owned_fail.cleanup_if_unreferenced()
        self.assertEqual(list(Path(self.media).rglob("upload-*")), [])
        self.assertEqual(existing.read_bytes(), b"keep")

        # ValidationError before storage reservation (bad position / probe failure) leaves zero orphan files.
        db.add_lesson(
            title="Taken Position",
            position=1,
            content_type=Lesson.ContentType.TEXT,
            body="Text body",
        )
        request = self._post_request(
            f"/modules/{db.module.pk}/lessons/new/",
            {
                "title": "Duplicate Position Video",
                "content_type": "VIDEO",
                "position": "1",
                "minimum_watch_percent": "90.00",
                "is_required": "on",
                "video_file": self._uploaded(),
            },
        )
        with patch("training.video_uploads._probe_video_duration", return_value=30):
            response = LessonCreateView.as_view()(request, module_pk=db.module.pk)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(Path(self.media).rglob("upload-*")), [])
        self.assertEqual(self._all_files(), {"training/videos/keep.mp4": b"keep"})

    # 4. SQL failure (IntegrityError / DatabaseError) after storage write
    def test_04_sql_failure_after_storage_write_rolls_back_and_deletes_only_new_upload(self):
        db = self._activate_fake_db()
        self.enterContext(patch("training.video_uploads._probe_video_duration", return_value=33))
        old_key = "training/videos/2026/01/upload-existing/video.mp4"
        old_bytes = SYNTHETIC_MP4_HEADER + b"old-bytes"
        old_file = self._seed_existing_video_file(old_key, data=old_bytes)
        lesson = db.add_lesson(
            title="Original",
            position=1,
            content_type=Lesson.ContentType.VIDEO,
            video_file=old_key,
            video_duration_seconds=33,
            video_checksum=hashlib.sha256(old_bytes).hexdigest(),
        )

        # IntegrityError in Lesson.save via LessonUpdateView -> form_invalid (200), rollback, new upload deleted.
        new_files_seen = []
        orig_save = FileSystemStorage.save

        def record_new_save(storage_self, name, content, max_length=None):
            saved = orig_save(storage_self, name, content, max_length=max_length)
            new_files_seen.append(Path(storage_self.path(saved)).parent)
            return saved

        def raise_integrity(instance):
            raise IntegrityError("Duplicate lesson position")

        db.lesson_save_hook = raise_integrity
        request = self._post_request(
            f"/lessons/{lesson.pk}/edit/",
            {
                "title": "Updated",
                "content_type": "VIDEO",
                "position": "1",
                "minimum_watch_percent": "90.00",
                "is_required": "on",
                "video_file": self._uploaded("replacement.mp4", data=self.payload + b"new"),
            },
            url_name="lesson-update",
        )
        with patch.object(FileSystemStorage, "save", autospec=True, side_effect=record_new_save):
            response = LessonUpdateView.as_view()(request, pk=lesson.pk)
        if hasattr(response, "render"):
            response.render()
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"conflicts with an existing record", response.content)
        self.assertGreaterEqual(db.connection.rollback_count, 1)
        self.assertEqual(db.lessons[lesson.pk].title, "Original")
        self.assertEqual(len(new_files_seen), 1)
        self.assertFalse(new_files_seen[0].exists())
        self.assertEqual(old_file.read_bytes(), old_bytes)
        self.assertEqual(db.lessons[lesson.pk].title, "Original")
        self.assertEqual(db.lessons[lesson.pk].video_file.name, old_key)
        self.assertEqual(db.audits, [])

        # IntegrityError on LessonCreateView also yields form_invalid (200) and deletes new upload.
        create_integrity_req = self._post_request(
            f"/modules/{db.module.pk}/lessons/new/",
            {
                "title": "Create Integrity Fail",
                "content_type": "VIDEO",
                "position": "2",
                "minimum_watch_percent": "90.00",
                "is_required": "on",
                "video_file": self._uploaded("create-int.mp4"),
            },
        )
        with patch.object(FileSystemStorage, "save", autospec=True, side_effect=record_new_save):
            create_int_resp = LessonCreateView.as_view()(create_integrity_req, module_pk=db.module.pk)
        if hasattr(create_int_resp, "render"):
            create_int_resp.render()
        self.assertEqual(create_int_resp.status_code, 200)
        self.assertIn(b"conflicts with an existing record", create_int_resp.content)
        self.assertFalse(new_files_seen[-1].exists())
        self.assertEqual(old_file.read_bytes(), old_bytes)

        # Post-storage ValidationError on Lesson.save rolls back, cleans new upload, returns form_invalid.
        def raise_validation(instance):
            raise ValidationError({"__all__": ["Post-storage validation failed"]})

        db.lesson_save_hook = raise_validation
        val_req = self._post_request(
            f"/lessons/{lesson.pk}/edit/",
            {
                "title": "Validation Fail",
                "content_type": "VIDEO",
                "position": "1",
                "minimum_watch_percent": "90.00",
                "is_required": "on",
                "video_file": self._uploaded("val-fail.mp4", data=self.payload + b"val"),
            },
            url_name="lesson-update",
        )
        with patch.object(FileSystemStorage, "save", autospec=True, side_effect=record_new_save):
            val_resp = LessonUpdateView.as_view()(val_req, pk=lesson.pk)
        if hasattr(val_resp, "render"):
            val_resp.render()
        self.assertEqual(val_resp.status_code, 200)
        self.assertIn(b"Post-storage validation failed", val_resp.content)
        self.assertFalse(new_files_seen[-1].exists())
        self.assertEqual(old_file.read_bytes(), old_bytes)

        # DatabaseError in Lesson.save propagates after rollback + owned dir deletion.
        def raise_db_error(instance):
            raise DatabaseError("Deadlock or generic SQL write failure")

        db.lesson_save_hook = raise_db_error
        create_req = self._post_request(
            f"/modules/{db.module.pk}/lessons/new/",
            {
                "title": "Create DB fail",
                "content_type": "VIDEO",
                "position": "2",
                "minimum_watch_percent": "90.00",
                "is_required": "on",
                "video_file": self._uploaded("create.mp4"),
            },
        )
        with patch.object(FileSystemStorage, "save", autospec=True, side_effect=record_new_save):
            with self.assertRaises(DatabaseError):
                LessonCreateView.as_view()(create_req, module_pk=db.module.pk)
        self.assertFalse(new_files_seen[-1].exists())
        self.assertEqual(old_file.read_bytes(), old_bytes)
        self.assertEqual(list(db.lessons.keys()), [lesson.pk])

    # 5. Audit failure (AuditWriteError / record_event raising) after storage + SQL write
    def test_05_audit_failure_after_storage_and_sql_write_rolls_back_and_cleans_new_upload(self):
        db = self._activate_fake_db()
        self.enterContext(patch("training.video_uploads._probe_video_duration", return_value=55))
        old_key = "training/videos/2026/01/upload-existing/video.mp4"
        old_file = self._seed_existing_video_file(old_key, data=b"preserve-old-file")

        # AuditLog.objects.create fails -> real record_event raises AuditWriteError.
        db.audit_manager.create_hook = lambda **kw: (_ for _ in ()).throw(DatabaseError("audit insert failed"))
        created_dirs = []
        orig_save = FileSystemStorage.save

        def track_save(storage_self, name, content, max_length=None):
            saved = orig_save(storage_self, name, content, max_length=max_length)
            created_dirs.append(Path(storage_self.path(saved)).parent)
            return saved

        request = self._post_request(
            f"/modules/{db.module.pk}/lessons/new/",
            {
                "title": "Audited Video",
                "content_type": "VIDEO",
                "position": "1",
                "minimum_watch_percent": "90.00",
                "is_required": "on",
                "video_file": self._uploaded(),
            },
        )
        with patch.object(FileSystemStorage, "save", autospec=True, side_effect=track_save):
            with self.assertRaises(AuditWriteError):
                LessonCreateView.as_view()(request, module_pk=db.module.pk)
        self.assertGreaterEqual(db.connection.rollback_count, 1)
        self.assertEqual(db.lessons, {})
        self.assertEqual(db.audits, [])
        self.assertEqual(len(created_dirs), 1)
        self.assertFalse(created_dirs[0].exists())
        self.assertEqual(old_file.read_bytes(), b"preserve-old-file")

        # Update replacement hitting AuditWriteError rolls back and preserves old video.
        existing_bytes = SYNTHETIC_MP4_HEADER + b"existing-for-audit-fail"
        existing_file = self._seed_existing_video_file(old_key, data=existing_bytes)
        existing_lesson = db.add_lesson(
            title="Existing",
            position=1,
            content_type=Lesson.ContentType.VIDEO,
            video_file=old_key,
            video_duration_seconds=55,
            video_checksum=hashlib.sha256(existing_bytes).hexdigest(),
        )
        update_req = self._post_request(
            f"/lessons/{existing_lesson.pk}/edit/",
            {
                "title": "Updated",
                "content_type": "VIDEO",
                "position": "1",
                "minimum_watch_percent": "90.00",
                "is_required": "on",
                "video_file": self._uploaded("replace.mp4", data=self.payload + b"audit-fail"),
            },
            url_name="lesson-update",
        )
        with patch.object(FileSystemStorage, "save", autospec=True, side_effect=track_save):
            with self.assertRaises(AuditWriteError):
                LessonUpdateView.as_view()(update_req, pk=existing_lesson.pk)
        self.assertEqual(len(created_dirs), 2)
        self.assertFalse(created_dirs[1].exists())
        self.assertEqual(existing_file.read_bytes(), existing_bytes)
        self.assertEqual(db.lessons[existing_lesson.pk].video_file.name, old_key)

    # 6. Explicit rollback / outer enclosing transaction.atomic() rejection
    def test_06_explicit_rollback_and_enclosing_atomic_durable_rejection(self):
        db = self._activate_fake_db()
        self.enterContext(patch("training.video_uploads._probe_video_duration", return_value=25))
        old_file = self._seed_existing_video_file("training/videos/keep.mp4", data=b"keep")

        # Enclosing transaction.atomic() triggers RuntimeError from durable=True before any file write.
        request = self._post_request(
            f"/modules/{db.module.pk}/lessons/new/",
            {
                "title": "Nested Atomic",
                "content_type": "VIDEO",
                "position": "1",
                "minimum_watch_percent": "90.00",
                "is_required": "on",
                "video_file": self._uploaded(),
            },
        )
        with transaction.atomic():
            with self.assertRaises(RuntimeError):
                LessonCreateView.as_view()(request, module_pk=db.module.pk)
        self.assertEqual(list(Path(self.media).rglob("upload-*")), [])
        self.assertEqual(old_file.read_bytes(), b"keep")

        # Enclosing transaction.atomic() on LessonUpdateView also rejects before creating files.
        existing_bytes = SYNTHETIC_MP4_HEADER + b"existing-for-durable"
        existing_key = "training/videos/2026/01/upload-existing/video.mp4"
        self._seed_existing_video_file(existing_key, data=existing_bytes)
        lesson = db.add_lesson(
            title="Existing",
            position=1,
            content_type=Lesson.ContentType.VIDEO,
            video_file=existing_key,
            video_duration_seconds=25,
            video_checksum=hashlib.sha256(existing_bytes).hexdigest(),
        )
        update_req = self._post_request(
            f"/lessons/{lesson.pk}/edit/",
            {
                "title": "Nested Update",
                "content_type": "VIDEO",
                "position": "1",
                "minimum_watch_percent": "90.00",
                "is_required": "on",
                "video_file": self._uploaded("nested-update.mp4"),
            },
            url_name="lesson-update",
        )
        with transaction.atomic():
            with self.assertRaises(RuntimeError):
                LessonUpdateView.as_view()(update_req, pk=lesson.pk)
        self.assertEqual([p.name for p in Path(self.media).rglob("upload-*")], ["upload-existing"])
        self.assertEqual(old_file.read_bytes(), b"keep")

        # Explicit rollback after storage write cleans up only the owned directory.
        class _ExplicitRollback(Exception):
            pass

        owned = OwnedVideoUpload(Lesson(module=db.module), self._uploaded())
        new_dir = None
        try:
            with transaction.atomic(durable=True):
                key = owned.save(self._uploaded(), 255)
                new_dir = Path(Lesson._meta.get_field("video_file").storage.path(key)).parent
                self.assertTrue(new_dir.exists())
                transaction.set_rollback(True)
                raise _ExplicitRollback
        except _ExplicitRollback:
            owned.cleanup_if_unreferenced()

        self.assertIsNotNone(new_dir)
        self.assertFalse(new_dir.exists())
        self.assertEqual(old_file.read_bytes(), b"keep")
        self.assertGreaterEqual(db.connection.rollback_count, 1)

    # 7. Uncertain commit outcome
    def test_07_uncertain_commit_outcome_retains_owned_directory_and_logs_error(self):
        db = self._activate_fake_db()
        self.enterContext(patch("training.video_uploads._probe_video_duration", return_value=30))

        # (a1) DB state check raises OperationalError during cleanup -> conservatively retained + logger.error.
        owned_op_err = OwnedVideoUpload(Lesson(module=db.module), self._uploaded())
        key_a1 = owned_op_err.save(self._uploaded(), 255)
        dir_a1 = Path(Lesson._meta.get_field("video_file").storage.path(key_a1)).parent
        db.lesson_manager.exists_hook = lambda qs: (_ for _ in ()).throw(OperationalError("Lost connection"))
        with self.assertLogs("training.video_uploads", level="ERROR") as logs:
            owned_op_err.cleanup_if_unreferenced()
        self.assertTrue(dir_a1.exists())
        self.assertTrue((dir_a1 / "video.mp4").exists())
        self.assertIn(dir_a1.name, "\n".join(logs.output))

        # (a2) needs_rollback=True on connection -> conservatively retained + logger.error.
        db.lesson_manager.exists_hook = None
        owned_nr = OwnedVideoUpload(Lesson(module=db.module), self._uploaded())
        key_a2 = owned_nr.save(self._uploaded(), 255)
        dir_a2 = Path(Lesson._meta.get_field("video_file").storage.path(key_a2)).parent
        db.connection.needs_rollback = True
        try:
            with self.assertLogs("training.video_uploads", level="ERROR") as logs:
                owned_nr.cleanup_if_unreferenced()
        finally:
            db.connection.needs_rollback = False
        self.assertTrue(dir_a2.exists())
        self.assertTrue((dir_a2 / "video.mp4").exists())
        self.assertIn(dir_a2.name, "\n".join(logs.output))

        # (b) Lesson row committed despite commit-phase OperationalError -> owned dir RETAINED.
        def fail_after_commit():
            # Commit succeeded on the server before transport dropped; rollback cannot undo it.
            db.connection._snapshots.clear()
            db.connection.commit_hook = None
            raise OperationalError("MySQL server has gone away after COMMIT")

        db.connection.commit_hook = fail_after_commit
        create_req = self._post_request(
            f"/modules/{db.module.pk}/lessons/new/",
            {
                "title": "Committed Despite Drop",
                "content_type": "VIDEO",
                "position": "1",
                "minimum_watch_percent": "90.00",
                "is_required": "on",
                "video_file": self._uploaded("committed.mp4"),
            },
        )
        with self.assertRaises(OperationalError):
            LessonCreateView.as_view()(create_req, module_pk=db.module.pk)
        self.assertEqual(len(db.lessons), 1)
        committed_lesson = next(iter(db.lessons.values()))
        committed_path = Path(committed_lesson.video_file.storage.path(committed_lesson.video_file.name))
        self.assertTrue(committed_path.exists())
        self.assertEqual(committed_path.read_bytes(), self.payload)

        # Also verify LessonUpdateView replacement committed despite OperationalError retains both files.
        replacement_bytes = self.payload + b"committed-replace"
        db.connection.commit_hook = fail_after_commit
        replace_req = self._post_request(
            f"/lessons/{committed_lesson.pk}/edit/",
            {
                "title": "Committed Replacement",
                "content_type": "VIDEO",
                "position": "1",
                "minimum_watch_percent": "90.00",
                "is_required": "on",
                "video_file": self._uploaded("replace-commit.mp4", data=replacement_bytes),
            },
            url_name="lesson-update",
        )
        with self.assertRaises(OperationalError):
            LessonUpdateView.as_view()(replace_req, pk=committed_lesson.pk)
        replaced_lesson = db.lessons[committed_lesson.pk]
        replaced_path = Path(replaced_lesson.video_file.storage.path(replaced_lesson.video_file.name))
        self.assertTrue(committed_path.exists())
        self.assertTrue(replaced_path.exists())
        self.assertEqual(replaced_path.read_bytes(), replacement_bytes)

    # 8. Concurrent reference race during cleanup
    def test_08_cleanup_retains_a_reported_reference(self):
        db = self._activate_fake_db()
        owned = OwnedVideoUpload(Lesson(module=db.module), self._uploaded())

        calls = []

        def race_exists(qs):
            calls.append((qs.locked, db.connection.in_atomic_block))
            # First check (unlocked during save) -> False; locked in-tx check during cleanup -> True.
            return bool(qs.locked)

        db.lesson_manager.exists_hook = race_exists
        key = owned.save(self._uploaded(), 255)
        saved_file = Path(Lesson._meta.get_field("video_file").storage.path(key))
        self.assertTrue(saved_file.exists())

        with patch("training.video_uploads.shutil.rmtree") as rmtree_mock:
            owned.cleanup_if_unreferenced()

        rmtree_mock.assert_not_called()
        self.assertTrue(db.lesson_manager.select_for_update_called)
        self.assertEqual(calls[0], (False, False))
        self.assertIn((True, True), calls[1:])
        self.assertTrue(saved_file.parent.exists())
        self.assertEqual(saved_file.read_bytes(), self.payload)

    # 9. Existing missing namespace collision in save()
    def test_09_existing_missing_namespace_collision_never_reuses_referenced_prefix(self):
        db = self._activate_fake_db()
        probe_owned = OwnedVideoUpload(Lesson(module=db.module), self._uploaded())
        parent = probe_owned.parent
        parent.mkdir(parents=True, exist_ok=True)

        # Historical Lesson points to a directory that no longer exists on disk.
        colliding_dir = Path(tempfile.mkdtemp(prefix="upload-", dir=parent)).resolve()
        colliding_prefix = colliding_dir.relative_to(Path(self.media).resolve()).as_posix() + "/"
        colliding_dir.rmdir()
        db.add_lesson(
            title="Missing File Historical Lesson",
            position=1,
            content_type=Lesson.ContentType.VIDEO,
            video_file=colliding_prefix + "video.mp4",
            video_duration_seconds=30,
            video_checksum="a" * 64,
        )

        attempts = 0
        real_mkdtemp = tempfile.mkdtemp

        def colliding_then_fresh(*, prefix, dir):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                colliding_dir.mkdir()
                return str(colliding_dir)
            return real_mkdtemp(prefix=prefix, dir=dir)

        owned = OwnedVideoUpload(Lesson(module=db.module), self._uploaded(), mkdtemp=colliding_then_fresh)
        key = owned.save(self._uploaded(), 255)
        self.assertEqual(attempts, 2)
        self.assertFalse(key.startswith(colliding_prefix))
        self.assertFalse(colliding_dir.exists())
        self.assertTrue(Path(Lesson._meta.get_field("video_file").storage.path(key)).exists())

        # Exhausting all 3 collision retries raises VideoStorageUnavailable without leaving empty dirs.
        always_colliding = OwnedVideoUpload(
            Lesson(module=db.module),
            self._uploaded(),
            mkdtemp=lambda *, prefix, dir: (colliding_dir.mkdir(exist_ok=True), str(colliding_dir))[1],
        )
        with self.assertRaises(VideoStorageUnavailable):
            always_colliding.save(self._uploaded(), 255)
        self.assertFalse(colliding_dir.exists())

    # 10. Historical media retention & invalid uploads fail before storage write
    def test_10_website_lifecycle_retention_and_malformed_uploads_fail_before_storage(self):
        db = self._activate_fake_db()

        # Malformed/invalid uploads fail before OwnedVideoUpload or storage.save are called.
        with patch("training.video_uploads._probe_video_duration") as probe_mock, patch.object(
            OwnedVideoUpload, "save"
        ) as owned_save_mock:
            for bad_name, bad_data in (
                ("empty.mp4", b""),
                ("malware.exe", self.payload),
                ("bad-header.mp4", b"not-a-valid-video-header"),
            ):
                with self.subTest(bad_name=bad_name):
                    req = self._post_request(
                        f"/modules/{db.module.pk}/lessons/new/",
                        {
                            "title": "Bad Upload",
                            "content_type": "VIDEO",
                            "position": "1",
                            "minimum_watch_percent": "90.00",
                            "is_required": "on",
                            "video_file": self._uploaded(bad_name, bad_data),
                        },
                    )
                    resp = LessonCreateView.as_view()(req, module_pk=db.module.pk)
                    self.assertEqual(resp.status_code, 200)
            probe_mock.assert_not_called()
            owned_save_mock.assert_not_called()

        # Probe failure also fails before OwnedVideoUpload.save.
        with patch(
            "training.video_uploads._probe_video_duration",
            side_effect=ValidationError("This video could not be read."),
        ), patch.object(OwnedVideoUpload, "save") as owned_save_mock:
            req = self._post_request(
                f"/modules/{db.module.pk}/lessons/new/",
                {
                    "title": "Unreadable",
                    "content_type": "VIDEO",
                    "position": "1",
                    "minimum_watch_percent": "90.00",
                    "is_required": "on",
                    "video_file": self._uploaded(),
                },
            )
            resp = LessonCreateView.as_view()(req, module_pk=db.module.pk)
            self.assertEqual(resp.status_code, 200)
            owned_save_mock.assert_not_called()
        self.assertEqual(self._all_files(), {})

        # Full create -> metadata edit -> replacement -> VIDEO-to-TEXT conversion retains all old files.
        with patch("training.video_uploads._probe_video_duration", return_value=69):
            create_req = self._post_request(
                f"/modules/{db.module.pk}/lessons/new/",
                {
                    "title": "Created Video",
                    "content_type": "VIDEO",
                    "position": "1",
                    "minimum_watch_percent": "85.00",
                    "is_required": "on",
                    "video_file": self._uploaded("v1.mp4", self.payload),
                },
            )
            create_resp = LessonCreateView.as_view()(create_req, module_pk=db.module.pk)
            self.assertEqual(create_resp.status_code, 302)
            self.assertEqual(db.lock_order[:2], ["TrainingVersion", "Module"])
            lesson = next(iter(db.lessons.values()))
            v1_key = lesson.video_file.name
            v1_path = Path(lesson.video_file.storage.path(v1_key))
            self.assertEqual(v1_path.read_bytes(), self.payload)

            # Metadata-only edit preserves existing video without touching OwnedVideoUpload.
            db.lock_order.clear()
            with patch.object(OwnedVideoUpload, "save") as owned_save_mock:
                meta_req = self._post_request(
                    f"/lessons/{lesson.pk}/edit/",
                    {
                        "title": "Renamed Video",
                        "content_type": "VIDEO",
                        "position": "1",
                        "minimum_watch_percent": "85.00",
                        "is_required": "on",
                    },
                    url_name="lesson-update",
                )
                self.assertEqual(LessonUpdateView.as_view()(meta_req, pk=lesson.pk).status_code, 302)
                owned_save_mock.assert_not_called()
            self.assertEqual(db.lock_order[:3], ["TrainingVersion", "Module", "Lesson"])
            self.assertEqual(db.lessons[lesson.pk].video_file.name, v1_key)

            # Replacement creates a new owned dir and keeps v1 intact.
            v2_bytes = self.payload + b"replacement-v2"
            replace_req = self._post_request(
                f"/lessons/{lesson.pk}/edit/",
                {
                    "title": "Replaced Video",
                    "content_type": "VIDEO",
                    "position": "1",
                    "minimum_watch_percent": "85.00",
                    "is_required": "on",
                    "video_file": self._uploaded("v2.mp4", v2_bytes),
                },
                url_name="lesson-update",
            )
            self.assertEqual(LessonUpdateView.as_view()(replace_req, pk=lesson.pk).status_code, 302)
            v2_key = db.lessons[lesson.pk].video_file.name
            v2_path = Path(db.lessons[lesson.pk].video_file.storage.path(v2_key))
            self.assertNotEqual(v1_key, v2_key)
            self.assertEqual(v1_path.read_bytes(), self.payload)
            self.assertEqual(v2_path.read_bytes(), v2_bytes)

            # VIDEO -> TEXT clears DB video metadata while retaining both old video files.
            text_req = self._post_request(
                f"/lessons/{lesson.pk}/edit/",
                {
                    "title": "Converted Text",
                    "content_type": "TEXT",
                    "body": "Written instructions now.",
                    "position": "1",
                    "minimum_watch_percent": "85.00",
                    "is_required": "on",
                },
                url_name="lesson-update",
            )
            self.assertEqual(LessonUpdateView.as_view()(text_req, pk=lesson.pk).status_code, 302)
            converted = db.lessons[lesson.pk]
            self.assertEqual(converted.content_type, Lesson.ContentType.TEXT)
            self.assertEqual(_field_file_value(converted.video_file), "")
            self.assertEqual(converted.video_checksum, "")
            self.assertIsNone(converted.video_duration_seconds)
            self.assertEqual(v1_path.read_bytes(), self.payload)
            self.assertEqual(v2_path.read_bytes(), v2_bytes)
            self.assertEqual(len(db.audits), 4)

    # 11. Existing API upload _OwnedUpload compatibility
    def test_11_api_owned_upload_compatibility_with_services_mkdtemp_patch(self):
        db = self._activate_fake_db()
        self.enterContext(patch("training.video_uploads._probe_video_duration", return_value=69))
        parent = OwnedVideoUpload(Lesson(module=db.module), self._uploaded()).parent
        parent.mkdir(parents=True, exist_ok=True)
        old_dir = Path(tempfile.mkdtemp(prefix="upload-", dir=parent)).resolve()
        old_prefix = old_dir.relative_to(Path(self.media).resolve()).as_posix() + "/"
        old_dir.rmdir()
        db.add_lesson(
            title="Existing API Missing Dir",
            position=1,
            content_type=Lesson.ContentType.VIDEO,
            video_file=old_prefix + "video.mp4",
            video_duration_seconds=69,
            video_checksum="b" * 64,
        )

        real_mkdtemp = tempfile.mkdtemp
        intercepted = False

        def reserve(*args, **kwargs):
            nonlocal intercepted
            prefix = kwargs.get("prefix", args[1] if len(args) > 1 else None)
            if prefix == "upload-" and not intercepted:
                intercepted = True
                old_dir.mkdir()
                return str(old_dir)
            return real_mkdtemp(*args, **kwargs)

        with patch("api.v1.video_management_services.tempfile.mkdtemp", side_effect=reserve):
            created = api_services.create_video_lesson(
                self._coordinator_user(),
                db.version.pk,
                db.module.pk,
                {
                    "title": "API Compatible",
                    "position": 2,
                    "video_file": self._uploaded("api.mp4"),
                },
            )
        self.assertTrue(intercepted)
        self.assertFalse(old_dir.exists())
        self.assertFalse(created.video_file.name.startswith(old_prefix))
        created_path = Path(created.video_file.storage.path(created.video_file.name))
        self.assertTrue(created_path.exists())

        # Failed API update_video_lesson cleans only the new upload directory and preserves existing file.
        db.lesson_save_hook = lambda inst: (_ for _ in ()).throw(IntegrityError("API conflict"))
        with self.assertRaises(IntegrityError):
            api_services.update_video_lesson(
                self._coordinator_user(),
                db.version.pk,
                db.module.pk,
                created.pk,
                {"video_file": self._uploaded("api-fail.mp4", data=self.payload + b"api-fail")},
            )
        self.assertTrue(created_path.exists())
        self.assertEqual(len(list(parent.glob("upload-*"))), 1)


# ---------------------------------------------------------------------------
# GROUP B — Database-backed & MySQL Concurrency Regression Suite
# ---------------------------------------------------------------------------

@skipUnless(_GUARDED_PROFILE, "Requires the explicitly approved guarded MySQL integration profile.")
class WebsiteVideoUploadDBRegressionTests(CurriculumTestCase):
    """Real Django Client DB regression tests for website video upload integrity."""

    databases = _GUARDED_DATABASES

    @classmethod
    def setUpClass(cls):
        _require_guarded_database()
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        _require_guarded_database()
        super().setUpTestData()
        cls.coordinator = get_user_model().objects.create_user(
            username="web-video-coordinator",
            password="test-only-password",
        )
        Group.objects.get(name="Training Coordinator").user_set.add(cls.coordinator)
        Group.objects.get(name="Employee").user_set.add(cls.employee_user)

    def setUp(self):
        _require_guarded_database()
        super().setUp()
        self.media = tempfile.TemporaryDirectory(prefix="web-video-db-")
        self.addCleanup(self.media.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=self.media.name))
        self.probe = self.enterContext(patch("training.video_uploads._probe_video_duration", return_value=69))
        self.client = Client()
        self.client.force_login(self.coordinator)
        self.draft = self.new_version()
        self.draft_module = Module.objects.create(training_version=self.draft, title="Draft module", position=1)
        self.payload = SYNTHETIC_MP4_HEADER + b"db-regression-payload"

    def _upload(self, data=None, name="lesson.mp4"):
        return SimpleUploadedFile(name, self.payload if data is None else data, content_type="video/mp4")

    def _create_url(self, module=None):
        return reverse("training:lesson-create", args=[(module or self.draft_module).pk])

    def _edit_url(self, lesson):
        return reverse("training:lesson-update", args=[lesson.pk])

    def _form_data(self, **overrides):
        data = {
            "title": "Safety Video",
            "content_type": Lesson.ContentType.VIDEO,
            "position": "1",
            "minimum_watch_percent": "90.00",
            "is_required": "on",
        }
        data.update(overrides)
        return data

    def _media_files(self):
        root = Path(self.media.name)
        return {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*")
            if path.is_file()
        }

    def _snapshot(self):
        return {
            model._meta.label: list(model.objects.order_by("pk").values())
            for model in (TrainingVersion, Module, Lesson, AuditLog)
        }

    def _create_video_lesson(self, *, data=None, **overrides):
        response = self.client.post(
            self._create_url(),
            self._form_data(video_file=self._upload(data=data), **overrides),
        )
        self.assertEqual(response.status_code, 302)
        return Lesson.objects.get(module=self.draft_module, position=int(overrides.get("position", 1)))

    def test_invalid_and_malformed_uploads_fail_before_storage_or_audit(self):
        existing = self._create_video_lesson()
        before, files = self._snapshot(), self._media_files()
        self.probe.reset_mock()

        for label, bad_file in (
            ("missing", None),
            ("empty", self._upload(b"", name="empty.mp4")),
            ("wrong_ext", self._upload(self.payload, name="wrong.exe")),
            ("bad_header", self._upload(b"corrupt-bytes", name="bad.mp4")),
        ):
            with self.subTest(case=label):
                payload = self._form_data(position="2")
                if bad_file is not None:
                    payload["video_file"] = bad_file
                response = self.client.post(self._create_url(), payload)
                self.assertEqual(response.status_code, 200)
                self.assertIn("video_file", response.context["form"].errors)
        self.probe.assert_not_called()

        with patch(
            "training.video_uploads._probe_video_duration",
            side_effect=ValidationError("This video could not be read."),
        ):
            failed_replace = self.client.post(
                self._edit_url(existing),
                self._form_data(video_file=self._upload(self.payload + b"bad")),
            )
            self.assertEqual(failed_replace.status_code, 200)
            self.assertIn("video_file", failed_replace.context["form"].errors)

        self.assertEqual(self._snapshot(), before)
        self.assertEqual(self._media_files(), files)

    def test_partial_storage_write_returns_503_without_path_leakage_and_cleans_up(self):
        lesson = self._create_video_lesson()
        storage = lesson.video_file.storage
        original_save = storage.save
        before, files = self._snapshot(), self._media_files()

        def fail_partial(name, content, max_length=None):
            original_save(name, ContentFile(b"partial"), max_length=max_length)
            raise OSError(f"private-disk-error {self.media.name}/secret")

        with patch.object(storage, "save", side_effect=fail_partial):
            create_resp = self.client.post(
                self._create_url(),
                self._form_data(position="2", video_file=self._upload(self.payload + b"new")),
            )
            edit_resp = self.client.post(
                self._edit_url(lesson),
                self._form_data(video_file=self._upload(self.payload + b"replace")),
            )
        for response in (create_resp, edit_resp):
            self.assertEqual(response.status_code, 503)
            body = response.content.decode("utf-8", errors="replace")
            self.assertIn("Video storage is unavailable", body)
            for leaked in (self.media.name, "private-disk-error", "secret", "upload-"):
                self.assertNotIn(leaked, body)
        self.assertEqual(self._snapshot(), before)
        self.assertEqual(self._media_files(), files)

    def test_sql_integrity_error_after_storage_write_rolls_back_and_preserves_existing(self):
        lesson = self._create_video_lesson()
        before, files = self._snapshot(), self._media_files()
        original_save = Lesson.save

        def fail_after_write(instance, *args, **kwargs):
            original_save(instance, *args, **kwargs)
            raise IntegrityError("Simulated DB uniqueness failure")

        with patch.object(Lesson, "save", fail_after_write):
            response = self.client.post(
                self._edit_url(lesson),
                self._form_data(title="Rolled Back", video_file=self._upload(self.payload + b"v2")),
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn("conflicts with an existing record", response.content.decode("utf-8"))
        self.assertEqual(self._snapshot(), before)
        self.assertEqual(self._media_files(), files)

    def test_audit_write_error_and_post_audit_rollback_clean_new_upload_and_preserve_old(self):
        lesson = self._create_video_lesson()
        before, files = self._snapshot(), self._media_files()

        with patch("training.views.record_event", side_effect=AuditWriteError("audit failed")):
            with self.assertRaises(AuditWriteError):
                self.client.post(
                    self._edit_url(lesson),
                    self._form_data(title="Audit Failure", video_file=self._upload(self.payload + b"v2")),
                )
        self.assertEqual(self._snapshot(), before)
        self.assertEqual(self._media_files(), files)

        from audit import services as audit_services

        def audit_then_validation_error(*args, **kwargs):
            audit_services.record_event(*args, **kwargs)
            raise ValidationError({"__all__": ["Post-audit rollback failure"]})

        with patch("training.views.record_event", side_effect=audit_then_validation_error):
            response = self.client.post(
                self._edit_url(lesson),
                self._form_data(title="Post-Audit Rollback", video_file=self._upload(self.payload + b"v3")),
            )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Post-audit rollback failure")
        self.assertEqual(self._snapshot(), before)
        self.assertEqual(self._media_files(), files)

    def test_uncertain_commit_retains_referenced_or_unverifiable_media(self):
        # Case A: Lesson row present in DB -> cleanup retains owned upload directory.
        uploaded = self._upload(self.payload + b"uncertain-present")
        owned_present = OwnedVideoUpload(Lesson(module=self.draft_module), uploaded)
        key = owned_present.save(uploaded, Lesson._meta.get_field("video_file").max_length)
        Lesson.objects.create(
            module=self.draft_module,
            title="Committed Row",
            position=1,
            content_type=Lesson.ContentType.VIDEO,
            video_file=key,
            video_checksum=hashlib.sha256(self.payload + b"uncertain-present").hexdigest(),
            video_duration_seconds=69,
        )
        owned_present.cleanup_if_unreferenced()
        self.assertTrue(Path(Lesson._meta.get_field("video_file").storage.path(key)).exists())

        # Case B: DB unavailable during cleanup check -> conservatively retains + emits logger.error.
        uploaded_err = self._upload(self.payload + b"uncertain-db-err")
        owned_err = OwnedVideoUpload(Lesson(module=self.draft_module), uploaded_err)
        err_key = owned_err.save(uploaded_err, Lesson._meta.get_field("video_file").max_length)
        err_path = Path(Lesson._meta.get_field("video_file").storage.path(err_key))
        with patch("django.db.models.query.QuerySet.exists", side_effect=OperationalError("DB gone")):
            with self.assertLogs("training.video_uploads", level="ERROR"):
                owned_err.cleanup_if_unreferenced()
        self.assertTrue(err_path.exists())

    def test_replacement_and_video_to_text_preserve_historical_bytes(self):
        lesson = self._create_video_lesson()
        v1_name = lesson.video_file.name
        v2_bytes = self.payload + b"replacement-v2"
        self.assertEqual(
            self.client.post(
                self._edit_url(lesson),
                self._form_data(title="Replaced", video_file=self._upload(v2_bytes)),
            ).status_code,
            302,
        )
        lesson.refresh_from_db()
        v2_name = lesson.video_file.name
        self.assertNotEqual(v1_name, v2_name)
        self.assertEqual(self._media_files()[v1_name], self.payload)
        self.assertEqual(self._media_files()[v2_name], v2_bytes)

        self.assertEqual(
            self.client.post(
                self._edit_url(lesson),
                self._form_data(
                    title="Now Text",
                    content_type=Lesson.ContentType.TEXT,
                    body="Written content after conversion.",
                ),
            ).status_code,
            302,
        )
        lesson.refresh_from_db()
        self.assertEqual(lesson.content_type, Lesson.ContentType.TEXT)
        self.assertFalse(lesson.video_file)
        self.assertEqual(lesson.video_checksum, "")
        self.assertIsNone(lesson.video_duration_seconds)
        self.assertEqual(self._media_files()[v1_name], self.payload)
        self.assertEqual(self._media_files()[v2_name], v2_bytes)

    def test_published_retired_immutability_and_permission_denial(self):
        draft_lesson = self._create_video_lesson()
        before, files = self._snapshot(), self._media_files()

        # Frozen versions (PUBLISHED & RETIRED) return 404 without video processing.
        self.probe.reset_mock()
        for status in (TrainingVersion.Status.PUBLISHED, TrainingVersion.Status.RETIRED):
            if status == TrainingVersion.Status.RETIRED:
                self.version.status = status
                self.version.save()
                before = self._snapshot()
            for method_url, data in (
                (self._create_url(self.module), self._form_data(position="9", video_file=self._upload())),
                (self._edit_url(self.video_lesson), self._form_data(video_file=self._upload())),
            ):
                self.assertEqual(self.client.get(method_url).status_code, 404)
                self.assertEqual(self.client.post(method_url, data).status_code, 404)

        # Permission denial: read-only viewer, Manager, Employee, anonymous.
        viewer = get_user_model().objects.create_user(username="web-video-viewer", password="pw")
        viewer.user_permissions.add(
            Permission.objects.get(content_type__app_label="training", codename="view_lesson"),
        )
        manager = get_user_model().objects.create_user(username="web-video-manager", password="pw")
        manager.groups.add(Group.objects.get(name="Manager"))
        for denied_user in (viewer, manager, self.employee_user):
            self.client.force_login(denied_user)
            self.assertEqual(
                self.client.post(
                    self._create_url(),
                    self._form_data(position="2", video_file=self._upload()),
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(
                    self._edit_url(draft_lesson),
                    self._form_data(video_file=self._upload()),
                ).status_code,
                403,
            )

        self.client.logout()
        self.assertIn(
            self.client.post(
                self._create_url(),
                self._form_data(position="2", video_file=self._upload()),
            ).status_code,
            (302, 403),
        )
        self.probe.assert_not_called()
        self.assertEqual(self._media_files(), files)
        self.assertEqual(self._snapshot(), before)

    def test_protected_video_playback_and_replay_preserve_replaced_and_old_media(self):
        lesson = self._create_video_lesson()
        v1_name = lesson.video_file.name
        v2_bytes = self.payload + b"published-replacement-v2"
        self.assertEqual(
            self.client.post(
                self._edit_url(lesson),
                self._form_data(title="Replaced Safety Video", video_file=self._upload(v2_bytes)),
            ).status_code,
            302,
        )
        lesson.refresh_from_db()
        v2_name = lesson.video_file.name

        from assessments.exam_services import save_answers, start_attempt, submit_attempt

        final = Assessment.objects.create(
            training_version=self.draft, kind="FINAL", title="Draft Final", time_limit_minutes=20,
            pass_percentage=100, shuffle_questions=True, shuffle_options=True,
        )
        item = AssessmentQuestion.objects.create(assessment=final, question_revision=self.revision, position=1, points=2)
        self.assertEqual(
            self.client.post(reverse("training:version-publish", args=[self.draft.pk]), {
                "publication_revision": builder_publication_revision(self.draft),
            }).status_code,
            302,
        )
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, TrainingVersion.Status.PUBLISHED)
        load_pre_premium_certificate_fixture(self.draft)

        assignment = TrainingAssignment.objects.create(
            employee=self.employee,
            training_version=self.draft,
            department_at_assignment=self.department,
            job_role_at_assignment=self.role,
            assigned_by=self.coordinator,
            assigned_at=self.now,
            started_at=self.now,
            status=TrainingAssignment.Status.IN_PROGRESS,
        )
        self.client.force_login(self.employee_user)

        started = self.client.post(
            reverse("training:video-session-start", args=[assignment.pk, lesson.pk]),
            data='{"position": 0}',
            content_type="application/json",
        )
        self.assertEqual(started.status_code, 201)
        session_id = started.json()["session_id"]
        media_url = reverse("training:video-media", args=[assignment.pk, lesson.pk, session_id])
        tracked = self.client.get(media_url)
        self.assertEqual(tracked.status_code, 200)
        self.assertEqual(tracked["Cache-Control"], "private, no-store")
        self.assertEqual(b"".join(tracked.streaming_content), v2_bytes)

        ranged = self.client.get(media_url, HTTP_RANGE="bytes=0-15")
        self.assertEqual(ranged.status_code, 206)
        self.assertEqual(b"".join(ranged.streaming_content), v2_bytes[:16])

        # Complete lesson, final assessment, and assignment -> verify read-only replay across PUBLISHED & RETIRED.
        completed_at = timezone.now()
        progress = LessonProgress.objects.get(assignment=assignment, lesson=lesson)
        progress.watched_ranges = [[0, 69]]
        progress.last_accessed_at = completed_at
        progress.completed_at = completed_at
        progress.save()
        session = VideoWatchSession.objects.get(pk=session_id)
        session.ended_at = completed_at
        session.completed_normally = True
        session.save()

        attempt, _ = start_attempt(self.employee_user, assignment.pk, final.pk)
        saved = save_answers(
            self.employee_user, attempt.pk, revision=0, answers={str(item.pk): self.correct_option.pk},
        )
        outcome = submit_attempt(self.employee_user, attempt.pk, revision=saved.response_version)
        self.assertTrue(outcome.passed)
        assignment.refresh_from_db()
        self.assertEqual(assignment.status, TrainingAssignment.Status.COMPLETED)
        self.assertEqual(assignment.certificate.qualifying_final_attempt_id, attempt.pk)

        replay_url = reverse("training:video-replay-media", args=[assignment.pk, lesson.pk])
        replay = self.client.get(replay_url)
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay["X-Playback-Mode"], "read-only-replay")
        self.assertEqual(replay["Cache-Control"], "private, no-store")
        self.assertEqual(b"".join(replay.streaming_content), v2_bytes)

        self.client.force_login(self.coordinator)
        self.assertEqual(
            self.client.post(reverse("training:version-retire", args=[self.draft.pk])).status_code,
            302,
        )
        self.client.force_login(self.employee_user)
        retired_replay = self.client.get(replay_url)
        self.assertEqual(retired_replay.status_code, 200)
        self.assertEqual(b"".join(retired_replay.streaming_content), v2_bytes)

        files = self._media_files()
        self.assertEqual(files[v1_name], self.payload)
        self.assertEqual(files[v2_name], v2_bytes)


@skipUnless(_GUARDED_PROFILE, "Requires the explicitly approved guarded MySQL integration profile.")
class WebsiteVideoUploadConcurrencyTests(SimpleTestCase):
    """Committed MySQL website upload races with isolated media and exact fixture cleanup."""

    databases = _GUARDED_DATABASES

    @classmethod
    def setUpClass(cls):
        _require_guarded_database()
        super().setUpClass()

    def setUp(self):
        _require_guarded_database()
        self.assertTrue(connection.get_autocommit())
        self.media = tempfile.TemporaryDirectory(prefix="web-video-race-")
        self.addCleanup(self.media.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=self.media.name))
        self.enterContext(patch("training.video_uploads._probe_video_duration", return_value=69))
        marker = "web-video-race-" + uuid4().hex[:16]
        self.users = []
        self.question_ids = []
        self.training_id = None
        self.groups = list(Group.objects.order_by("pk").values())
        self.grants = list(Group.permissions.through.objects.order_by("pk").values())
        self.addCleanup(self.cleanup_fixtures)
        for suffix in ("first", "second"):
            self.users.append(get_user_model().objects.create_user(username=f"{marker}-{suffix}", is_superuser=True))
        self.training = Training.objects.create(code=marker, catalog_title="Isolated", created_by=self.users[0])
        self.training_id = self.training.pk
        self.version = TrainingVersion.objects.create(
            training=self.training,
            version_number=1,
            title="Draft",
            created_by=self.users[0],
        )
        self.module = Module.objects.create(training_version=self.version, title="Module", position=1)
        self.payload = SYNTHETIC_MP4_HEADER + b"0" * 20
        self.video = Lesson.objects.create(
            module=self.module,
            title="Original",
            position=1,
            content_type=Lesson.ContentType.VIDEO,
            video_file=ContentFile(self.payload, name="original.mp4"),
            video_checksum=hashlib.sha256(self.payload).hexdigest(),
            video_duration_seconds=69,
        )
        question = Question.objects.create(code=f"{marker}-q1", created_by=self.users[0])
        self.question_ids.append(question.pk)
        revision = QuestionRevision.objects.create(
            question=question,
            revision_number=1,
            prompt="Wear PPE?",
            created_by=self.users[0],
        )
        QuestionOption.objects.create(question_revision=revision, text="Yes", position=1, is_correct=True)
        QuestionOption.objects.create(question_revision=revision, text="No", position=2)
        revision.status = "FROZEN"
        revision.frozen_at = timezone.now()
        revision.save()
        final = Assessment.objects.create(training_version=self.version, kind="FINAL", title="Final")
        AssessmentQuestion.objects.create(assessment=final, question_revision=revision, position=1, points=2)

    def cleanup_fixtures(self):
        _require_guarded_database()
        ids = [user.pk for user in self.users]
        for model, filters in (
            (AuditLog, {"actor_id__in": ids}),
            (AssessmentQuestion, {"assessment__training_version__training_id": self.training_id}),
            (Assessment, {"training_version__training_id": self.training_id}),
            (QuestionOption, {"question_revision__question_id__in": self.question_ids}),
            (QuestionRevision, {"question_id__in": self.question_ids}),
            (Question, {"pk__in": self.question_ids}),
            (Lesson, {"module__training_version__training_id": self.training_id}),
            (Module, {"training_version__training_id": self.training_id}),
            (TrainingVersion, {"training_id": self.training_id}),
            (Training, {"pk": self.training_id}),
            (get_user_model(), {"pk__in": ids}),
        ):
            models.QuerySet(model, using="default").filter(**filters)._raw_delete("default")
        self.assertEqual(list(Group.objects.order_by("pk").values()), self.groups)
        self.assertEqual(list(Group.permissions.through.objects.order_by("pk").values()), self.grants)
        connection.close()

    def _create_call(self, data):
        return (
            LessonCreateView.as_view(),
            f"/modules/{self.module.pk}/lessons/new/",
            {"module_pk": self.module.pk},
            data,
            "lesson-create",
        )

    def _update_call(self, data):
        return (
            LessonUpdateView.as_view(),
            f"/lessons/{self.video.pk}/edit/",
            {"pk": self.video.pk},
            data,
            "lesson-update",
        )

    def _publish_call(self):
        return (
            publish_version,
            f"/versions/{self.version.pk}/publish/",
            {"pk": self.version.pk},
            {"publication_revision": builder_publication_revision(self.version)},
            "version-publish",
        )

    def _api_call(self, data, *, creating=False):
        kwargs = {"version_pk": self.version.pk, "module_pk": self.module.pk}
        if creating:
            name, view, method = "management-video-lesson-create", VideoLessonCreateView, "post"
        else:
            name, view, method = "management-video-lesson-detail", VideoLessonDetailView, "patch"
            kwargs["pk"] = self.video.pk
        return view.as_view(), reverse(f"api:v1:{name}", kwargs=kwargs), kwargs, data, method

    def _dispatch(self, actor, call):
        view_fn, path, kwargs, data, route = call
        if route in {"post", "patch"}:
            request = getattr(APIRequestFactory(), route)(path, data, format="multipart")
            force_authenticate(request, user=actor)
        else:
            request = RequestFactory().post(path, data)
            request.user = actor
            request.session = {}
            request.META["CSRF_COOKIE"] = "c" * 32
            request.resolver_match = SimpleNamespace(
                url_name=route,
                view_name=f"training:{route}",
                namespace="training",
            )
        response = view_fn(request, **kwargs)
        if hasattr(response, "render"):
            response.render()
        return response.status_code

    def _race(self, calls, expected, *, hold_model=Lesson):
        held, dispatched, returned, release = (Event() for _ in range(4))
        thread = local()
        original = hold_model.save
        table = connection.ops.quote_name(TrainingVersion._meta.db_table)
        pk = connection.ops.quote_name(TrainingVersion._meta.pk.column)
        status = connection.ops.quote_name(TrainingVersion._meta.get_field("status").column)
        training_id = connection.ops.quote_name(TrainingVersion._meta.get_field("training").column)
        locked_where = {
            f"FROM {table} WHERE ({table}.{pk} = %s AND {table}.{status} = %s)": (
                self.version.pk, TrainingVersion.Status.DRAFT,
            ),
            f"FROM {table} WHERE ({table}.{pk} = %s AND {table}.{training_id} = %s)": (
                self.version.pk, self.version.training_id,
            ),
        }

        def hold(instance, *args, **kwargs):
            result = original(instance, *args, **kwargs)
            if getattr(thread, "role", None) == "first":
                self.assertTrue(connection.in_atomic_block)
                held.set()
                if not release.wait(30):
                    raise AssertionError("First website mutation was not released")
            return result

        def observe(execute, sql, params, many, context):
            matches = (
                not many
                and sql.rstrip().upper().endswith("FOR UPDATE")
                and any(clause in " ".join(sql.split()) and tuple(params or ()) == args
                        for clause, args in locked_where.items())
            )
            if not matches or dispatched.is_set():
                return execute(sql, params, many, context)
            dispatched.set()
            try:
                return execute(sql, params, many, context)
            finally:
                returned.set()

        def run(role, actor, call):
            thread.role = role
            close_old_connections()
            try:
                _require_guarded_database()
                with connection.cursor() as cursor:
                    cursor.execute("SET SESSION innodb_lock_wait_timeout=10")
                observer = connection.execute_wrapper(observe) if role == "second" else nullcontext()
                try:
                    with observer:
                        return self._dispatch(actor, call)
                except Http404:
                    return 404
            finally:
                connection.close()

        with patch.object(hold_model, "save", hold), ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(run, "first", self.users[0], calls[0])
            try:
                self.assertTrue(held.wait(15), "First mutation never reached its uncommitted write")
                second = pool.submit(run, "second", self.users[1], calls[1])
                self.assertTrue(dispatched.wait(15), "Second request never dispatched the target version lock")
                returned_while_locked = returned.wait(1)
            finally:
                release.set()
            statuses = first.result(20), second.result(20)
        self.assertFalse(returned_while_locked, "Version lock returned before release")
        self.assertTrue(returned.is_set(), "Version lock did not return")
        self.assertEqual(statuses, expected)

    def test_concurrent_website_replacement_and_publish_serialize_on_version_lock(self):
        replacement = self.payload + b"publish-race"
        self._race(
            [
                self._update_call({
                    "title": "Updated Before Publish",
                    "content_type": Lesson.ContentType.VIDEO,
                    "position": "1",
                    "minimum_watch_percent": "90.00",
                    "is_required": "on",
                    "video_file": SimpleUploadedFile("new.mp4", replacement, content_type="video/mp4"),
                }),
                self._publish_call(),
            ],
            (302, 409),
            hold_model=Lesson,
        )
        self.version.refresh_from_db()
        self.assertEqual(self.version.status, TrainingVersion.Status.DRAFT)
        self.assertEqual(self._dispatch(self.users[1], self._publish_call()), 302)
        self.version.refresh_from_db()
        self.video.refresh_from_db()
        self.assertEqual(self.version.status, TrainingVersion.Status.PUBLISHED)
        self.assertEqual(self.video.video_checksum, hashlib.sha256(replacement).hexdigest())
        files = [p.read_bytes() for p in Path(self.media.name).rglob("*.mp4")]
        self.assertCountEqual(files, [self.payload, replacement])
        self.assertEqual(
            list(AuditLog.objects.filter(actor__in=self.users).order_by("pk").values_list("action", flat=True)),
            ["training.lesson.updated", "training.trainingversion.published"],
        )

    def test_concurrent_publish_then_website_replacement_rejects_with_404_and_zero_orphans(self):
        rejected_replacement = self.payload + b"after-publish"
        self._race(
            [
                self._publish_call(),
                self._update_call({
                    "title": "Late Edit",
                    "content_type": Lesson.ContentType.VIDEO,
                    "position": "1",
                    "minimum_watch_percent": "90.00",
                    "is_required": "on",
                    "video_file": SimpleUploadedFile("late.mp4", rejected_replacement, content_type="video/mp4"),
                }),
            ],
            (302, 404),
            hold_model=TrainingVersion,
        )
        self.version.refresh_from_db()
        self.video.refresh_from_db()
        self.assertEqual(self.version.status, TrainingVersion.Status.PUBLISHED)
        self.assertEqual(self.video.video_checksum, hashlib.sha256(self.payload).hexdigest())
        files = [p.read_bytes() for p in Path(self.media.name).rglob("*.mp4")]
        self.assertEqual(files, [self.payload])
        self.assertEqual(
            list(AuditLog.objects.filter(actor__in=self.users).values_list("action", flat=True)),
            ["training.trainingversion.published"],
        )

    def test_concurrent_website_duplicate_position_creates_keep_single_row_and_zero_orphans(self):
        first_new = self.payload + b"pos2-first"
        second_new = self.payload + b"pos2-second"
        self._race(
            [
                self._create_call({
                    "title": "New Video",
                    "content_type": Lesson.ContentType.VIDEO,
                    "position": "2",
                    "minimum_watch_percent": "90.00",
                    "is_required": "on",
                    "video_file": SimpleUploadedFile("one.mp4", first_new, content_type="video/mp4"),
                }),
                self._create_call({
                    "title": "New Video",
                    "content_type": Lesson.ContentType.VIDEO,
                    "position": "2",
                    "minimum_watch_percent": "90.00",
                    "is_required": "on",
                    "video_file": SimpleUploadedFile("two.mp4", second_new, content_type="video/mp4"),
                }),
            ],
            (302, 200),
            hold_model=Lesson,
        )
        self.assertEqual(Lesson.objects.filter(module=self.module, position=2).count(), 1)
        files = [p.read_bytes() for p in Path(self.media.name).rglob("*.mp4")]
        self.assertCountEqual(files, [self.payload, first_new])
        self.assertEqual(AuditLog.objects.filter(actor__in=self.users).count(), 1)

    def test_two_concurrent_website_replacements_preserve_both_files_and_consistent_audit(self):
        first = self.payload + b"first-replacement"
        second = self.payload + b"second-replacement"
        self._race(
            [
                self._update_call({
                    "title": "First Title",
                    "content_type": Lesson.ContentType.VIDEO,
                    "position": "1",
                    "minimum_watch_percent": "90.00",
                    "is_required": "on",
                    "video_file": SimpleUploadedFile("same.mp4", first, content_type="video/mp4"),
                }),
                self._update_call({
                    "title": "Second Title",
                    "content_type": Lesson.ContentType.VIDEO,
                    "position": "1",
                    "minimum_watch_percent": "90.00",
                    "is_required": "on",
                    "video_file": SimpleUploadedFile("same.mp4", second, content_type="video/mp4"),
                }),
            ],
            (302, 302),
            hold_model=Lesson,
        )
        self.video.refresh_from_db()
        self.assertEqual(self.video.title, "Second Title")
        self.assertEqual(self.video.video_checksum, hashlib.sha256(second).hexdigest())
        files = [p.read_bytes() for p in Path(self.media.name).rglob("*.mp4")]
        self.assertCountEqual(files, [self.payload, first, second])
        self.assertEqual(AuditLog.objects.filter(actor__in=self.users).count(), 2)

    def _video_data(self, title, position, payload):
        return {
            "title": title,
            "content_type": "VIDEO",
            "position": str(position),
            "minimum_watch_percent": "90.00",
            "is_required": "true",
            "video_file": SimpleUploadedFile("new.mp4", payload, content_type="video/mp4"),
        }

    def _media_bytes(self):
        return [item.read_bytes() for item in Path(self.media.name).rglob("*.mp4")]

    def _audit_actions(self):
        return list(AuditLog.objects.filter(actor__in=self.users).order_by("pk").values_list("action", flat=True))

    def test_website_and_api_duplicate_position_uploads_serialize_in_both_orders(self):
        website, api = self.payload + b"-website", self.payload + b"-api"
        self._race(
            [self._create_call(self._video_data("Website author", 2, website)),
             self._api_call(self._video_data("API author", 2, api), creating=True)],
            (302, 400),
        )
        self._race(
            [self._api_call(self._video_data("API author", 3, api), creating=True),
             self._create_call(self._video_data("Website author", 3, website))],
            (201, 200),
        )
        for position, payload in ((2, website), (3, api)):
            lesson = Lesson.objects.get(module=self.module, position=position)
            self.assertEqual(lesson.video_checksum, hashlib.sha256(payload).hexdigest())
        self.assertCountEqual(self._media_bytes(), [self.payload, website, api])
        self.assertEqual(self._audit_actions(), ["training.lesson.created"] * 2)

    def test_api_replacement_commits_before_website_publication(self):
        replacement = self.payload + b"-api-replacement"
        self._race(
            [self._api_call(self._video_data("API replacement", 1, replacement)), self._publish_call()],
            (200, 409),
        )
        self.version.refresh_from_db()
        self.assertEqual(self.version.status, TrainingVersion.Status.DRAFT)
        self.assertEqual(self._dispatch(self.users[1], self._publish_call()), 302)
        self.version.refresh_from_db()
        self.video.refresh_from_db()
        self.assertEqual(self.version.status, TrainingVersion.Status.PUBLISHED)
        self.assertEqual(self.video.video_checksum, hashlib.sha256(replacement).hexdigest())
        self.assertCountEqual(self._media_bytes(), [self.payload, replacement])
        self.assertEqual(self._audit_actions(), ["training.lesson.updated", "training.trainingversion.published"])

    def test_website_publication_rejects_waiting_api_replacement(self):
        self._race(
            [self._publish_call(), self._api_call(self._video_data("Late API upload", 1, self.payload + b"-late"))],
            (302, 404),
            hold_model=TrainingVersion,
        )
        self.version.refresh_from_db()
        self.video.refresh_from_db()
        self.assertEqual(self.version.status, TrainingVersion.Status.PUBLISHED)
        self.assertEqual(self.video.video_checksum, hashlib.sha256(self.payload).hexdigest())
        self.assertEqual(self._media_bytes(), [self.payload])
        self.assertEqual(self._audit_actions(), ["training.trainingversion.published"])

    def test_upload_retains_bytes_when_commit_acknowledgment_is_uncertain(self):
        _require_guarded_database()

        def connection_id():
            with connection.cursor() as cursor:
                cursor.execute("SELECT CONNECTION_ID()")
                return cursor.fetchone()[0]

        observer_id = connection_id()
        first = self.payload + b"-durable"
        second = self.payload + b"-rolled-back"

        def write(position, payload, durable):
            close_old_connections()
            try:
                _require_guarded_database()
                self.assertNotEqual(connection_id(), observer_id)
                database = connections["default"]
                guarded_commit = database._commit
                sentinel = OperationalError(2013, "synthetic lost commit acknowledgment")

                def uncertain_commit():
                    if durable:
                        guarded_commit()
                    raise sentinel

                call = self._create_call(self._video_data("Uncertain upload", position, payload))
                with patch.object(database, "_commit", uncertain_commit):
                    with self.assertRaises(OperationalError) as failure:
                        self._dispatch(self.users[0], call)
                self.assertIs(failure.exception, sentinel)
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.assertLogs("training.video_uploads", "ERROR"):
                pool.submit(write, 2, first, True).result(20)
                pool.submit(write, 3, second, False).result(20)
        persisted = Lesson.objects.get(module=self.module, position=2)
        self.assertEqual(persisted.video_checksum, hashlib.sha256(first).hexdigest())
        self.assertFalse(Lesson.objects.filter(module=self.module, position=3).exists())
        self.assertCountEqual(self._media_bytes(), [self.payload, first, second])
        self.assertEqual(self._audit_actions(), ["training.lesson.created"])


if OFFLINE_ONLY:
    try:
        unittest.main(argv=[sys.argv[0], "-v", "WebsiteVideoUploadUnitTests"])
    finally:
        _offline_stack.close()
