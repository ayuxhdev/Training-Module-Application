"""Actual MySQL requests racing on committed, disposable fixtures; no flush."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, local
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import Group, Permission
from django.contrib.messages.storage.fallback import FallbackStorage
from django.db import connection, models
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from assessments.models import Assessment, AssessmentQuestion, Question, QuestionOption, QuestionRevision
from audit.models import AuditLog
from config.role_requirement_test_config import ENGINE
from config.role_requirement_test_runner import require_authorized_connection
from notifications.models import Notification
from organization.models import Employee
from config.model_test_utils import save_historical_publication
from training.forms import TrainingAssignmentForm
from training.models import Lesson, Module, RoleTrainingRequirement, Training, TrainingAssignment, TrainingVersion
from training.views import RoleTrainingAssignmentCreateView, TrainingAssignmentCreateView

from .test_m21_concurrency import MySQLConcurrencyFixtures


class AssignmentCreationFixtures(MySQLConcurrencyFixtures):
    def setUp(self):
        super().setUp()
        self.test_database = connection.settings_dict["NAME"]
        self.fixture_ids = {}
        self.manager_group = None
        self.created_manager_group = False
        self.addCleanup(self.cleanup_curriculum)
        # Full CI may have flushed migration-created groups earlier. Use only
        # a fixture membership/direct grant, leaving existing group grants alone.
        self.manager_group, self.created_manager_group = Group.objects.get_or_create(name="Manager")
        self.user.groups.add(self.manager_group)
        self.user.user_permissions.add(Permission.objects.get(
            content_type__app_label="training", codename="assign_team_trainingassignment",
        ))
        self.recipient = self.remember(Employee.objects.create(
            employee_code=self.marker + "-R", display_name="Race recipient", reporting_manager=self.employee,
            department_id=self.department_id, job_role_id=self.role_id, date_joined=timezone.localdate(),
        ))
        self.training = self.remember(Training.objects.create(code=self.marker, catalog_title="Assignment race", created_by=self.user))
        self.version = self.remember(TrainingVersion.objects.create(
            training=self.training, version_number=1, title="Published race fixture", created_by=self.user,
        ))
        module = self.remember(Module.objects.create(training_version=self.version, title="Read", position=1))
        self.remember(Lesson.objects.create(module=module, title="Read", position=1, content_type="TEXT", body="Disposable fixture"))
        question = self.remember(Question.objects.create(code=self.marker, topic="Isolated", created_by=self.user))
        revision = self.remember(QuestionRevision.objects.create(question=question, revision_number=1, prompt="Fixture?", created_by=self.user))
        self.remember(QuestionOption.objects.create(question_revision=revision, text="Yes", position=1, is_correct=True))
        self.remember(QuestionOption.objects.create(question_revision=revision, text="No", position=2))
        revision.status, revision.frozen_at = "FROZEN", timezone.now()
        revision.save()
        final = self.remember(Assessment.objects.create(training_version=self.version, kind="FINAL", title="Final"))
        self.remember(AssessmentQuestion.objects.create(assessment=final, question_revision=revision, position=1))
        self.version.status, self.version.published_at, self.version.published_by = "PUBLISHED", timezone.now(), self.user
        save_historical_publication(self.version)
        self.access = str(RefreshToken.for_user(self.user).access_token)

    def remember(self, instance):
        self.fixture_ids.setdefault(type(instance), []).append(instance.pk)
        return instance

    def cleanup_curriculum(self):
        employee_ids = self.fixture_ids.get(Employee, [])
        version_ids = self.fixture_ids.get(TrainingVersion, [])
        assignment_ids = list(TrainingAssignment.objects.filter(
            employee_id__in=employee_ids, training_version_id__in=version_ids,
        ).values_list("pk", flat=True))
        models.QuerySet(Notification, using="default").filter(assignment_id__in=assignment_ids)._raw_delete("default")
        models.QuerySet(TrainingAssignment, using="default").filter(pk__in=assignment_ids)._raw_delete("default")
        models.QuerySet(RoleTrainingRequirement, using="default").filter(
            pk__in=self.fixture_ids.get(RoleTrainingRequirement, []),
        )._raw_delete("default")
        # Exact IDs created above, ordered for FK integrity. Production history
        # protections are unchanged; this runs only after the inherited DB guard.
        for model in (AssessmentQuestion, Assessment, Lesson, Module, TrainingVersion, Training,
                      QuestionOption, QuestionRevision, Question, Employee):
            models.QuerySet(model, using="default").filter(pk__in=self.fixture_ids.get(model, []))._raw_delete("default")
        self.user.groups.clear()
        self.user.user_permissions.clear()
        if self.created_manager_group:
            self.assertFalse(self.manager_group.user_set.exists())
            self.assertFalse(self.manager_group.permissions.exists())
            self.manager_group.delete()


class AssignmentCreationConcurrencyTests(AssignmentCreationFixtures):
    def test_simultaneous_valid_requests_create_one_assignment_notification_and_audit(self):
        ready = Barrier(2)
        save = TrainingAssignmentForm.save

        def synchronized_save(form, *args, **kwargs):
            # Both forms have passed is_valid before either takes hierarchy locks.
            ready.wait(timeout=15)
            return save(form, *args, **kwargs)

        def request():
            self.assertEqual(connection.settings_dict["NAME"], self.test_database)
            with connection.cursor() as cursor:
                cursor.execute("SELECT DATABASE()")
                self.assertEqual(cursor.fetchone(), (self.test_database,))
            client = APIClient()
            client.credentials(HTTP_AUTHORIZATION="Bearer " + self.access)
            return client.post("/api/v1/management/assignments/", {
                "employee_id": self.recipient.pk, "training_version_id": self.version.pk,
            }, format="json")

        with patch.object(TrainingAssignmentForm, "save", synchronized_save):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(self.worker, request) for _ in range(2)]
                responses = [future.result(timeout=30) for future in futures]
        self.assertEqual(sorted(response.status_code for response in responses), [201, 400])
        rejected = next(response for response in responses if response.status_code == 400)
        self.assertIn("non_field_errors", rejected.data["error"]["fields"])
        assignment = TrainingAssignment.objects.get(employee=self.recipient, training_version=self.version)
        self.assertEqual(assignment.assigned_by_id, self.user.pk)
        self.assertEqual(Notification.objects.filter(assignment=assignment, event_type="ASSIGNED").count(), 1)
        self.assertEqual(AuditLog.objects.filter(
            actor=self.user, action="training.trainingassignment.created", entity_id=str(assignment.pk),
        ).count(), 1)


GUARDED_MYSQL = (
    settings.DATABASES.get("default", {}).get("ENGINE") == ENGINE
    and hasattr(settings, "INTEGRATION_TEST_CONFIG")
)


@skipUnless(GUARDED_MYSQL, "Requires the explicitly approved guarded MySQL integration profile.")
class WebsiteAssignmentConcurrencyTests(AssignmentCreationFixtures):
    databases = {"default"} if GUARDED_MYSQL else set()

    def setUp(self):
        require_authorized_connection(connection)
        super().setUp()
        self.batch_actor = self.create_user("batch")
        self.batch_actor.user_permissions.add(Permission.objects.get(
            content_type__app_label="training", codename="add_trainingassignment",
        ))
        self.requirement = self.remember(RoleTrainingRequirement.objects.create(
            job_role_id=self.role_id, training_version=self.version, created_by=self.batch_actor,
        ))

    def cleanup_curriculum(self):
        require_authorized_connection(connection)
        if hasattr(self, "batch_actor"):
            self.batch_actor.user_permissions.clear()
        super().cleanup_curriculum()

    def request_assignment(self, action):
        require_authorized_connection(connection)
        if action == "manual":
            view = TrainingAssignmentCreateView
            actor_id = self.user.pk
            url = reverse("training:assignment-create")
            data = {"employee": self.recipient.pk, "training_version": self.version.pk}
        else:
            view = RoleTrainingAssignmentCreateView
            actor_id = self.batch_actor.pk
            url = reverse("training:role-assignment-create")
            data = {"role_requirement": self.requirement.pk}
        request = RequestFactory().post(url, data)
        request.user = type(self.user).objects.get(pk=actor_id)
        request.session = {}
        request._messages = FallbackStorage(request)
        return view.as_view()(request)

    def check_commit_order(self, first_action, second_action):
        held, boundary, acquired, release = (Event() for _ in range(4))
        thread = local()
        original_save = TrainingAssignment.save
        employee_table = connection.ops.quote_name(Employee._meta.db_table).lower()

        def hold_first(assignment, *args, **kwargs):
            result = original_save(assignment, *args, **kwargs)
            if thread.first and not held.is_set():
                self.assertTrue(connection.in_atomic_block)
                held.set()
                if not release.wait(15):
                    raise AssertionError("First assignment transaction was not released.")
            return result

        def observe_employee_lock(execute, sql, params, many, context):
            locking_employee = employee_table in sql.lower() and "FOR UPDATE" in sql.upper()
            if second_action == "manual":
                expected = locking_employee and "WHERE" not in sql.upper()
            else:
                expected = locking_employee and self.recipient.pk in (params or ())
            if expected:
                boundary.set()
            result = execute(sql, params, many, context)
            if expected:
                acquired.set()
            return result

        def call(is_first, action):
            require_authorized_connection(connection)
            thread.first = is_first
            observe = None if is_first else observe_employee_lock
            return self.worker(lambda: self.request_assignment(action), observe)

        with patch.object(TrainingAssignment, "save", hold_first), ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(call, True, first_action)
            try:
                self.assertTrue(held.wait(15), "First assignment never reached its held write.")
                second = pool.submit(call, False, second_action)
                self.assertTrue(boundary.wait(15), "Second request did not attempt the ordered Employee lock.")
                acquired_before_commit = acquired.wait(0.5)
            finally:
                release.set()
            first_response, second_response = first.result(20), second.result(20)

        self.assertFalse(acquired_before_commit, "Second request acquired the Employee lock before release.")
        self.assertTrue(acquired.is_set())
        self.assertEqual(first_response.status_code, 302)
        previous = TrainingAssignment.objects.get(employee=self.recipient, training_version=self.version)
        self.assertEqual(TrainingAssignment.objects.filter(training_version=self.version).count(), 2)
        self.assertEqual(Notification.objects.filter(
            assignment__training_version=self.version, event_type="ASSIGNED",
        ).count(), 2)
        self.assertEqual(AuditLog.objects.filter(
            actor=self.batch_actor, action="training.role_assignment.batch_created",
        ).count(), 1)
        manual_audits = AuditLog.objects.filter(actor=self.user, action="training.trainingassignment.created")
        if first_action == "manual":
            self.assertEqual(second_response.status_code, 302)
            self.assertEqual((previous.source, previous.role_requirement_id), ("MANUAL", None))
            self.assertEqual(manual_audits.count(), 1)
        else:
            self.assertEqual(second_response.status_code, 200)
            self.assertTrue(second_response.context_data["form"].non_field_errors())
            self.assertEqual((previous.source, previous.role_requirement_id), ("ROLE", self.requirement.pk))
            self.assertFalse(manual_audits.exists())

    def test_website_manual_first_preserves_original_assignment_when_batch_retries(self):
        self.check_commit_order("manual", "batch")

    def test_website_batch_first_preserves_original_assignment_on_manual_duplicate(self):
        self.check_commit_order("batch", "manual")
