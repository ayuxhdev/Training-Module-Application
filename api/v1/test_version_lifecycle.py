"""Real lifecycle API requests; all fixtures are isolated by Django TestCase."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.db import transaction
from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework.exceptions import ValidationError as APIValidationError
from organization.models import Employee
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from assessments.models import Assessment, AssessmentQuestion
from audit.models import AuditLog
from config.model_test_utils import CurriculumTestCase
from training.builder_services import BuilderConflictError, builder_publication_revision
from training.models import Lesson, LessonProgress, Module, TrainingAssignment, TrainingVersion

from . import training_management_services as services
from .training_management_views import TrainingVersionPublishView


class LegacyPublicationContracts(SimpleTestCase):
    def test_legacy_api_rejects_unreviewed_and_malformed_publication_requests(self):
        for payload in ({}, {"publication_revision": " " + "a" * 64},
                        {"publication_revision": int("1" * 64)}, {"publication_revision": None}):
            with self.subTest(payload=payload), patch.object(services, "transition_version") as transition:
                with self.assertRaises(APIValidationError) as error:
                    TrainingVersionPublishView().post(SimpleNamespace(data=payload), pk=7)
                self.assertIn("publication_revision", error.exception.detail)
                transition.assert_not_called()

    def test_legacy_service_checks_current_revision_under_locks_before_publishing(self):
        version = SimpleNamespace(status=TrainingVersion.Status.DRAFT, _state=SimpleNamespace(db="default"))
        actor = Mock()
        with (
            patch.object(services, "lock_builder_version", return_value=version) as lock,
            patch.object(services, "require_lifecycle_permission", return_value=actor),
            patch.object(services, "can_use_mobile", return_value=True),
            patch("training.builder_services.builder_publication_revision", return_value="a" * 64) as current,
            patch.object(services, "publish_locked_version") as publish,
        ):
            with self.assertRaisesMessage(BuilderConflictError, "Reload and review the saved draft"):
                services.transition_version.__wrapped__(actor, 7, publish=True, publication_revision="b" * 64)
            publish.assert_not_called()
            self.assertIs(
                services.transition_version.__wrapped__(actor, 7, publish=True, publication_revision="a" * 64),
                version,
            )
        lock.assert_called_with(7, using="default")
        current.assert_called_with(version, lock_questions=True)
        publish.assert_called_once_with(actor, version)


class VersionLifecycleAPITests(CurriculumTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.user.user_permissions.add(Permission.objects.get(
            content_type__app_label="training", codename="change_trainingversion",
        ))

    def setUp(self):
        self.client = APIClient()

    def authenticate(self, user=None):
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + str(RefreshToken.for_user(user or self.user).access_token))

    def url(self, version=None, action="publish"):
        return f"/api/v1/management/versions/{(version or self.version).pk}/{action}/"

    def publish_data(self, version):
        return {"publication_revision": builder_publication_revision(version)}

    def ready_draft(self):
        draft = self.new_version()
        module = Module.objects.create(training_version=draft, title="Module", position=1)
        Lesson.objects.create(module=module, title="Read", position=1, content_type="TEXT", body="Content")
        final = Assessment.objects.create(
            training_version=draft, kind="FINAL", title="Final", time_limit_minutes=20,
            pass_percentage=100, shuffle_questions=True, shuffle_options=True,
        )
        AssessmentQuestion.objects.create(assessment=final, question_revision=self.revision, position=1, points=1)
        return draft

    def test_publish_uses_change_permission_and_authoritative_publication_validation(self):
        draft = self.ready_draft()
        self.authenticate()
        revision = self.client.get(self.url(draft, "publication-revision"))
        self.assertEqual(revision.status_code, 200, revision.data)
        self.assertEqual(set(revision.data), {"publication_revision"})
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.url(draft), revision.data, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["id"], draft.pk)
        self.assertEqual(response.data["training_id"], self.training.pk)
        self.assertEqual(response.data["status"], "PUBLISHED")
        self.assertNotIn("modules", response.data)
        self.assertNotIn("published_by", response.data)
        draft.refresh_from_db()
        self.assertEqual(draft.published_by_id, self.user.pk)
        self.assertTrue(draft.revised_final)
        self.assertIsNotNone(draft.published_at)
        event = AuditLog.objects.get(action="training.trainingversion.published")
        self.assertEqual(event.actor_id, self.user.pk)
        self.assertEqual(event.before_data["status"], "DRAFT")
        self.assertEqual(event.after_data["status"], "PUBLISHED")

    def test_legacy_website_and_api_reject_missing_and_stale_publication_revisions(self):
        draft = self.ready_draft()
        self.user.user_permissions.add(Permission.objects.get(
            content_type__app_label="training", codename="view_trainingversion",
        ))
        self.user.refresh_from_db()
        self.client.force_login(self.user)
        self.authenticate()
        website = reverse("training:version-publish", args=[draft.pk])
        detail = reverse("training:version-detail", args=[draft.pk])
        api_detail = reverse("api:v1:management-version-detail", args=[draft.pk])
        review = self.client.get(detail)
        revision = review.context["publication_revision"]
        self.assertContains(review, f'name="publication_revision" value="{revision}"')
        self.assertEqual(self.client.get(api_detail).data["publication_revision"], revision)
        self.assertEqual(self.client.post(website).status_code, 400)
        for invalid in ({}, {"publication_revision": "f" * 63}, {"publication_revision": 1}):
            self.assertEqual(self.client.post(self.url(draft), invalid, format="json").status_code, 400)
        lesson = Lesson.objects.get(module__training_version=draft)
        lesson.body = "Content changed after review."
        lesson.save()
        stale = {"publication_revision": revision}
        self.assertEqual(self.client.post(self.url(draft), stale, format="json").status_code, 409)
        rejected = self.client.post(website, stale)
        self.assertContains(rejected, "Reload saved draft", status_code=409)
        self.assertNotContains(rejected, 'name="publication_revision"', status_code=409)
        self.assertFalse(AuditLog.objects.filter(action="training.trainingversion.published").exists())
        fresh = self.client.get(detail).context["publication_revision"]
        self.assertNotEqual(fresh, revision)
        self.assertEqual(self.client.post(website, {"publication_revision": fresh}).status_code, 302)

    def test_publish_rejects_revised_final_without_a_duration(self):
        draft = self.ready_draft()
        final = draft.assessments.get(kind=Assessment.Kind.FINAL)
        final.time_limit_minutes = None
        final.save()
        self.authenticate()
        response = self.client.post(self.url(draft), self.publish_data(draft), format="json")
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn("examination duration", str(response.data))
        draft.refresh_from_db()
        self.assertEqual(draft.status, "DRAFT")
        self.assertFalse(draft.revised_final)
        self.assertFalse(AuditLog.objects.filter(action="training.trainingversion.published").exists())

    def test_retire_preserves_publication_and_existing_assignment_progress_and_history(self):
        self.complete_assignment()
        before = list(TrainingAssignment.objects.values())
        progress = list(LessonProgress.objects.order_by("pk").values())
        published_at, published_by = self.version.published_at, self.version.published_by_id
        self.authenticate()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.url(action="retire"), {}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["status"], "RETIRED")
        self.version.refresh_from_db()
        self.assertEqual(self.version.published_at, published_at)
        self.assertEqual(self.version.published_by_id, published_by)
        self.assertEqual(list(TrainingAssignment.objects.values()), before)
        self.assertEqual(list(LessonProgress.objects.order_by("pk").values()), progress)
        self.assertEqual(AuditLog.objects.filter(action="training.trainingversion.retired").count(), 1)

    def test_administrator_and_coordinator_keep_effective_lifecycle_authority(self):
        for name in ("Administrator", "Training Coordinator"):
            actor = get_user_model().objects.create_user(username="lifecycle-" + name.replace(" ", "-"))
            actor.groups.add(Group.objects.get(name=name))
            self.authenticate(actor)
            response = self.client.post(self.url(action="retire"), {}, format="json")
            self.assertEqual(response.status_code, 200 if name == "Administrator" else 409, response.data)

    def test_in_progress_assignment_remains_pinned_and_unchanged_after_retirement(self):
        before = list(TrainingAssignment.objects.values())
        self.authenticate()
        self.assertEqual(self.client.post(self.url(action="retire"), {}, format="json").status_code, 200)
        self.assertEqual(list(TrainingAssignment.objects.values()), before)
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.status, "IN_PROGRESS")
        self.assertEqual(self.assignment.training_version_id, self.version.pk)

    def test_anonymous_invalid_tokens_and_inactive_users_are_denied(self):
        for token in (None, "invalid"):
            self.client.credentials(**({"HTTP_AUTHORIZATION": "Bearer " + token} if token else {}))
            for action in ("publish", "retire"):
                self.assertEqual(self.client.post(self.url(action=action), {}, format="json").status_code, 401)
        self.authenticate()
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self.client.post(self.url(action="retire"), {}, format="json").status_code, 401)
        self.assertFalse(AuditLog.objects.exists())

    def test_view_add_employee_and_team_only_permissions_cannot_transition(self):
        for codename in (None, "view_trainingversion", "add_trainingversion", "assign_team_trainingassignment"):
            with self.subTest(permission=codename):
                actor = get_user_model().objects.create_user(username="no-lifecycle-" + str(codename))
                if codename:
                    actor.user_permissions.add(Permission.objects.get(content_type__app_label="training", codename=codename))
                self.authenticate(actor)
                for action in ("publish", "retire"):
                    self.assertEqual(self.client.post(self.url(action=action), {}, format="json").status_code, 403)
        self.assertFalse(AuditLog.objects.exists())

    def test_superuser_can_retire_without_business_groups(self):
        actor = get_user_model().objects.create_user(username="lifecycle-super", is_superuser=True)
        self.authenticate(actor)
        self.assertEqual(self.client.post(self.url(action="retire"), {}, format="json").status_code, 200)
        self.assertFalse(actor.groups.exists())

    def test_invalid_transitions_are_conflicts_and_do_not_emit_success(self):
        self.authenticate()
        draft = self.new_version()
        for version, action in ((self.version, "publish"), (draft, "retire")):
            response = self.client.post(self.url(version, action), self.publish_data(version) if action == "publish" else {}, format="json")
            self.assertEqual(response.status_code, 409, response.data)
            self.assertEqual(response.data["error"]["code"], "conflict")
        self.version.status = "RETIRED"
        self.version.save()
        for action in ("publish", "retire"):
            data = self.publish_data(self.version) if action == "publish" else {}
            self.assertEqual(self.client.post(self.url(action=action), data, format="json").status_code, 409)
        self.assertFalse(AuditLog.objects.exists())

    def test_failed_publication_rolls_back_status_metadata_and_audit(self):
        draft = self.new_version()
        self.authenticate()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.url(draft), self.publish_data(draft), format="json")
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn("non_field_errors", response.data["error"]["fields"])
        draft.refresh_from_db()
        self.assertEqual(draft.status, "DRAFT")
        self.assertIsNone(draft.published_at)
        self.assertIsNone(draft.published_by_id)
        self.assertFalse(AuditLog.objects.exists())

    def test_missing_modules_and_invalid_assessments_cannot_publish(self):
        draft = self.ready_draft()
        self.authenticate()
        with patch.object(Assessment, "validate_for_publication", side_effect=ValidationError("Incomplete assessment.")):
            response = self.client.post(self.url(draft), self.publish_data(draft), format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("Incomplete assessment.", str(response.data))
        self.assertFalse(AuditLog.objects.exists())

    def test_unexpected_payload_fields_and_non_objects_are_rejected(self):
        self.authenticate()
        for payload in ({"status": "DRAFT"}, {"published_by": self.employee_user.pk}, [], "retire", None):
            with self.subTest(payload=payload):
                # Explicit JSON null must not be silently converted into {} by APIClient.
                import json
                response = self.client.generic("POST", self.url(action="retire"), json.dumps(payload), content_type="application/json")
                self.assertEqual(response.status_code, 400, response.data)
        self.version.refresh_from_db()
        self.assertEqual(self.version.status, "PUBLISHED")

    def test_get_and_other_verbs_cannot_mutate_and_missing_version_is_404(self):
        self.authenticate()
        for method in ("get", "patch", "delete"):
            response = getattr(self.client, method)(self.url(action="retire"))
            self.assertEqual(response.status_code, 405)
        self.assertEqual(self.client.post("/api/v1/management/versions/999999/publish/", {"publication_revision": "0" * 64}, format="json").status_code, 404)
        self.version.refresh_from_db()
        self.assertEqual(self.version.status, "PUBLISHED")

    def test_published_and_retired_curriculum_stays_immutable(self):
        self.user.user_permissions.add(Permission.objects.get(content_type__app_label="training", codename="add_module"))
        self.authenticate()
        for retire in (False, True):
            if retire:
                self.assertEqual(self.client.post(self.url(action="retire"), {}, format="json").status_code, 200)
            response = self.client.post(f"/api/v1/management/versions/{self.version.pk}/modules/", {"title": "Forbidden", "position": 5}, format="json")
            self.assertEqual(response.status_code, 404)
            self.assertEqual(self.version.modules.count(), 1)

    def test_retirement_excludes_new_assignments_but_keeps_the_existing_pin(self):
        self.authenticate()
        self.assertEqual(self.client.post(self.url(action="retire"), {}, format="json").status_code, 200)
        self.version.refresh_from_db()
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.training_version_id, self.version.pk)
        other = Employee.objects.create(employee_code="LIFECYCLE-OTHER", display_name="Other learner",
                                        department=self.department, job_role=self.role, date_joined=self.now.date())
        with self.assertRaisesMessage(ValidationError, "published version"):
            TrainingAssignment(employee=other, training_version=self.version,
                               department_at_assignment=self.department, job_role_at_assignment=self.role,
                               assigned_by=self.user, assigned_at=self.now).full_clean()
        self.user.user_permissions.add(Permission.objects.get(
            content_type__app_label="training", codename="add_trainingassignment"))
        response = self.client.post("/api/v1/management/assignments/", {
            "employee_id": other.pk, "training_version_id": self.version.pk,
        }, format="json")
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn("training_version_id", response.data["error"]["fields"])
        self.assertFalse(TrainingAssignment.objects.filter(employee=other).exists())

    def test_outer_rollback_preserves_lifecycle_and_discards_commit_audit(self):
        with self.captureOnCommitCallbacks(execute=True):
            with self.assertRaisesMessage(RuntimeError, "abort"):
                with transaction.atomic():
                    services.transition_version(self.user, self.version.pk, publish=False)
                    raise RuntimeError("abort")
        self.version.refresh_from_db()
        self.assertEqual(self.version.status, "PUBLISHED")
        self.assertFalse(AuditLog.objects.exists())
