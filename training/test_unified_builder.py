"""Focused regression suite for the unified training & assessment builder.

Run the 100% database-free Group A tests directly:
    python -B -m training.test_unified_builder
Run Group B integration tests under Django/MySQL:
    python manage.py test training.test_unified_builder
"""

from contextlib import ExitStack
import copy
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import skipIf, skipUnless
from unittest.mock import patch

from django.apps import apps
from django.conf import settings


def _block_external_io(*args, **kwargs):
    raise AssertionError("External I/O is forbidden in database-free unified builder tests.")


def _audit_external_io(event, args):
    if event.startswith(("socket.", "sqlite3.connect", "subprocess.")):
        _block_external_io()


def _configure_offline_django(stack):
    if "DJANGO_SETTINGS_MODULE" in os.environ or settings.configured or apps.ready:
        raise RuntimeError("Run offline unified builder tests in a fresh process without inherited Django settings.")

    sys.addaudithook(_audit_external_io)
    for name in (
        "create_connection",
        "getaddrinfo",
        "gethostbyname",
        "gethostbyname_ex",
        "gethostbyaddr",
        "getnameinfo",
        "getfqdn",
    ):
        stack.enter_context(patch.object(socket, name, _block_external_io))

    stack.enter_context(patch.object(sqlite3, "connect", _block_external_io))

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

    secret = "database-free-unified-builder-test-" + "x" * 40
    media = stack.enter_context(tempfile.TemporaryDirectory(prefix="unified-builder-bootstrap-"))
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

if not apps.ready:
    raise RuntimeError("Use the isolated module entry point or the Django test runner.")

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, models
from django.db.backends.base.base import BaseDatabaseWrapper
from django.db.backends.mysql.features import DatabaseFeatures as MySQLFeatures
from django.db.backends.mysql.operations import DatabaseOperations as MySQLOperations
from django.db.transaction import TransactionManagementError
from django.db.utils import ConnectionHandler
from django.http import QueryDict
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from assessments.builder_services import (
    AssessmentBuilderError,
    OBJECTIVE_QUESTION_TYPES,
    R07_FINAL_PASS_PERCENTAGE,
    R07_MAX_ATTEMPTS,
    WRITTEN_QUESTION_TYPES,
    build_question_bank_picker_items,
    clone_version_assessments,
    freeze_version_draft_revisions,
    scrub_assessment_for_learner_preview,
    serialize_version_assessments_for_builder,
    sync_version_assessments_locked,
    validate_builder_assessment_payload,
)
from assessments.models import (
    Assessment,
    AssessmentQuestion,
    Question,
    QuestionOption,
    QuestionRevision,
)
from audit.models import AuditLog
from config.model_test_utils import CurriculumTestCase
from organization.models import Department, Employee, JobRole
from training.builder_forms import parse_builder_request
from training.builder_services import (
    BuilderConflictError,
    BuilderPermissionError,
    BuilderValidationError,
    build_course_preview_context,
    builder_publication_revision,
    build_empty_builder_state,
    clone_published_version_to_draft,
    load_builder_state,
    normalize_builder_payload,
    parse_bool_value,
    parse_decimal_value,
    parse_int_value,
    publish_builder_version,
    resolve_training_builder_target,
    save_builder_draft,
)
from training.models import Lesson, Module, Training, TrainingAssignment, TrainingVersion, VideoAssetDuration


SYNTHETIC_MP4_HEADER = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 16
REPO_ROOT = Path(__file__).resolve().parents[1]
_SENSITIVE_AUDIT_SENTINELS = (
    "SECRET_PROMPT_SENTINEL",
    "SECRET_EXPLANATION_SENTINEL",
    "SECRET_OPTION_TEXT_SENTINEL",
    "is_correct",
)


def _objective_question_payload(
    *,
    prompt="Which safety gear is mandatory?",
    explanation="Always wear PPE before entering.",
    question_type="SINGLE_CHOICE",
    points="2.00",
    options=None,
    **extra,
):
    if options is None:
        if question_type == "TRUE_FALSE":
            options = [
                {"text": "True", "is_correct": True},
                {"text": "False", "is_correct": False},
            ]
        else:
            options = [
                {"text": "Safety goggles", "is_correct": True},
                {"text": "No protection", "is_correct": False},
            ]
    payload = {
        "question_type": question_type,
        "prompt": prompt,
        "explanation": explanation,
        "points": points,
        "options": options,
    }
    payload.update(extra)
    return payload


def _assert_audit_logs_scrubbed(test_case, records):
    for entry in records:
        serialized = json.dumps({
            "action": entry.get("action") if isinstance(entry, dict) else entry.action,
            "before": entry.get("before_data") if isinstance(entry, dict) else entry.before_data,
            "after": entry.get("after_data") if isinstance(entry, dict) else entry.after_data,
            "reason": entry.get("reason") if isinstance(entry, dict) else entry.reason,
        })
        for sentinel in _SENSITIVE_AUDIT_SENTINELS:
            test_case.assertNotIn(sentinel, serialized)
        for forbidden_key in ('"prompt":', '"explanation":', '"is_correct":', '"option_text":'):
            test_case.assertNotIn(forbidden_key, serialized)


# ---------------------------------------------------------------------------
# In-memory fakes for Group A (100% database-free)
# ---------------------------------------------------------------------------

class _FakeTransactionConnection:
    """In-memory connection state supporting django.db.transaction.atomic without DB."""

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
        if self._snapshots:
            self.db_store.restore_snapshot(self._snapshots.pop())

    def commit(self):
        self._snapshots.clear()

    def rollback(self):
        if self._snapshots:
            self.db_store.restore_snapshot(self._snapshots.pop(0))
        self._snapshots.clear()

    def set_rollback(self, rollback):
        self.needs_rollback = rollback

    def validate_no_broken_transaction(self):
        if self.needs_rollback:
            raise TransactionManagementError(
                "An error occurred in the current transaction."
            )

    def close(self):
        pass


def _resolve_attr_path(obj, attr_path, db_store):
    current = obj
    for part in attr_path:
        if current is None:
            return None
        if part == "pk":
            part = "id"
        if part == "question" and isinstance(current, QuestionRevision):
            current = db_store.questions.get(current.question_id)
        elif part == "question_revision" and isinstance(current, AssessmentQuestion):
            current = db_store.revisions.get(current.question_revision_id)
        elif part == "assessment" and isinstance(current, AssessmentQuestion):
            current = db_store.assessments.get(current.assessment_id)
        else:
            current = getattr(current, part)
    return current


def _matches_fake_filters(obj, filters, db_store):
    for key, expected in filters.items():
        parts = key.split("__")
        lookup = "exact"
        if parts[-1] in ("in", "startswith", "iexact"):
            lookup = parts[-1]
            attr_path = parts[:-1]
        else:
            attr_path = parts
        actual = _resolve_attr_path(obj, attr_path, db_store)
        if isinstance(actual, models.Model):
            actual_val = actual.pk
        else:
            actual_val = actual
        if lookup == "in":
            allowed = [item.pk if isinstance(item, models.Model) else item for item in expected]
            if actual_val not in allowed:
                return False
        elif lookup == "startswith":
            if not str(actual_val or "").startswith(str(expected)):
                return False
        elif lookup == "iexact":
            if str(actual_val or "").lower() != str(expected or "").lower():
                return False
        else:
            expected_val = expected.pk if isinstance(expected, models.Model) else expected
            if actual_val != expected_val:
                return False
    return True


class _FakeQuerySet:
    """In-memory QuerySet double tracking row locks, sorting, and values_list."""

    def __init__(
        self,
        manager,
        *,
        filters=None,
        excludes=None,
        locked=False,
        order_fields=(),
        values_fields=None,
        flat=False,
        limit=None,
    ):
        self.manager = manager
        self.model = manager.model
        self.filters = list(filters or [])
        self.excludes = list(excludes or [])
        self.locked = locked
        self.order_fields = tuple(order_fields)
        self.values_fields = values_fields
        self.flat = flat
        self.limit = limit

    def _clone(self, **updates):
        return _FakeQuerySet(
            self.manager,
            filters=updates.get("filters", self.filters),
            excludes=updates.get("excludes", self.excludes),
            locked=updates.get("locked", self.locked),
            order_fields=updates.get("order_fields", self.order_fields),
            values_fields=updates.get("values_fields", self.values_fields),
            flat=updates.get("flat", self.flat),
            limit=updates.get("limit", self.limit),
        )

    def using(self, alias):
        return self._clone()

    def select_related(self, *fields):
        return self._clone()

    def prefetch_related(self, *fields):
        return self._clone()

    def only(self, *fields):
        return self._clone()

    def all(self):
        return self._clone()

    def none(self):
        return self._clone(filters=[{"id": -1}])

    def complex_filter(self, filter_obj):
        if not filter_obj:
            return self._clone()
        if isinstance(filter_obj, dict):
            return self.filter(**filter_obj)
        return self._clone()

    def annotate(self, **kwargs):
        return self._clone()

    def order_by(self, *fields):
        return self._clone(order_fields=fields)

    def filter(self, *args, **kwargs):
        return self._clone(filters=[*self.filters, kwargs])

    def exclude(self, *args, **kwargs):
        return self._clone(excludes=[*self.excludes, kwargs])

    def select_for_update(self, *args, **kwargs):
        return self._clone(locked=True)

    def values_list(self, *fields, flat=False):
        return self._clone(values_fields=fields, flat=flat)

    def __getitem__(self, item):
        if isinstance(item, slice):
            return self._clone(limit=item.stop)
        return self._evaluate_items()[item]

    def _evaluate_items(self):
        self.manager.db.connection.validate_no_broken_transaction()
        items = [
            self.manager.clone_fn(obj)
            for obj in self.manager.records_fn()
            if all(_matches_fake_filters(obj, f, self.manager.db) for f in self.filters)
            and not any(_matches_fake_filters(obj, e, self.manager.db) for e in self.excludes)
        ]
        for field in reversed(self.order_fields):
            desc = field.startswith("-")
            key_name = field[1:] if desc else field
            parts = key_name.split("__")
            items.sort(
                key=lambda obj: _resolve_attr_path(obj, parts, self.manager.db) or "",
                reverse=desc,
            )
        if self.limit is not None:
            items = items[: self.limit]
        if self.locked and items:
            self.manager.db.lock_events.append((self.model.__name__, [obj.pk for obj in items]))
        if self.model is QuestionRevision:
            for rev in items:
                rev.option_count = sum(
                    1 for opt in self.manager.db.options.values() if opt.question_revision_id == rev.pk
                )
        return items

    def _project(self, items):
        if self.values_fields is None:
            return items
        if self.flat:
            field_name = self.values_fields[0]
            return [_resolve_attr_path(obj, [field_name], self.manager.db) for obj in items]
        return [
            tuple(_resolve_attr_path(obj, [f], self.manager.db) for f in self.values_fields)
            for obj in items
        ]

    def get(self, *args, **kwargs):
        qs = self.filter(**kwargs) if kwargs else self
        items = qs._evaluate_items()
        if not items:
            raise self.model.DoesNotExist(f"{self.model.__name__} matching query does not exist.")
        if len(items) > 1:
            raise self.model.MultipleObjectsReturned(f"Multiple {self.model.__name__} objects returned.")
        projected = qs._project(items)
        return projected[0]

    def first(self):
        projected = self._project(self._evaluate_items())
        return projected[0] if projected else None

    def exists(self):
        return bool(self._evaluate_items())

    def count(self):
        return len(self._evaluate_items())

    def aggregate(self, **kwargs):
        items = self._evaluate_items()
        result = {}
        for key, expr in kwargs.items():
            field_name = getattr(getattr(expr, "source_expressions", [None])[0], "name", "revision_number")
            vals = [getattr(item, field_name) for item in items if getattr(item, field_name, None) is not None]
            result[key] = max(vals) if vals else None
        return result

    def __iter__(self):
        return iter(self._project(self._evaluate_items()))


class _FakeManager:
    def __init__(self, db, model, records_fn, clone_fn=None):
        self.db = db
        self.model = model
        self.records_fn = records_fn
        self.clone_fn = clone_fn or (lambda obj: obj)

    def get_queryset(self):
        return _FakeQuerySet(self)

    def db_manager(self, using):
        return self

    def using(self, alias):
        return self.get_queryset().using(alias)

    def select_related(self, *fields):
        return self.get_queryset().select_related(*fields)

    def prefetch_related(self, *fields):
        return self.get_queryset().prefetch_related(*fields)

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
        self.db.audits.append(values)
        return SimpleNamespace(pk=len(self.db.audits), **values)


class _FakeAssessmentDB:
    """In-memory store simulating TrainingVersion/Assessment/Question locks without SQL."""

    def __init__(self):
        self.connection = _FakeTransactionConnection(self)
        self.training = Training(id=1, code="SAFE-1", catalog_title="Safety")
        self.training._state.adding = False
        self.training._state.db = "default"
        self.version = TrainingVersion(
            id=10,
            training=self.training,
            version_number=1,
            title="Safety Draft",
            status=TrainingVersion.Status.DRAFT,
        )
        self.version._state.adding = False
        self.version._state.db = "default"
        self.modules = {}
        self.assessments = {}
        self.assessment_questions = {}
        self.questions = {}
        self.revisions = {}
        self.options = {}
        self.audits = []
        self.lock_events = []
        self._seq = 100

        m1 = Module(id=21, training_version=self.version, title="Module 1", position=1)
        m1._state.adding = False
        m1._state.db = "default"
        self.modules[m1.pk] = m1
        self.module = m1

        self.users = {}
        User = get_user_model()
        coord = User(id=1, username="coordinator", is_active=True)
        coord._state.adding = False
        coord._state.db = "default"
        self.users[coord.pk] = coord

        self.managers = {
            User: _FakeManager(self, User, lambda: list(self.users.values())),
            TrainingVersion: _FakeManager(self, TrainingVersion, lambda: [self.version]),
            Module: _FakeManager(self, Module, lambda: list(self.modules.values())),
            Assessment: _FakeManager(self, Assessment, lambda: list(self.assessments.values()), self._clone_obj),
            AssessmentQuestion: _FakeManager(
                self, AssessmentQuestion, lambda: list(self.assessment_questions.values()), self._clone_obj
            ),
            Question: _FakeManager(self, Question, lambda: list(self.questions.values()), self._clone_obj),
            QuestionRevision: _FakeManager(self, QuestionRevision, lambda: list(self.revisions.values()), self._clone_obj),
            QuestionOption: _FakeManager(self, QuestionOption, lambda: list(self.options.values()), self._clone_obj),
            AuditLog: _FakeManager(self, AuditLog, lambda: list(self.audits)),
        }

    def _next_id(self):
        self._seq += 1
        return self._seq

    @staticmethod
    def _clone_obj(obj):
        cloned = copy.copy(obj)
        cloned._state = copy.copy(obj._state)
        return cloned

    def take_snapshot(self):
        return (
            {k: self._clone_obj(v) for k, v in self.assessments.items()},
            {k: self._clone_obj(v) for k, v in self.assessment_questions.items()},
            {k: self._clone_obj(v) for k, v in self.questions.items()},
            {k: self._clone_obj(v) for k, v in self.revisions.items()},
            {k: self._clone_obj(v) for k, v in self.options.items()},
            list(self.audits),
        )

    def restore_snapshot(self, snap):
        a, aq, q, qr, qo, aud = snap
        self.assessments = {k: self._clone_obj(v) for k, v in a.items()}
        self.assessment_questions = {k: self._clone_obj(v) for k, v in aq.items()}
        self.questions = {k: self._clone_obj(v) for k, v in q.items()}
        self.revisions = {k: self._clone_obj(v) for k, v in qr.items()}
        self.options = {k: self._clone_obj(v) for k, v in qo.items()}
        self.audits = list(aud)

    def _store_for(self, model):
        return {
            Assessment: self.assessments,
            AssessmentQuestion: self.assessment_questions,
            Question: self.questions,
            QuestionRevision: self.revisions,
            QuestionOption: self.options,
        }[model]

    def add_frozen_bank_question(self, pk_q, pk_rev, *, code, prompt="Wear PPE?", is_active=True):
        q = Question(id=pk_q, code=code, topic="Safety", is_active=is_active, created_by_id=1)
        q._state.adding = False
        q._state.db = "default"
        self.questions[q.pk] = q
        rev = QuestionRevision(
            id=pk_rev,
            question=q,
            revision_number=1,
            question_type=QuestionRevision.QuestionType.SINGLE_CHOICE,
            prompt=prompt,
            explanation="SECRET_EXPLANATION_SENTINEL",
            status=QuestionRevision.Status.FROZEN,
            frozen_at=timezone.now(),
            created_by_id=1,
        )
        rev._state.adding = False
        rev._state.db = "default"
        self.revisions[rev.pk] = rev
        o1 = QuestionOption(id=pk_rev * 10 + 1, question_revision=rev, text="Yes", position=1, is_correct=True)
        o2 = QuestionOption(id=pk_rev * 10 + 2, question_revision=rev, text="No", position=2, is_correct=False)
        for o in (o1, o2):
            o._state.adding = False
            o._state.db = "default"
            self.options[o.pk] = o
        return q, rev

    def activate(self, stack):
        orig_getitem = ConnectionHandler.__getitem__
        stack.enter_context(
            patch.object(
                ConnectionHandler,
                "__getitem__",
                lambda handler, alias: self.connection if alias == "default" else orig_getitem(handler, alias),
            )
        )
        for model, manager in self.managers.items():
            stack.enter_context(patch.object(model, "objects", manager))
            stack.enter_context(patch.object(model._meta, "default_manager", manager))
            stack.enter_context(patch.object(model._meta, "base_manager", manager))
        stack.enter_context(
            patch.object(
                QuestionRevision,
                "options",
                property(lambda rev: self.managers[QuestionOption].filter(question_revision_id=rev.pk)),
            )
        )
        stack.enter_context(
            patch.object(
                Assessment,
                "questions",
                property(lambda a: self.managers[AssessmentQuestion].filter(assessment_id=a.pk).order_by("position", "pk")),
            )
        )
        stack.enter_context(
            patch.object(
                Question,
                "revisions",
                property(lambda q: self.managers[QuestionRevision].filter(question_id=q.pk)),
            )
        )

        def _check_unique(model, instance):
            store = self._store_for(model)
            for other in store.values():
                if other.pk == instance.pk:
                    continue
                if model is Assessment and (
                    other.training_version_id == instance.training_version_id
                    and other.kind == instance.kind
                    and other.sequence == instance.sequence
                ):
                    raise IntegrityError("unique_version_assessment_seq")
                if model is AssessmentQuestion:
                    if other.assessment_id == instance.assessment_id and other.position == instance.position:
                        raise IntegrityError("unique_assessment_question_pos")
                    if other.assessment_id == instance.assessment_id and other.question_revision_id == instance.question_revision_id:
                        raise IntegrityError("unique_assessment_question_rev")
                if model is QuestionOption and (
                    other.question_revision_id == instance.question_revision_id and other.position == instance.position
                ):
                    raise IntegrityError("unique_question_option_order")

        def make_fake_save(model):
            def fake_save(instance, *args, **kwargs):
                instance.lock_parents("default")
                if not instance._state.adding:
                    model.objects.using("default").select_for_update().get(pk=instance.pk)
                instance.clean_fields(exclude=None)
                instance.clean()
                _check_unique(model, instance)
                if instance._state.adding and instance.pk is None:
                    instance.pk = self._next_id()
                instance._state.adding = False
                instance._state.db = "default"
                self._store_for(model)[instance.pk] = self._clone_obj(instance)

            return fake_save

        def make_fake_delete(model):
            def fake_delete(instance, *args, **kwargs):
                instance.lock_parents("default")
                model.objects.using("default").select_for_update().get(pk=instance.pk)
                instance.validate_delete()
                self._store_for(model).pop(instance.pk, None)
                pk = instance.pk
                instance.pk = None
                return 1, {model._meta.label: pk}

            return fake_delete

        for model in (Assessment, AssessmentQuestion, Question, QuestionRevision, QuestionOption):
            stack.enter_context(patch.object(model, "save", autospec=True, side_effect=make_fake_save(model)))
            stack.enter_context(patch.object(model, "delete", autospec=True, side_effect=make_fake_delete(model)))


# ---------------------------------------------------------------------------
# GROUP A — 100% database-free isolated unit tests
# ---------------------------------------------------------------------------

@skipUnless(OFFLINE_ONLY, "Use the isolated module entry point for the database-free group.")
class UnifiedBuilderUnitTests(unittest.TestCase):
    def test_required_quiz_authoring_flags_and_builder_controls(self):
        from assessments.builder_services import _validate_and_parse_all
        from django.template.loader import render_to_string
        from training.builder_views import _normalize_quiz_for_ui

        final = {"title": "Final", "time_limit_minutes": 30, "questions": [_objective_question_payload()]}
        quiz = {"title": "Quiz", "questions": [_objective_question_payload()]}
        _, parsed = _validate_and_parse_all(final, {"default": quiz,
            "required": {**quiz, "is_required": True},
            "optional": {**quiz, "is_required": "false"}}, require_complete=True)
        self.assertFalse(parsed["default"]["is_required"])
        self.assertTrue(parsed["required"]["is_required"])
        self.assertFalse(parsed["optional"]["is_required"])
        with self.assertRaises(AssessmentBuilderError):
            _validate_and_parse_all(final, {"invalid": {**quiz, "is_required": "maybe"}}, require_complete=True)

        for value, expected in ((None, False), (True, True), ("false", False)):
            with self.subTest(value=value):
                state = _normalize_quiz_for_ui({"title": "Quiz", "is_required": value}, 1)
                self.assertEqual(state["is_required"], expected)
                html = render_to_string("training/components/builder_module_card.html", {
                    "module": {"client_key": "module-1", "title": "Module", "lessons": [], "quiz": state},
                })
                checkbox = re.search(r'<input type="checkbox" data-quiz-field="is_required"[^>]*>', html)
                self.assertIsNotNone(checkbox)
                self.assertEqual(" checked" in checkbox.group(), expected)

    """Database-free tests covering parsing, R07 rules, revised final rules, preview scrubbing, and locks."""

    @staticmethod
    def _coordinator():
        user = get_user_model()(id=1, username="coordinator", is_active=True)
        user._state.adding = False
        user._state.db = "default"
        user.has_perm = lambda perm: perm.startswith("assessments.") or perm.startswith("training.")
        return user

    def test_offline_bootstrap_blocks_database_and_external_io(self):
        import MySQLdb
        from MySQLdb import _mysql

        self.assertEqual(settings.DATABASES["default"]["ENGINE"], "django.db.backends.dummy")
        for blocked in (BaseDatabaseWrapper.connect, MySQLdb.connect, _mysql.connect, socket.getaddrinfo, sqlite3.connect):
            with self.assertRaisesRegex(AssertionError, "External I/O"):
                blocked(None)

    def test_parse_builder_request_json_malformed_fallback_and_type_coercion(self):
        valid_json = json.dumps({
            "training": {
                "code": "TR-101",
                "catalog_title": "Forklift Safety",
                "is_active": "false",
                "target_job_role_ids": ["1", 2, "2"],
            },
            "version": {
                "title": "Forklift v1",
                "delivery_type": "DIGITAL",
            },
            "version_lock_token": "tok-123",
            "modules": [
                {
                    "title": "Basics",
                    "lessons": [
                        {
                            "title": "Intro",
                            "content_type": "TEXT",
                            "body": "Read carefully.",
                            "is_required": "false",
                            "minimum_watch_percent": "85.5",
                        }
                    ],
                }
            ],
            "final_assessment": {
                "title": "Final Exam",
                "pass_percentage": "100.00",
                "max_attempts": 3,
                "shuffle_questions": "true",
                "shuffle_options": 1,
                "questions": [_objective_question_payload()],
            },
        })
        parsed, files = parse_builder_request({"builder_payload": valid_json, "version_lock_token": "tok-fallback"})
        self.assertEqual(files, {})
        self.assertFalse(parsed["training"]["is_active"])
        self.assertEqual(parsed["training"]["target_job_role_ids"], [1, 2])
        self.assertEqual(parsed["version_lock_token"], "tok-123")
        self.assertFalse(parsed["modules"][0]["lessons"][0]["is_required"])
        self.assertEqual(parsed["modules"][0]["lessons"][0]["minimum_watch_percent"], "85.50")

        # Malformed JSON must raise BuilderValidationError (ValidationError), never unhandled JSONDecodeError / 500
        for bad_payload in ("{not-valid-json", "[1, 2, 3]", '"just-a-string"'):
            with self.subTest(bad_payload=bad_payload):
                with self.assertRaises(BuilderValidationError):
                    parse_builder_request({"builder_payload": bad_payload})

        # Fallback non-JS POST parsing with QueryDict & uploaded file
        qd = QueryDict(mutable=True)
        qd.update({
            "code": "TR-NONJS",
            "catalog_title": "Non-JS Course",
            "version_title": "Non-JS v1",
            "is_active_present": "1",
            "module_title": "Module One",
            "lesson_title": "Video Lesson",
            "lesson_content_type": "VIDEO",
            "lesson_minimum_watch_percent": "95.00",
            "final_assessment_title": "Non-JS Final",
            "final_max_attempts": "2",
            "final_shuffle_questions": "on",
        })
        qd.setlist("target_job_role_ids", ["4", "7"])
        upload = SimpleUploadedFile("demo.mp4", SYNTHETIC_MP4_HEADER + b"video", content_type="video/mp4")
        fallback, extracted_files = parse_builder_request(qd, {"video_file": upload})
        self.assertIn("video_file", extracted_files)
        self.assertEqual(fallback["training"]["code"], "TR-NONJS")
        self.assertFalse(fallback["training"]["is_active"])
        self.assertEqual(fallback["training"]["target_job_role_ids"], [4, 7])
        self.assertEqual(fallback["modules"][0]["lessons"][0]["video_upload_key"], "video_file")
        self.assertEqual(fallback["final_assessment"]["max_attempts"], 2)
        self.assertTrue(fallback["final_assessment"]["shuffle_questions"])

        # Strict type coercion rejections
        self.assertFalse(parse_bool_value("false"))
        self.assertTrue(parse_bool_value("on"))
        with self.assertRaises(ValueError):
            parse_bool_value("maybe")
        with self.assertRaises(ValueError):
            parse_int_value(True)
        with self.assertRaises(ValueError):
            parse_int_value("3.5")
        with self.assertRaises(ValueError):
            parse_decimal_value("NaN")
        with self.assertRaises(ValueError):
            parse_decimal_value(True)
        with self.assertRaises(BuilderConflictError):
            normalize_builder_payload({
                "version_lock_token": "tok-a",
                "version": {"title": "V1", "version_lock_token": "tok-b"},
            })

    def test_validate_builder_final_rules_and_question_types(self):
        # Draft mode allows None final_assessment, 0 questions, and Behavioral/Descriptive questions
        validate_builder_assessment_payload(None, None, require_complete=False)
        validate_builder_assessment_payload(
            {
                "title": "Draft Final",
                "questions": [
                    {"question_type": "BEHAVIORAL", "prompt": "Observe PPE usage", "points": "2.00", "options": []},
                    {"question_type": "DESCRIPTIVE", "prompt": "", "points": "1.50"},
                ],
            },
            quiz_items_by_key={"m1": {"title": "Draft Quiz", "questions": []}},
            require_complete=False,
        )

        # Complete/publish mode requires final_assessment with >= 1 question
        with self.assertRaises(AssessmentBuilderError) as ctx_none:
            validate_builder_assessment_payload(None, require_complete=True)
        self.assertIn("final_assessment", ctx_none.exception.section_errors)

        with self.assertRaises(AssessmentBuilderError) as ctx_empty:
            validate_builder_assessment_payload({"title": "Final", "time_limit_minutes": 30, "questions": []}, require_complete=True)
        self.assertIn("final_assessment", ctx_empty.exception.section_errors)

        # R07 final assessment max_attempts ceiling 1..3
        for valid_attempts in (1, 2, 3):
            validate_builder_assessment_payload(
                {"title": "Final", "time_limit_minutes": 30, "max_attempts": valid_attempts, "questions": [_objective_question_payload()]},
                require_complete=True,
            )
        for bad_attempts in (0, -1, 4, 99, True, 1.5, "two"):
            with self.subTest(bad_attempts=bad_attempts):
                with self.assertRaises(AssessmentBuilderError) as ctx:
                    validate_builder_assessment_payload(
                        {"title": "Final", "time_limit_minutes": 30, "max_attempts": bad_attempts, "questions": [_objective_question_payload()]},
                        require_complete=False,
                    )
                self.assertIn("final_assessment", ctx.exception.section_errors)

        # Pass percentage bounds and defaults (default 100.00 for final, 80.00 for quiz)
        empty_state = build_empty_builder_state(include_question_bank=False)
        self.assertEqual(Decimal(empty_state["final_assessment"]["pass_percentage"]), R07_FINAL_PASS_PERCENTAGE)
        self.assertEqual(empty_state["final_assessment"]["max_attempts"], R07_MAX_ATTEMPTS)

        for bad_pct in (-1, "100.01", "80.00", "80.123", "NaN", True):
            with self.subTest(bad_pct=bad_pct):
                with self.assertRaises(AssessmentBuilderError):
                    validate_builder_assessment_payload(
                        {"title": "Final", "time_limit_minutes": 30, "pass_percentage": bad_pct, "questions": [_objective_question_payload()]},
                        require_complete=True,
                    )

        # True/False exact labels
        validate_builder_assessment_payload(
            {
                "title": "Final", "time_limit_minutes": 30,
                "questions": [
                    _objective_question_payload(
                        question_type="TRUE_FALSE",
                        options=[{"text": " true ", "is_correct": True}, {"text": "False", "is_correct": False}],
                    )
                ],
            },
            require_complete=True,
        )
        for bad_tf in (
            [{"text": "Yes", "is_correct": True}, {"text": "No", "is_correct": False}],
            [{"text": "True", "is_correct": True}, {"text": "False", "is_correct": False}, {"text": "Maybe", "is_correct": False}],
        ):
            with self.subTest(bad_tf=bad_tf):
                with self.assertRaises(AssessmentBuilderError):
                    validate_builder_assessment_payload(
                        {"title": "Final", "time_limit_minutes": 30, "questions": [_objective_question_payload(question_type="TRUE_FALSE", options=bad_tf)]},
                        require_complete=True,
                    )

        # Placeholder prompt rejection & option correctness count
        for bad_prompt in ("", "   ", "Draft question", "draft   question"):
            with self.subTest(bad_prompt=bad_prompt):
                with self.assertRaises(AssessmentBuilderError):
                    validate_builder_assessment_payload(
                        {"title": "Final", "time_limit_minutes": 30, "questions": [_objective_question_payload(prompt=bad_prompt)]},
                        require_complete=True,
                    )
        for bad_opts in (
            [{"text": "Only one", "is_correct": True}],
            [{"text": "A", "is_correct": False}, {"text": "B", "is_correct": False}],
            [{"text": "A", "is_correct": True}, {"text": "B", "is_correct": True}],
            [{"text": "", "is_correct": True}, {"text": "B", "is_correct": False}],
        ):
            with self.subTest(bad_opts=bad_opts):
                with self.assertRaises(AssessmentBuilderError):
                    validate_builder_assessment_payload(
                        {"title": "Final", "time_limit_minutes": 30, "questions": [_objective_question_payload(options=bad_opts)]},
                        require_complete=True,
                    )

        self.assertTrue(empty_state["final_assessment"]["shuffle_questions"])
        self.assertTrue(empty_state["final_assessment"]["shuffle_options"])

        objective = _objective_question_payload(question_type="MULTIPLE_CHOICE", options=[
            {"text": "A", "is_correct": True}, {"text": "B", "is_correct": True},
            {"text": "C", "is_correct": False},
        ])
        behavioral = {"question_type": "BEHAVIORAL", "prompt": "How should the team respond?"}
        descriptive = {
            "question_type": "DESCRIPTIVE", "prompt": "Explain the lockout process.",
            "points": "5.00", "evaluation_criteria": "Describe verification before lockout.",
            "minimum_passing_points": "4.00",
        }
        final_payload = {"title": "Final", "time_limit_minutes": 30, "questions": [objective, behavioral, descriptive]}
        validate_builder_assessment_payload(final_payload, require_complete=True)
        invalid_cases = (
            ({**final_payload, "time_limit_minutes": None}, "duration"),
            ({**final_payload, "questions": [behavioral, descriptive]}, "objective question"),
            ({**final_payload, "questions": [objective, {**descriptive, "evaluation_criteria": ""}]}, "evaluation criteria"),
            ({**final_payload, "questions": [{
                **objective, "options": [{"text": "A", "is_correct": True}, {"text": "B", "is_correct": True}],
            }]}, "incorrect option"),
            ({**final_payload, "questions": [objective, {**behavioral, "options": objective["options"]}]}, "cannot have answer options"),
        )
        for payload, expected_message in invalid_cases:
            with self.subTest(expected_message=expected_message):
                with self.assertRaisesRegex(AssessmentBuilderError, expected_message):
                    validate_builder_assessment_payload(payload, require_complete=True)
        with self.assertRaisesRegex(AssessmentBuilderError, "Module quizzes support"):
            validate_builder_assessment_payload(
                final_payload, quiz_items_by_key={"m": {"title": "Quiz", "questions": [behavioral]}},
                require_complete=True,
            )

        # Quiz section key error attribution and >3 attempts allowed for quizzes
        validate_builder_assessment_payload(
            {"title": "Final", "time_limit_minutes": 30, "questions": [_objective_question_payload()]},
            quiz_items_by_key={"mod-1": {"title": "Quiz 1", "max_attempts": 5, "questions": [_objective_question_payload()]}},
            require_complete=True,
        )
        with self.assertRaises(AssessmentBuilderError) as quiz_ctx:
            validate_builder_assessment_payload(
                {"title": "Final", "time_limit_minutes": 30, "questions": [_objective_question_payload()]},
                quiz_items_by_key={"mod-9": {"title": "Bad Quiz", "questions": []}},
                require_complete=True,
            )
        self.assertIn("quiz_mod-9", quiz_ctx.exception.section_errors)

    def test_course_preview_renders_serialized_quiz_and_final_question_points(self):
        from django.template.loader import render_to_string
        from django.utils.translation import override

        training = SimpleNamespace(pk=1, catalog_title="Safety")
        version = TrainingVersion(pk=2, version_number=1, title="Safety v1")
        quiz_question = {"position": 1, "question_type": "SINGLE_CHOICE", "points": "1.00"}
        final_question = {"position": 1, "question_type": "DESCRIPTIVE", "points": "2.50"}
        with override("en"):
            html = render_to_string("training/course_preview.html", {
                "training": training, "version": version, "preview_mode": "learner",
                "lesson_count": 0, "modules": [{
                    "title": "Practice", "lessons": [],
                    "quiz": {"title": "Quiz", "questions": [quiz_question]},
                }],
                "final_assessment": {"title": "Final", "questions": [final_question]},
            })
        self.assertIn("1.00 pt<", html)
        self.assertIn("2.50 pts<", html)

    def test_scrub_assessment_for_learner_preview_strips_answers_and_deep_copies(self):
        original = {
            "final_assessment": {
                "id": 10,
                "title": "Final Exam",
                "questions": [
                    {
                        "id": 20,
                        "prompt": "Wear PPE?",
                        "explanation": "SECRET_EXPLANATION_SENTINEL",
                        "correct_option_id": 99,
                        "evaluation_criteria": "SECRET_RUBRIC_SENTINEL",
                        "minimum_passing_points": "3.00",
                        "options": [
                            {"id": 99, "text": "Yes", "is_correct": True},
                            {"id": 100, "text": "No", "is_correct": False},
                        ],
                    }
                ],
            },
            "quizzes_by_module_id": {
                5: {
                    "id": 11,
                    "title": "Module Quiz",
                    "questions": [
                        {
                            "id": 21,
                            "prompt": "Check valve?",
                            "explanation": "",
                            "options": [
                                {"id": 101, "text": "True", "is_correct": True},
                                {"id": 102, "text": "False", "is_correct": False},
                            ],
                        }
                    ],
                }
            },
        }
        snapshot = copy.deepcopy(original)

        scrubbed_dict = scrub_assessment_for_learner_preview(original)
        scrubbed_single = scrub_assessment_for_learner_preview(original["final_assessment"])
        scrubbed_list = scrub_assessment_for_learner_preview([original["final_assessment"]])

        # Original structure must never be mutated
        self.assertEqual(original, snapshot)

        for candidate in (scrubbed_dict["final_assessment"], scrubbed_dict["quizzes_by_module_id"][5], scrubbed_single, scrubbed_list[0]):
            dumped = json.dumps(candidate)
            self.assertNotIn("is_correct", dumped)
            self.assertNotIn("explanation", dumped)
            self.assertNotIn("correct_option_id", dumped)
            self.assertNotIn("SECRET_EXPLANATION_SENTINEL", dumped)
            self.assertNotIn("evaluation_criteria", dumped)
            self.assertNotIn("minimum_passing_points", dumped)
            self.assertNotIn("SECRET_RUBRIC_SENTINEL", dumped)
            self.assertEqual(len(candidate["questions"][0]["options"]), 2)

    def test_lock_order_sorting_and_delivery_type_and_frozen_revision_rules(self):
        # 1. Delivery type boundaries on TrainingVersion.clean() (no DB required)
        training = Training(id=1, code="T1", catalog_title="Course", created_by_id=1)
        for delivery_type in (TrainingVersion.DeliveryType.PHYSICAL, TrainingVersion.DeliveryType.HYBRID):
            with self.subTest(delivery_type=delivery_type):
                draft_ver = TrainingVersion(
                    id=50,
                    training=training,
                    version_number=1,
                    title="Workshop",
                    delivery_type=delivery_type,
                    status=TrainingVersion.Status.DRAFT,
                )
                with patch.object(TrainingVersion, "original", return_value=None):
                    draft_ver.clean()  # Draft is allowed

                pub_ver = TrainingVersion(
                    id=50,
                    training=training,
                    version_number=1,
                    title="Workshop",
                    delivery_type=delivery_type,
                    status=TrainingVersion.Status.PUBLISHED,
                )
                with patch.object(TrainingVersion, "original", return_value=None):
                    with self.assertRaisesRegex(ValidationError, "Enter physical training instructions"):
                        pub_ver.clean()

        # Written question revisions can be frozen, but must contain no options.
        for question_type in WRITTEN_QUESTION_TYPES:
            rev = QuestionRevision(id=9, question_id=3, revision_number=1, question_type=question_type, prompt="Observe")
            rev.status = QuestionRevision.Status.FROZEN
            with patch.object(QuestionRevision, "original", return_value=None), patch.object(
                QuestionRevision, "options",
            ) as options:
                options.all.return_value = []
                rev.clean()
                options.all.return_value = [QuestionOption(text="Invalid option", is_correct=True)]
                with self.assertRaisesRegex(ValidationError, "cannot contain answer options"):
                    rev.clean()

        # 3. Canonical lock order & immutable FROZEN fork in sync_version_assessments_locked
        db = _FakeAssessmentDB()
        with ExitStack() as stack:
            db.activate(stack)
            # Add bank questions in reverse PK order in payload to prove ascending PK lock sorting!
            _, rev_high = db.add_frozen_bank_question(90, 900, code="Q-HIGH", prompt="High PK prompt")
            _, rev_low = db.add_frozen_bank_question(30, 300, code="Q-LOW", prompt="Low PK prompt")

            # Seed an existing assessment + item on rev_high so Assessment & AssessmentQuestion locks fire first
            existing_final = Assessment(
                id=50,
                training_version=db.version,
                kind=Assessment.Kind.FINAL,
                title="Final",
                sequence=1,
                pass_percentage=Decimal("100.00"),
                max_attempts=3,
                is_required=True,
            )
            existing_final._state.adding = False
            existing_final._state.db = "default"
            db.assessments[existing_final.pk] = existing_final

            existing_item = AssessmentQuestion(
                id=60,
                assessment=existing_final,
                question_revision=rev_high,
                position=1,
                points=Decimal("1.00"),
            )
            existing_item._state.adding = False
            existing_item._state.db = "default"
            db.assessment_questions[existing_item.pk] = existing_item

            actor = self._coordinator()
            from django.db import transaction

            with transaction.atomic(using="default"):
                sync_version_assessments_locked(
                    actor,
                    db.version,
                    {"0": db.module},
                    {
                        "id": existing_final.pk,
                        "title": "Final",
                        "pass_percentage": "100.00",
                        "max_attempts": 3,
                        "questions": [
                            # Edit rev_high -> must fork new DRAFT rev instead of mutating FROZEN rev_high!
                            _objective_question_payload(
                                question_revision_id=rev_high.pk,
                                prompt="Edited High PK prompt",
                                explanation="SECRET_EXPLANATION_SENTINEL",
                                options=[
                                    {"text": "SECRET_OPTION_TEXT_SENTINEL", "is_correct": True},
                                    {"text": "Wrong", "is_correct": False},
                                ],
                            ),
                            # Reuse rev_low unchanged via bank picker (matching builder.js serialized payload)
                            {
                                "question_revision_id": rev_low.pk,
                                "use_bank_revision": True,
                                "question_type": "SINGLE_CHOICE",
                                "prompt": "Low PK prompt",
                                "explanation": "",
                                "points": "2.00",
                                "options": [],
                            },
                            # Inline new question (auto-generates Q-{version_id}-... code)
                            _objective_question_payload(prompt="SECRET_PROMPT_SENTINEL"),
                        ],
                    },
                    require_complete=False,
                    using="default",
                )

            # Verify canonical lock acquisition sequence:
            # Assessment -> AssessmentQuestion -> Question (sorted ascending [30, 90]) ->
            # QuestionRevision (sorted ascending [300, 900]) -> QuestionOption (sorted ascending)
            lock_sequence = [entry for entry in db.lock_events]
            models_locked = [name for name, _ in lock_sequence]
            self.assertEqual(
                models_locked[:5],
                ["Assessment", "AssessmentQuestion", "Question", "QuestionRevision", "QuestionOption"],
            )
            self.assertEqual(lock_sequence[2], ("Question", [30, 90]))
            self.assertEqual(lock_sequence[3], ("QuestionRevision", [300, 900]))
            self.assertEqual(lock_sequence[4][1], sorted(lock_sequence[4][1]))

            # Original FROZEN rev_high must remain untouched!
            self.assertEqual(db.revisions[rev_high.pk].status, QuestionRevision.Status.FROZEN)
            self.assertEqual(db.revisions[rev_high.pk].prompt, "High PK prompt")

            # A new DRAFT rev 2 was created for Question 90, while Question 30 kept rev_low
            q90_revs = sorted(
                (r for r in db.revisions.values() if r.question_id == 90),
                key=lambda r: r.revision_number,
            )
            self.assertEqual([r.revision_number for r in q90_revs], [1, 2])
            self.assertEqual(q90_revs[1].status, QuestionRevision.Status.DRAFT)
            self.assertEqual(q90_revs[1].prompt, "Edited High PK prompt")
            q30_revs = [r for r in db.revisions.values() if r.question_id == 30]
            self.assertEqual([r.revision_number for r in q30_revs], [1])
            self.assertEqual(q30_revs[0].status, QuestionRevision.Status.FROZEN)

            # Auto-generated Question code <= 40 chars
            new_questions = [q for q in db.questions.values() if q.pk not in (30, 90)]
            self.assertEqual(len(new_questions), 1)
            self.assertTrue(new_questions[0].code.startswith(f"Q-{db.version.pk}-"))
            self.assertLessEqual(len(new_questions[0].code), 40)

            # Picker returns objective active frozen items WITHOUT any is_correct
            picker_items = build_question_bank_picker_items()
            self.assertEqual([item["revision_id"] for item in picker_items], [rev_high.pk, rev_low.pk])
            for item in picker_items:
                self.assertNotIn("is_correct", item)
                self.assertNotIn("options", item)

            # Audit log scrubbing check
            _assert_audit_logs_scrubbed(self, db.audits)

            # Permission check: missing assessments.change_assessmentquestion raises PermissionDenied
            restricted_actor = get_user_model()(id=2, username="limited", is_active=True)
            restricted_actor._state.adding = False
            restricted_actor._state.db = "default"
            restricted_actor.has_perm = lambda perm: False
            with self.assertRaises(PermissionDenied):
                with transaction.atomic(using="default"):
                    sync_version_assessments_locked(
                        restricted_actor,
                        db.version,
                        {"0": db.module},
                        {"id": existing_final.pk, "title": "Changed", "questions": []},
                        require_complete=False,
                        using="default",
                    )

            # Freeze draft revisions in-memory with mocked require_lifecycle_permission
            db.lock_events.clear()
            with patch("assessments.builder_services.require_lifecycle_permission", return_value=actor):
                with transaction.atomic(using="default"):
                    frozen_count = freeze_version_draft_revisions(actor, db.version, using="default")
                    self.assertEqual(frozen_count, 2)
                    # Calling again is idempotent (0 frozen)
                    self.assertEqual(freeze_version_draft_revisions(actor, db.version, using="default"), 0)

    def test_clone_serialize_and_two_phase_reordering_without_database(self):
        db = _FakeAssessmentDB()
        m2 = Module(id=22, training_version=db.version, title="Module 2", position=2)
        m2._state.adding = False
        m2._state.db = "default"
        db.modules[m2.pk] = m2

        target_ver = TrainingVersion(
            id=11,
            training=db.training,
            version_number=2,
            title="Cloned Draft",
            status=TrainingVersion.Status.DRAFT,
        )
        target_ver._state.adding = False
        target_ver._state.db = "default"
        target_m1 = Module(id=23, training_version=target_ver, title="Module 1", position=1)
        target_m2 = Module(id=24, training_version=target_ver, title="Module 2", position=2)
        for mod in (target_m1, target_m2):
            mod._state.adding = False
            mod._state.db = "default"
            db.modules[mod.pk] = mod

        orig_ver_records = db.managers[TrainingVersion].records_fn
        db.managers[TrainingVersion].records_fn = lambda: [db.version, target_ver]

        with ExitStack() as stack:
            db.activate(stack)
            actor = self._coordinator()
            from django.db import transaction

            with transaction.atomic(using="default"):
                sync_version_assessments_locked(
                    actor,
                    db.version,
                    {"0": db.module, "1": m2},
                    {
                        "title": "Final",
                        "questions": [
                            _objective_question_payload(
                                prompt="Q1?",
                                options=[
                                    {"text": "Opt A", "is_correct": True},
                                    {"text": "Opt B", "is_correct": False},
                                ],
                            ),
                            _objective_question_payload(prompt="Q2?"),
                        ],
                    },
                    quiz_payloads_by_key={
                        "0": {"title": "Quiz 1", "is_required": True, "questions": [_objective_question_payload(prompt="Quiz1 Q?")]},
                        "1": {"title": "Quiz 2", "questions": [_objective_question_payload(prompt="Quiz2 Q?")]},
                    },
                    using="default",
                )

            serialized = serialize_version_assessments_for_builder(db.version)
            self.assertEqual(serialized["final_assessment"]["title"], "Final")
            self.assertEqual(set(serialized["quizzes_by_module_id"].keys()), {db.module.pk, m2.pk})
            self.assertTrue(serialized["quizzes_by_module_id"][db.module.pk]["is_required"])
            self.assertFalse(serialized["quizzes_by_module_id"][m2.pk]["is_required"])

            # Swap module positions, quiz sequences, final question positions, and option positions
            db.module.position = 2
            m2.position = 1
            q1, q2 = serialized["final_assessment"]["questions"]
            q1_swapped = {**q1, "options": [q1["options"][1], q1["options"][0]]}
            with transaction.atomic(using="default"):
                sync_version_assessments_locked(
                    actor,
                    db.version,
                    {"0": m2, "1": db.module},
                    {
                        **serialized["final_assessment"],
                        "questions": [q2, q1_swapped],
                    },
                    quiz_payloads_by_key={
                        "0": serialized["quizzes_by_module_id"][m2.pk],
                        "1": {key: value for key, value in serialized["quizzes_by_module_id"][db.module.pk].items()
                              if key != "is_required"},
                    },
                    using="default",
                )

            swapped = serialize_version_assessments_for_builder(db.version)
            self.assertEqual([q["prompt"] for q in swapped["final_assessment"]["questions"]], ["Q2?", "Q1?"])
            self.assertEqual([o["text"] for o in swapped["final_assessment"]["questions"][1]["options"]], ["Opt B", "Opt A"])
            self.assertEqual(swapped["quizzes_by_module_id"][m2.pk]["sequence"], 1)
            self.assertTrue(swapped["quizzes_by_module_id"][db.module.pk]["is_required"])
            self.assertFalse(swapped["quizzes_by_module_id"][m2.pk]["is_required"])
            self.assertEqual(swapped["quizzes_by_module_id"][db.module.pk]["sequence"], 2)

            # Clone assessments from db.version to target_ver
            with transaction.atomic(using="default"):
                assessment_ids, item_ids = clone_version_assessments(
                    actor,
                    db.version,
                    target_ver,
                    {db.module.pk: target_m1, m2.pk: target_m2},
                    using="default",
                )
            self.assertEqual(len(assessment_ids), 3)
            self.assertEqual(len(item_ids), len(db.assessment_questions) // 2)
            self.assertTrue(set(assessment_ids).isdisjoint(assessment_ids.values()))
            self.assertTrue(set(item_ids).isdisjoint(item_ids.values()))
            cloned_serialized = serialize_version_assessments_for_builder(target_ver)
            self.assertEqual(cloned_serialized["final_assessment"]["title"], "Final")
            self.assertEqual(set(cloned_serialized["quizzes_by_module_id"].keys()), {target_m1.pk, target_m2.pk})
            self.assertTrue(cloned_serialized["quizzes_by_module_id"][target_m1.pk]["is_required"])
            self.assertFalse(cloned_serialized["quizzes_by_module_id"][target_m2.pk]["is_required"])
            _assert_audit_logs_scrubbed(self, db.audits)
        db.managers[TrainingVersion].records_fn = orig_ver_records

    def test_template_and_static_asset_integrity(self):
        css_path = REPO_ROOT / "training" / "static" / "training" / "builder.css"
        js_path = REPO_ROOT / "training" / "static" / "training" / "builder.js"
        builder_tpl = REPO_ROOT / "templates" / "training" / "course_builder.html"
        preview_tpl = REPO_ROOT / "templates" / "training" / "course_preview.html"

        self.assertTrue(css_path.exists(), "builder.css should exist")
        self.assertTrue(css_path.read_text(encoding="utf-8").strip())

        missing = [p.name for p in (js_path, builder_tpl, preview_tpl) if not p.exists()]
        if missing:
            self.skipTest(f"Builder template/static assets not yet wired: {', '.join(missing)}")

        js_src = js_path.read_text(encoding="utf-8")
        self.assertTrue(js_src.strip())
        self.assertNotIn("eval(", js_src)

        builder_html = builder_tpl.read_text(encoding="utf-8")
        self.assertIn("csrf_token", builder_html)
        self.assertIn("builder.js", builder_html)
        self.assertIn("builder.css", builder_html)

        preview_html = preview_tpl.read_text(encoding="utf-8")
        # Track {% if ... %}/{% elif ... %}/{% else %}/{% endif %} stack to verify every
        # occurrence of is_correct or .explanation sits inside an explicit author-mode guard.
        tag_iter = list(re.finditer(r"\{%\s*(if|elif|else|endif)\b(.*?)%\}", preview_html, flags=re.DOTALL))
        for sensitive_pattern in (
            r"\bis_correct\b", r"\.\s*explanation\b",
            r"\bq\.evaluation_criteria\b", r"\bq\.minimum_passing_points\b",
        ):
            for match in re.finditer(sensitive_pattern, preview_html):
                pos = match.start()
                if_stack = []
                for tag in tag_iter:
                    if tag.start() >= pos:
                        break
                    kind, expr = tag.group(1), tag.group(2).strip()
                    if kind == "if":
                        if_stack.append(expr)
                    elif kind == "elif" and if_stack:
                        if_stack[-1] = expr
                    elif kind == "else" and if_stack:
                        if_stack[-1] = f"NOT({if_stack[-1]})"
                    elif kind == "endif" and if_stack:
                        if_stack.pop()
                self.assertTrue(
                    any("is_author_preview" in cond or "'author'" in cond or '"author"' in cond for cond in if_stack),
                    f"Preview template renders '{match.group(0)}' outside an explicit author-mode guard (stack={if_stack}).",
                )


# ---------------------------------------------------------------------------
# GROUP B — Database-backed Django/MySQL regression & security suite
# ---------------------------------------------------------------------------

def _grant_role(user, group_name):
    Group.objects.get(name=group_name).user_set.add(user)


@skipIf(OFFLINE_ONLY, "Requires a configured Django database.")
class UnifiedBuilderWorkflowDBTests(CurriculumTestCase):
    """End-to-end MySQL/Django persistence, media rollback, cloning, and boundary tests."""

    databases = set() if OFFLINE_ONLY else {"default"}

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.coordinator = get_user_model().objects.create_user(
            username="builder-coordinator",
            password="test-only-password",
        )
        _grant_role(cls.coordinator, "Training Coordinator")
        _grant_role(cls.employee_user, "Employee")
        cls.role_extra = JobRole.objects.create(code="SUP", name="Floor Supervisor")

    def setUp(self):
        super().setUp()
        self.media_dir = tempfile.TemporaryDirectory(prefix="unified-builder-db-")
        self.addCleanup(self.media_dir.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=self.media_dir.name))
        self.probe_mock = self.enterContext(
            patch("training.video_uploads._probe_video_duration", return_value=Decimal("44.400123"))
        )

    def _media_files(self):
        root = Path(self.media_dir.name)
        return [path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()]

    def test_create_save_incomplete_draft_reopen_update_and_publish_atomically(self):
        draft_payload = {
            "training": {
                "code": "FORK-100",
                "catalog_title": "Forklift Operations",
                "description": "Catalog desc",
                "category": "Warehouse",
                "is_active": True,
                "target_job_role_ids": [self.role.pk, self.role_extra.pk],
            },
            "version": {
                "title": "Forklift v1",
                "description": "Version desc",
                "learning_objectives": "Operate safely",
                "change_summary": "Initial release",
                "delivery_type": TrainingVersion.DeliveryType.DIGITAL,
            },
            "modules": [
                {
                    "title": "Module 1",
                    "description": "Intro",
                    "lessons": [
                        {
                            "title": "Safety Checklist",
                            "content_type": Lesson.ContentType.TEXT,
                            "body": "Inspect brakes and horn before driving.",
                            "is_required": True,
                        }
                    ],
                    "quiz": {
                        "title": "Module 1 Draft Quiz",
                        "questions": [
                            {"question_type": "SINGLE_CHOICE", "prompt": "Demonstrate pre-check", "points": "2.00"}
                        ],
                    },
                }
            ],
            "final_assessment": None,
        }

        version = save_builder_draft(self.coordinator, draft_payload)
        self.assertEqual(version.status, TrainingVersion.Status.DRAFT)
        self.assertEqual(version.training.category, "Warehouse")
        self.assertEqual(list(version.training.target_job_roles.order_by("pk").values_list("pk", flat=True)), [self.role.pk, self.role_extra.pk])

        # Reopen draft and update modules/lessons/questions to complete publish-ready state
        state = load_builder_state(version)
        self.assertEqual(state["version"]["id"], version.pk)
        self.assertTrue(state["version"]["is_editable"])
        self.assertIsNone(state["final_assessment"])
        mod = state["modules"][0]
        lesson = mod["lessons"][0]
        self.assertFalse(mod["quiz"]["is_required"])
        self.assertFalse(version.assessments.get(kind=Assessment.Kind.QUIZ).is_required)

        publish_payload = {
            "training": state["training"],
            "version": state["version"],
            "version_lock_token": state["version_lock_token"],
            "modules": [
                {
                    "id": mod["id"],
                    "title": "Module 1 Updated",
                    "description": mod["description"],
                    "lessons": [
                        {
                            "id": lesson["id"],
                            "title": "Safety Checklist Updated",
                            "content_type": Lesson.ContentType.TEXT,
                            "body": "Inspect brakes, horn, and lights.",
                            "is_required": True,
                        }
                    ],
                    "quiz": {
                        "id": mod["quiz"]["id"],
                        "title": "Module 1 Quiz",
                        "pass_percentage": "80.00",
                        "max_attempts": 3,
                        "is_required": True,
                        "questions": [
                            _objective_question_payload(
                                id=mod["quiz"]["questions"][0]["id"],
                                question_revision_id=mod["quiz"]["questions"][0]["question_revision_id"],
                                prompt="SECRET_PROMPT_SENTINEL check horn?",
                                explanation="SECRET_EXPLANATION_SENTINEL",
                                options=[
                                    {"text": "SECRET_OPTION_TEXT_SENTINEL", "is_correct": True},
                                    {"text": "Ignore", "is_correct": False},
                                ],
                            )
                        ],
                    },
                }
            ],
            "final_assessment": {
                "title": "Forklift Final",
                "time_limit_minutes": 30,
                "shuffle_questions": True,
                "shuffle_options": True,
                "questions": [
                    _objective_question_payload(
                        question_type="TRUE_FALSE",
                        prompt="Always buckle seatbelt?",
                        options=[
                            {"text": "True", "is_correct": True},
                            {"text": "False", "is_correct": False},
                        ],
                    )
                ],
            },
        }

        published = publish_builder_version(
            self.coordinator, publish_payload, version_id=version.pk,
            publication_revision=builder_publication_revision(version),
        )
        published.refresh_from_db()
        self.assertEqual(published.status, TrainingVersion.Status.PUBLISHED)
        self.assertIsNotNone(published.published_at)
        self.assertEqual(published.published_by_id, self.coordinator.pk)

        final_assessment = published.assessments.get(kind=Assessment.Kind.FINAL)
        self.assertEqual(final_assessment.pass_percentage, R07_FINAL_PASS_PERCENTAGE)
        self.assertEqual(final_assessment.max_attempts, R07_MAX_ATTEMPTS)
        self.assertTrue(final_assessment.is_required)
        self.assertTrue(final_assessment.shuffle_questions)
        self.assertTrue(final_assessment.shuffle_options)
        self.assertTrue(published.assessments.get(kind=Assessment.Kind.QUIZ).is_required)
        self.assertTrue(load_builder_state(published)["modules"][0]["quiz"]["is_required"])

        revs = QuestionRevision.objects.filter(assessment_questions__assessment__training_version=published)
        self.assertEqual(revs.count(), 2)
        self.assertTrue(all(rev.status == QuestionRevision.Status.FROZEN and rev.frozen_at is not None for rev in revs))

        _assert_audit_logs_scrubbed(self, list(AuditLog.objects.all()))

    def test_video_upload_rollback_on_final_question_error_cleans_up_media(self):
        video_bytes = SYNTHETIC_MP4_HEADER + b"builder-video-rollback"
        upload = SimpleUploadedFile("training_clip.mp4", video_bytes, content_type="video/mp4")

        # A written-only exam is invalid and must leave both the database and media unchanged.
        bad_publish_payload = {
            "training": {"code": "VID-ROLLBACK", "catalog_title": "Video Rollback Test", "is_active": True},
            "version": {"title": "v1", "delivery_type": TrainingVersion.DeliveryType.DIGITAL},
            "modules": [
                {
                    "title": "Video Module",
                    "lessons": [
                        {
                            "title": "Watch Video",
                            "content_type": Lesson.ContentType.VIDEO,
                            "video_upload_key": "video_0_0",
                            "minimum_watch_percent": "90.00",
                        }
                    ],
                }
            ],
            "final_assessment": {
                "title": "Final",
                "time_limit_minutes": 30,
                "questions": [
                    {"question_type": "BEHAVIORAL", "prompt": "Observation only", "points": "1.00"}
                ],
            },
        }
        with self.assertRaises(BuilderValidationError):
            publish_builder_version(self.coordinator, bad_publish_payload, uploaded_files={"video_0_0": upload})

        self.assertFalse(Training.objects.filter(code="VID-ROLLBACK").exists())
        self.assertEqual(self._media_files(), [])

        # Also verify mid-transaction AssessmentBuilderError AFTER OwnedVideoUpload.save() cleans up disk file!
        upload2 = SimpleUploadedFile("training_clip_2.mp4", video_bytes, content_type="video/mp4")
        draft_with_bad_bank_ref = {
            "training": {"code": "VID-ROLLBACK-2", "catalog_title": "Video Rollback 2", "is_active": True},
            "version": {"title": "v1", "delivery_type": TrainingVersion.DeliveryType.DIGITAL},
            "modules": [
                {
                    "title": "Video Module",
                    "lessons": [
                        {
                            "title": "Watch Video",
                            "content_type": Lesson.ContentType.VIDEO,
                            "video_upload_key": "video_0_0",
                            "minimum_watch_percent": "90.00",
                        }
                    ],
                }
            ],
            "final_assessment": {
                "title": "Final",
                "questions": [
                    {"question_revision_id": 999_999_999, "use_bank_revision": True, "points": "1.00"}
                ],
            },
        }
        with self.assertRaises(BuilderValidationError):
            save_builder_draft(self.coordinator, draft_with_bad_bank_ref, uploaded_files={"video_0_0": upload2})

        self.assertFalse(Training.objects.filter(code="VID-ROLLBACK-2").exists())
        self.assertEqual(self._media_files(), [])
        self.assertFalse(VideoAssetDuration.objects.exists())

        draft_with_bad_bank_ref["final_assessment"] = None
        upload3 = SimpleUploadedFile("training_clip_3.mp4", video_bytes, content_type="video/mp4")
        draft = save_builder_draft(self.coordinator, draft_with_bad_bank_ref, uploaded_files={"video_0_0": upload3})
        lesson = Lesson.objects.get(module__training_version=draft)
        self.assertEqual(lesson.video_duration_seconds, 45)
        self.assertEqual(lesson.playback_duration_seconds, Decimal("44.400"))
        self.assertEqual(VideoAssetDuration.objects.get().duration_ms, 44400)

    def test_clone_published_version_reuses_draft_keeps_assignment_pinned_and_forks_frozen_question(self):
        # CurriculumTestCase provides published self.version (v1), self.assignment pinned to v1, and frozen self.revision.
        # Populate the source lesson video under this test's isolated MEDIA_ROOT so clone validation can read it.
        video_path = Path(self.media_dir.name) / self.video_lesson.video_file.name
        video_path.parent.mkdir(parents=True, exist_ok=True)
        video_path.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom")
        v2, created = clone_published_version_to_draft(self.coordinator, self.version.pk)
        self.assertTrue(created)
        self.assertEqual(v2.version_number, 2)
        self.assertEqual(v2.status, TrainingVersion.Status.DRAFT)

        # Calling again opens the existing active draft without creating v3
        v2_again, created_again = clone_published_version_to_draft(self.coordinator, self.version.pk)
        self.assertFalse(created_again)
        self.assertEqual(v2_again.pk, v2.pk)

        resolved = resolve_training_builder_target(self.training)
        self.assertEqual(resolved["draft_version"].pk, v2.pk)
        self.assertEqual(resolved["latest_published_version"].pk, self.version.pk)

        # Existing assignment stays pinned to v1 and v1 stays PUBLISHED
        self.assignment.refresh_from_db()
        self.version.refresh_from_db()
        self.assertEqual(self.assignment.training_version_id, self.version.pk)
        self.assertEqual(self.version.status, TrainingVersion.Status.PUBLISHED)

        # Edit cloned question in v2 -> creates rev 2 DRAFT, leaving rev 1 FROZEN untouched!
        state = load_builder_state(v2)
        final_q = state["final_assessment"]["questions"][0]
        self.assertEqual(final_q["question_revision_id"], self.revision.pk)

        updated_payload = {
            "training": state["training"],
            "version": state["version"],
            "version_lock_token": state["version_lock_token"],
            "modules": state["modules"],
            "final_assessment": {
                **state["final_assessment"],
                "questions": [
                    {
                        **final_q,
                        "prompt": "Wear PPE and hard hat?",
                        "options": [
                            {"text": "Always", "is_correct": True},
                            {"text": "Never", "is_correct": False},
                        ],
                    }
                ],
            },
        }
        save_builder_draft(self.coordinator, updated_payload, version_id=v2.pk)

        self.revision.refresh_from_db()
        self.assertEqual(self.revision.status, QuestionRevision.Status.FROZEN)
        self.assertEqual(self.revision.prompt, "Wear PPE?")
        self.assertEqual(list(self.revision.options.order_by("position").values_list("text", flat=True)), ["Yes", "No"])

        # v1 still points to rev 1; v2's final assessment now points to rev 2 DRAFT
        self.assertEqual(self.final.questions.get().question_revision_id, self.revision.pk)
        v2_final_item = v2.assessments.get(kind=Assessment.Kind.FINAL).questions.get()
        self.assertNotEqual(v2_final_item.question_revision_id, self.revision.pk)
        self.assertEqual(v2_final_item.question_revision.question_id, self.question.pk)
        self.assertEqual(v2_final_item.question_revision.revision_number, 2)
        self.assertEqual(v2_final_item.question_revision.status, QuestionRevision.Status.DRAFT)
        self.assertEqual(v2_final_item.question_revision.prompt, "Wear PPE and hard hat?")

    def test_optimistic_concurrency_version_lock_token_conflict(self):
        v = save_builder_draft(
            self.coordinator,
            {
                "training": {"code": "CONC-1", "catalog_title": "Concurrency Course", "is_active": True},
                "version": {"title": "v1", "delivery_type": TrainingVersion.DeliveryType.DIGITAL},
                "modules": [{"title": "M1", "lessons": [{"title": "L1", "content_type": "TEXT", "body": "Body"}]}],
            },
        )
        state = load_builder_state(v)
        stale_token = state["version_lock_token"]
        reviewed = builder_publication_revision(v)

        # Simulate concurrent author update advancing updated_at
        with patch("django.utils.timezone.now", return_value=timezone.now() + timezone.timedelta(seconds=5)):
            save_builder_draft(
                self.coordinator,
                {
                    "version": {"title": "v1 - Concurrent Edit"},
                    "version_lock_token": stale_token,
                },
                version_id=v.pk,
            )

        with self.assertRaises(BuilderConflictError):
            save_builder_draft(
                self.coordinator,
                {
                    "version": {"title": "v1 - Stale Overwrite"},
                    "version_lock_token": stale_token,
                },
                version_id=v.pk,
            )

        with self.assertRaises(BuilderConflictError):
            publish_builder_version(
                self.coordinator,
                {
                    "version": {"title": "v1 - Stale Publish"},
                    "version_lock_token": stale_token,
                },
                version_id=v.pk,
                publication_revision=reviewed,
            )

        v.refresh_from_db()
        self.assertEqual(v.title, "v1 - Concurrent Edit")
        self.assertEqual(v.status, TrainingVersion.Status.DRAFT)

    def test_reordering_modules_lessons_questions_and_options_without_unique_collisions(self):
        v = save_builder_draft(
            self.coordinator,
            {
                "training": {"code": "REORDER-1", "catalog_title": "Reorder Course", "is_active": True},
                "version": {"title": "v1", "delivery_type": TrainingVersion.DeliveryType.DIGITAL},
                "modules": [
                    {
                        "title": "Module A",
                        "lessons": [
                            {"title": "Lesson A1", "content_type": "TEXT", "body": "A1"},
                            {"title": "Lesson A2", "content_type": "TEXT", "body": "A2"},
                        ],
                        "quiz": {
                            "title": "Quiz A",
                            "questions": [_objective_question_payload(prompt="Quiz A Q1?")],
                        },
                    },
                    {
                        "title": "Module B",
                        "lessons": [
                            {"title": "Lesson B1", "content_type": "TEXT", "body": "B1"},
                        ],
                        "quiz": {
                            "title": "Quiz B",
                            "questions": [_objective_question_payload(prompt="Quiz B Q1?")],
                        },
                    },
                ],
                "final_assessment": {
                    "title": "Final",
                    "questions": [
                        _objective_question_payload(
                            prompt="Final Q1?",
                            options=[
                                {"text": "Opt 1", "is_correct": True},
                                {"text": "Opt 2", "is_correct": False},
                                {"text": "Opt 3", "is_correct": False},
                            ],
                        ),
                        _objective_question_payload(prompt="Final Q2?"),
                        _objective_question_payload(prompt="Final Q3?"),
                    ],
                },
            },
        )

        state = load_builder_state(v)
        mod_a, mod_b = state["modules"]
        q1, q2, q3 = state["final_assessment"]["questions"]
        q1_reordered = {
            **q1,
            "options": [q1["options"][2], q1["options"][0], q1["options"][1]],
        }
        mod_a_reordered = {
            **mod_a,
            "lessons": [mod_a["lessons"][1], mod_a["lessons"][0]],
        }
        reordered_payload = {
            "training": state["training"],
            "version": state["version"],
            "version_lock_token": state["version_lock_token"],
            "modules": [mod_b, mod_a_reordered],
            "final_assessment": {
                **state["final_assessment"],
                "questions": [q3, q1_reordered, q2],
            },
        }
        save_builder_draft(self.coordinator, reordered_payload, version_id=v.pk)

        reloaded = load_builder_state(v)
        self.assertEqual([m["title"] for m in reloaded["modules"]], ["Module B", "Module A"])
        self.assertEqual([l["title"] for l in reloaded["modules"][1]["lessons"]], ["Lesson A2", "Lesson A1"])
        self.assertEqual(
            [q["prompt"] for q in reloaded["final_assessment"]["questions"]],
            ["Final Q3?", "Final Q1?", "Final Q2?"],
        )
        self.assertEqual(
            [o["text"] for o in reloaded["final_assessment"]["questions"][1]["options"]],
            ["Opt 3", "Opt 1", "Opt 2"],
        )
        quizzes = list(v.assessments.filter(kind=Assessment.Kind.QUIZ).order_by("sequence"))
        self.assertEqual([(q.sequence, q.title) for q in quizzes], [(1, "Quiz B"), (2, "Quiz A")])

    def test_question_bank_picker_reuse_and_duplicate_question_rejection(self):
        # Inactive and Behavioral questions must NEVER appear in bank picker
        inactive_q = Question.objects.create(code="INACT-1", topic="Old", is_active=False, created_by=self.coordinator)
        inactive_rev = QuestionRevision.objects.create(
            question=inactive_q, revision_number=1, prompt="Old inactive question?", created_by=self.coordinator
        )
        QuestionOption.objects.create(question_revision=inactive_rev, text="Yes", position=1, is_correct=True)
        QuestionOption.objects.create(question_revision=inactive_rev, text="No", position=2)
        inactive_rev.status = QuestionRevision.Status.FROZEN
        inactive_rev.frozen_at = timezone.now()
        inactive_rev.save()

        beh_q = Question.objects.create(code="BEH-1", topic="Ops", is_active=True, created_by=self.coordinator)
        QuestionRevision.objects.create(
            question=beh_q,
            revision_number=1,
            question_type=QuestionRevision.QuestionType.BEHAVIORAL,
            prompt="Behavioral draft",
            created_by=self.coordinator,
        )

        picker = build_question_bank_picker_items()
        picker_rev_ids = {item["revision_id"] for item in picker}
        self.assertIn(self.revision.pk, picker_rev_ids)
        self.assertNotIn(inactive_rev.pk, picker_rev_ids)
        for item in picker:
            self.assertNotIn("is_correct", item)
            self.assertNotIn("options", item)

        # Attach active FROZEN bank revision via picker and publish cleanly
        v = publish_builder_version(
            self.coordinator,
            {
                "training": {"code": "BANK-1", "catalog_title": "Bank Course", "is_active": True},
                "version": {"title": "v1", "delivery_type": TrainingVersion.DeliveryType.DIGITAL},
                "modules": [{"title": "M1", "lessons": [{"title": "L1", "content_type": "TEXT", "body": "Read"}]}],
                "final_assessment": {
                    "title": "Final",
                    "time_limit_minutes": 30,
                    "questions": [
                        {"question_revision_id": self.revision.pk, "use_bank_revision": True, "points": "3.00"}
                    ],
                },
            },
        )
        self.assertEqual(v.status, TrainingVersion.Status.PUBLISHED)
        self.assertEqual(
            v.assessments.get(kind=Assessment.Kind.FINAL).questions.get().question_revision_id,
            self.revision.pk,
        )

        # Duplicate question in same assessment rejected
        with self.assertRaises(BuilderValidationError):
            save_builder_draft(
                self.coordinator,
                {
                    "training": {"code": "BANK-DUP", "catalog_title": "Bank Dup", "is_active": True},
                    "version": {"title": "v1", "delivery_type": TrainingVersion.DeliveryType.DIGITAL},
                    "modules": [{"title": "M1", "lessons": [{"title": "L1", "content_type": "TEXT", "body": "Read"}]}],
                    "final_assessment": {
                        "title": "Final",
                        "questions": [
                            {"question_revision_id": self.revision.pk, "use_bank_revision": True, "points": "1.00"},
                            {"question_revision_id": self.revision.pk, "use_bank_revision": True, "points": "2.00"},
                        ],
                    },
                },
            )

        # Attaching inactive bank question rejected
        with self.assertRaises(BuilderValidationError):
            save_builder_draft(
                self.coordinator,
                {
                    "training": {"code": "BANK-INACT", "catalog_title": "Bank Inact", "is_active": True},
                    "version": {"title": "v1", "delivery_type": TrainingVersion.DeliveryType.DIGITAL},
                    "modules": [{"title": "M1", "lessons": [{"title": "L1", "content_type": "TEXT", "body": "Read"}]}],
                    "final_assessment": {
                        "title": "Final",
                        "questions": [
                            {"question_revision_id": inactive_rev.pk, "use_bank_revision": True, "points": "1.00"},
                        ],
                    },
                },
            )

    def test_publish_physical_directly_from_builder_without_digital_content(self):
        version = publish_builder_version(
            self.coordinator,
            {
                "training": {"code": "A6-DIRECT", "catalog_title": "Practical workshop"},
                "version": {
                    "title": "Practical workshop",
                    "delivery_type": "PHYSICAL",
                    "physical_delivery_notes": "Bring protective equipment.",
                    "attendance_required": False,
                    "practical_evaluation_criteria": "Demonstrate the safety procedure.",
                    "practical_maximum_marks": "20.00",
                    "practical_passing_marks": "15.00",
                },
                "modules": [],
                "final_assessment": None,
            },
        )
        self.assertEqual(version.status, TrainingVersion.Status.PUBLISHED)
        self.assertFalse(version.modules.exists())
        self.assertFalse(version.assessments.exists())
        state = load_builder_state(version, include_question_bank=False)
        self.assertEqual(state["version"]["practical_maximum_marks"], "20.00")
        self.assertEqual(state["version"]["practical_passing_marks"], "15.00")

    def test_incomplete_physical_configuration_stays_in_draft(self):
        # Incomplete physical requirements are allowed only in drafts.
        for delivery_type in (TrainingVersion.DeliveryType.PHYSICAL, TrainingVersion.DeliveryType.HYBRID):
            with self.subTest(delivery_type=delivery_type):
                draft_ver = save_builder_draft(
                    self.coordinator,
                    {
                        "training": {"code": f"DEL-{delivery_type}", "catalog_title": f"{delivery_type} Course", "is_active": True},
                        "version": {
                            "title": "v1",
                            "delivery_type": delivery_type,
                            "physical_delivery_notes": "Classroom session",
                        },
                        "modules": [{"title": "M1", "lessons": [{"title": "L1", "content_type": "TEXT", "body": "Agenda"}]}],
                        "final_assessment": {
                            "title": "Final",
                            "questions": [_objective_question_payload()],
                        },
                    },
                )
                self.assertEqual(draft_ver.status, TrainingVersion.Status.DRAFT)
                with self.assertRaises(BuilderValidationError):
                    publish_builder_version(
                        self.coordinator, version_id=draft_ver.pk,
                        publication_revision=builder_publication_revision(draft_ver),
                    )
                draft_ver.refresh_from_db()
                self.assertEqual(draft_ver.status, TrainingVersion.Status.DRAFT)



    def test_publish_revised_final_with_written_questions_and_private_rubric(self):
        mixed_payload = {
            "training": {"code": "A7-MIXED", "catalog_title": "Mixed exam"},
            "version": {"title": "v1", "delivery_type": TrainingVersion.DeliveryType.DIGITAL},
            "modules": [{"title": "M1", "lessons": [{"title": "L1", "content_type": "TEXT", "body": "Read"}]}],
            "final_assessment": {
                "title": "Final", "max_attempts": 2, "time_limit_minutes": 20,
                "questions": [
                    _objective_question_payload(),
                    {"question_type": "BEHAVIORAL", "prompt": "What would you prioritize?"},
                    {"question_type": "DESCRIPTIVE", "prompt": "Explain the procedure.", "points": "6.00",
                     "evaluation_criteria": "PRIVATE_RUBRIC", "minimum_passing_points": "5.00"},
                ],
            },
        }
        version = publish_builder_version(self.coordinator, mixed_payload)
        self.assertTrue(version.revised_final)
        assessment = version.assessments.get(kind=Assessment.Kind.FINAL)
        self.assertEqual(assessment.max_attempts, 2)
        self.assertTrue(assessment.shuffle_questions and assessment.shuffle_options)
        self.assertEqual(assessment.questions.count(), 3)
        descriptive = assessment.questions.get(question_revision__question_type="DESCRIPTIVE")
        self.assertEqual(descriptive.evaluation_criteria, "PRIVATE_RUBRIC")
        self.assertEqual(descriptive.minimum_passing_points, Decimal("5.00"))
        self.assertFalse(descriptive.question_revision.options.exists())
        preview = build_course_preview_context(version, mode="learner", actor=self.coordinator)
        self.assertNotIn("PRIVATE_RUBRIC", json.dumps(preview["final_assessment"]))


@skipIf(OFFLINE_ONLY, "Requires a configured Django database.")
class UnifiedBuilderSecurityAndViewsDBTests(CurriculumTestCase):
    """Authorization, website eligibility, preview answer-key scrubbing, and HTTP view checks."""

    databases = set() if OFFLINE_ONLY else {"default"}

    def test_catalog_routes_to_revision_or_existing_draft_by_state(self):
        self.client.force_login(self.coordinator)
        entry = reverse("training:builder-training", args=[self.training.pk])
        editable = reverse("training:builder-version", args=[self.draft_version.pk])
        catalog = self.client.get(reverse("training:training-list"))
        self.assertContains(catalog, "Create Training")
        self.assertContains(catalog, f'href="{entry}">Edit Training</a>')
        self.assertContains(catalog, f'href="{editable}">Continue Draft</a>')
        start = self.client.get(entry)
        self.assertContains(start, "Create Revision")
        self.assertContains(start, "Existing assignments stay on this version.")
        self.assertRedirects(self.client.get(reverse("training:builder-training", args=[self.draft_version.training_id])),
                             editable, fetch_redirect_response=False)

    def test_feedback_configuration_stays_scoped_to_the_selected_draft(self):
        author_url = reverse("training:builder-version", args=[self.draft_version.pk])
        config_url = reverse("delivery:configuration", args=["feedback"])
        query = {"version": self.draft_version.pk}
        self.client.force_login(self.role_users["Employee"])
        self.assertEqual(self.client.get(config_url, query).status_code, 403)
        self.client.force_login(self.training_only_user)
        self.assertContains(self.client.get(author_url), f'{config_url}?version={self.draft_version.pk}')
        self.assertContains(self.client.get(config_url, query), self.draft_version.title)
        self.assertEqual(self.client.get(config_url, {"version": self.version.pk}).status_code, 404)
        create_url = reverse("delivery:question-create", args=["feedback"])
        form = self.client.get(create_url, query).context["form"]
        self.assertTrue(form.fields["training_version"].disabled)
        self.assertEqual(form.initial["training_version"], self.draft_version.pk)

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.coordinator = get_user_model().objects.create_user(
            username="sec-coordinator",
            password="test-only-password",
        )
        _grant_role(cls.coordinator, "Training Coordinator")

        cls.role_users = {}
        for role_name in ("Employee", "Manager", "Trainer", "Supervisor"):
            u = get_user_model().objects.create_user(
                username=f"sec-{role_name.lower()}",
                password="test-only-password",
            )
            _grant_role(u, role_name)
            cls.role_users[role_name] = u

        # User with training perms ONLY (no assessments.* permissions)
        cls.training_only_user = get_user_model().objects.create_user(
            username="sec-training-only",
            password="test-only-password",
        )
        training_perms = Permission.objects.filter(content_type__app_label="training")
        cls.training_only_user.user_permissions.add(*training_perms)

        # Coordinator linked to an inactive Employee (must be blocked by WebsiteEligibilityMiddleware)
        cls.ineligible_coordinator = get_user_model().objects.create_user(
            username="sec-ineligible-coord",
            password="test-only-password",
        )
        _grant_role(cls.ineligible_coordinator, "Training Coordinator")
        Employee.objects.create(
            employee_code="GN-INELIG",
            display_name="Ineligible Coordinator",
            department=cls.department,
            job_role=cls.role,
            date_joined=cls.now.date(),
            user=cls.ineligible_coordinator,
            is_active=False,
            deactivation_reason="Separated",
        )
        # Keep the auth User active so sessions reach WebsiteEligibilityMiddleware (403 split state).
        cls.ineligible_coordinator.is_active = True
        cls.ineligible_coordinator.save(update_fields=["is_active"])

        # Disabled user account
        cls.disabled_coordinator = get_user_model().objects.create_user(
            username="sec-disabled-coord",
            password="test-only-password",
            is_active=False,
        )
        _grant_role(cls.disabled_coordinator, "Training Coordinator")

    def setUp(self):
        super().setUp()
        self.client = Client()
        # Create a draft version with sensitive answer explanation for preview leak tests
        self.draft_version = save_builder_draft(
            self.coordinator,
            {
                "training": {"code": "SEC-PREV", "catalog_title": "Preview Security", "is_active": True},
                "version": {"title": "Draft v1", "delivery_type": TrainingVersion.DeliveryType.DIGITAL},
                "modules": [
                    {
                        "title": "Module 1",
                        "lessons": [{"title": "L1", "content_type": "TEXT", "body": "Read body."}],
                        "quiz": {
                            "title": "Quiz 1",
                            "questions": [
                                _objective_question_payload(
                                    prompt="Quiz prompt?",
                                    explanation="UNIQUE_QUIZ_EXPLANATION_LEAK_SENTINEL",
                                )
                            ],
                        },
                    }
                ],
                "final_assessment": {
                    "title": "Final Exam",
                    "time_limit_minutes": 30,
                    "questions": [
                        _objective_question_payload(
                            prompt="Final prompt?",
                            explanation="UNIQUE_FINAL_EXPLANATION_LEAK_SENTINEL",
                        )
                    ],
                },
            },
        )

    def test_preview_context_scrubs_answers_and_enforces_author_mode_permission(self):
        learner_ctx = build_course_preview_context(self.draft_version, mode="learner", actor=self.coordinator)
        learner_dump = json.dumps(
            {"modules": learner_ctx["modules"], "final": learner_ctx["final_assessment"]},
            default=str,
        )
        self.assertNotIn("is_correct", learner_dump)
        self.assertNotIn("UNIQUE_QUIZ_EXPLANATION_LEAK_SENTINEL", learner_dump)
        self.assertNotIn("UNIQUE_FINAL_EXPLANATION_LEAK_SENTINEL", learner_dump)

        for role_name, user in self.role_users.items():
            with self.subTest(role=role_name):
                with self.assertRaises(BuilderPermissionError):
                    build_course_preview_context(self.draft_version, mode="author", actor=user)

        author_ctx = build_course_preview_context(self.draft_version, mode="author", actor=self.coordinator)
        self.assertTrue(author_ctx["is_author_preview"])
        self.assertEqual(
            author_ctx["final_assessment"]["questions"][0]["explanation"],
            "UNIQUE_FINAL_EXPLANATION_LEAK_SENTINEL",
        )

    def test_missing_assessment_permissions_blocked_at_service_layer(self):
        with self.assertRaises(BuilderPermissionError):
            save_builder_draft(
                self.training_only_user,
                {
                    "training": {"code": "NO-ASSESS-PERM", "catalog_title": "No Assess Perm", "is_active": True},
                    "version": {"title": "v1", "delivery_type": TrainingVersion.DeliveryType.DIGITAL},
                    "modules": [{"title": "M1", "lessons": [{"title": "L1", "content_type": "TEXT", "body": "Read"}]}],
                    "final_assessment": {
                        "title": "Final",
                        "questions": [_objective_question_payload()],
                    },
                },
            )
        self.assertFalse(Training.objects.filter(code="NO-ASSESS-PERM").exists())

        for role_name, user in self.role_users.items():
            with self.subTest(role=role_name):
                with self.assertRaises(BuilderPermissionError):
                    save_builder_draft(
                        user,
                        {"training": {"code": f"DENY-{role_name}", "catalog_title": "Deny", "is_active": True}, "version": {"title": "v1"}},
                    )
                with self.assertRaises(BuilderPermissionError):
                    clone_published_version_to_draft(user, self.version.pk)

    def test_builder_http_routes_auth_eligibility_and_preview_html_leakage(self):
        urls = [
            ("get", reverse("training:builder-create")),
            ("get", reverse("training:builder-training", args=[self.draft_version.training_id])),
            ("get", reverse("training:builder-version", args=[self.draft_version.pk])),
            ("get", reverse("training:builder-preview", args=[self.draft_version.pk])),
            ("post", reverse("training:builder-publish", args=[self.draft_version.pk])),
            ("post", reverse("training:builder-version-clone", args=[self.version.pk])),
        ]

        # 1. Unauthenticated users redirected to login
        for method, url in urls:
            with self.subTest(unauth_url=url):
                resp = getattr(self.client, method)(url)
                self.assertEqual(resp.status_code, 302)
                self.assertIn("login", resp["Location"].lower())

        # 2. Unauthorized roles blocked with 403
        for role_name, user in self.role_users.items():
            self.client.force_login(user)
            for method, url in urls:
                with self.subTest(role=role_name, method=method, url=url):
                    resp = getattr(self.client, method)(url)
                    self.assertEqual(resp.status_code, 403)
            author_preview_resp = self.client.get(
                reverse("training:builder-preview", args=[self.draft_version.pk]) + "?mode=author"
            )
            self.assertEqual(author_preview_resp.status_code, 403)

        # 3. Website eligibility: inactive employee coordinator blocked with 403
        self.client.force_login(self.ineligible_coordinator)
        for method, url in urls:
            with self.subTest(ineligible_url=url):
                self.assertEqual(getattr(self.client, method)(url).status_code, 403)

        # Disabled user redirected to login (302)
        self.client.force_login(self.disabled_coordinator)
        self.assertEqual(self.client.get(reverse("training:builder-create")).status_code, 302)

        # 4. Authorized coordinator: builder pages work & learner preview HTML leaks ZERO answer keys
        self.client.force_login(self.coordinator)
        self.assertEqual(self.client.get(reverse("training:builder-create")).status_code, 200)
        self.assertEqual(self.client.get(reverse("training:builder-version", args=[self.draft_version.pk])).status_code, 200)

        learner_html = self.client.get(
            reverse("training:builder-preview", args=[self.draft_version.pk])
        )
        self.assertEqual(learner_html.status_code, 200)
        body_text = learner_html.content.decode("utf-8", errors="replace")
        self.assertNotIn("UNIQUE_QUIZ_EXPLANATION_LEAK_SENTINEL", body_text)
        self.assertNotIn("UNIQUE_FINAL_EXPLANATION_LEAK_SENTINEL", body_text)
        self.assertNotIn("is_correct", body_text)

        author_html = self.client.get(
            reverse("training:builder-preview", args=[self.draft_version.pk]) + "?mode=author"
        )
        self.assertEqual(author_html.status_code, 200)

        clone_resp = self.client.post(reverse("training:builder-version-clone", args=[self.version.pk]))
        self.assertIn(clone_resp.status_code, (200, 302))

        # 5. HTTP POST save_draft, malformed JSON (400, no 500), stale lock conflict (409), and publish (302)
        bad_json_resp = self.client.post(
            reverse("training:builder-version", args=[self.draft_version.pk]),
            {"submit_action": "save_draft", "builder_payload": "{bad-json"},
        )
        self.assertEqual(bad_json_resp.status_code, 400)

        state = load_builder_state(self.draft_version)
        stale_token = state["version_lock_token"]
        with patch("django.utils.timezone.now", return_value=timezone.now() + timezone.timedelta(seconds=5)):
            save_builder_draft(
                self.coordinator,
                {"version": {"title": "Draft v1 - Concurrent"}, "version_lock_token": stale_token},
                version_id=self.draft_version.pk,
            )
        self.draft_version.refresh_from_db()
        conflict_resp = self.client.post(
            reverse("training:builder-version", args=[self.draft_version.pk]),
            {
                "submit_action": "save_draft",
                "builder_payload": json.dumps({
                    "training": state["training"],
                    "version": {**state["version"], "title": "Should Conflict"},
                    "version_lock_token": stale_token,
                    "modules": state["modules"],
                    "final_assessment": state["final_assessment"],
                }),
            },
        )
        self.assertEqual(conflict_resp.status_code, 409)

        fresh_state = load_builder_state(self.draft_version)
        publish_resp = self.client.post(
            reverse("training:builder-version", args=[self.draft_version.pk]),
            {
                "submit_action": "publish",
                "publication_revision": builder_publication_revision(self.draft_version),
                "builder_payload": json.dumps({
                    "training": fresh_state["training"],
                    "version": fresh_state["version"],
                    "version_lock_token": fresh_state["version_lock_token"],
                    "modules": fresh_state["modules"],
                    "final_assessment": fresh_state["final_assessment"],
                }),
            },
        )
        self.assertEqual(publish_resp.status_code, 302)
        self.draft_version.refresh_from_db()
        self.assertEqual(self.draft_version.status, TrainingVersion.Status.PUBLISHED)


if OFFLINE_ONLY:
    try:
        unittest.main(argv=[sys.argv[0], "-v", "UnifiedBuilderUnitTests"])
    finally:
        _offline_stack.close()
