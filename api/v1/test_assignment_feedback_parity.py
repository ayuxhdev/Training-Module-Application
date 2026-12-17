"""REST contracts for management assignment, role preview, and feedback review."""

from types import SimpleNamespace
from unittest.mock import Mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import SimpleTestCase, TestCase
from django.urls import resolve, reverse
from rest_framework.test import APIClient

from api.capabilities import mobile_capabilities
from config.model_test_utils import CurriculumTestCase
from organization.models import Employee
from training.delivery_models import TrainingFeedbackSubmission
from training.models import RoleTrainingRequirement, TrainingAssignment
from training.physical_services import record_physical_attendance
from training.test_delivery_workflows import delivery_setup

from .assignment_monitoring_views import AssignmentDirectoryQuery, ManagedAssignmentDetailView
from .development_serializers import FeedbackSerializer
from .feedback_review_views import FeedbackReviewQuery
from .role_requirement_serializers import RoleBatchInputSerializer


class AssignmentFeedbackContractTests(SimpleTestCase):
    def test_scope_identifiers_and_versioned_routes(self):
        self.assertFalse(AssignmentDirectoryQuery(data={"employee_id": 2**63}).is_valid())
        self.assertFalse(FeedbackReviewQuery(data={"session_id": 0}).is_valid())
        self.assertFalse(RoleBatchInputSerializer(data={"expected_updated_at": "invalid"}).is_valid())
        missing_revision = RoleBatchInputSerializer(data={})
        self.assertFalse(missing_revision.is_valid())
        self.assertIn("expected_updated_at", missing_revision.errors)
        self.assertTrue(
            RoleBatchInputSerializer(data={"expected_updated_at": "2026-01-01T00:00:00Z"}).is_valid()
        )
        path = reverse("api:v1:management-assignment-detail", kwargs={"pk": 12})
        self.assertIs(resolve(path).func.cls, ManagedAssignmentDetailView)
        self.assertNotIn("post", ManagedAssignmentDetailView.http_method_names)

    def test_feedback_review_requires_the_effective_review_permission(self):
        scopes = {"training.view_company_training_feedback"}
        groups = Mock()
        groups.filter.return_value.exists.return_value = False
        actor = SimpleNamespace(
            pk=12, is_active=True, is_authenticated=True, groups=groups,
            has_perm=lambda permission: permission in scopes,
        )
        self.assertNotIn("feedback_review", mobile_capabilities(actor))
        scopes.add("training.review_training_feedback")
        self.assertIn("feedback_review", mobile_capabilities(actor))

    def test_feedback_transport_uses_the_authorized_pinned_question_count(self):
        answers = {str(index + 1): 3 for index in range(41)}
        allowed = FeedbackSerializer(data={"answers": answers}, context={"question_count": 41})
        self.assertTrue(allowed.is_valid(), allowed.errors)
        over_limit = FeedbackSerializer(data={"answers": answers}, context={"question_count": 40})
        self.assertFalse(over_limit.is_valid())


class FeedbackReviewAPITests(TestCase):
    def test_answer_detail_and_filtered_summary_require_effective_scope(self):
        operator, learner, assignment, session, participant, _, question = delivery_setup(feedback=True)
        record_physical_attendance(operator, participant.pk, attendance="PRESENT")
        client = APIClient()
        client.force_authenticate(learner)
        submit_url = reverse("api:v1:development:feedback", kwargs={"pk": assignment.pk})
        payload = {"answers": {str(question.pk): 4}}
        response = client.post(submit_url, payload, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        feedback = TrainingFeedbackSubmission.objects.get(assignment=assignment)
        self.assertEqual(client.post(submit_url, payload, format="json").data["id"], feedback.pk)
        self.assertEqual(client.post(submit_url, {"answers": {str(question.pk): 3}}, format="json").status_code, 400)
        reviewer = get_user_model().objects.create_user(username="mobile-feedback-reviewer")
        reviewer.user_permissions.add(Permission.objects.get(codename="review_training_feedback"))
        group = Group.objects.create(name="Mobile company feedback")
        group.permissions.add(Permission.objects.get(codename="view_company_training_feedback"))
        route = reverse("api:v1:management-feedback-review-detail", kwargs={"pk": feedback.pk})
        queue = reverse("api:v1:management-feedback-reviews")
        client.force_authenticate(reviewer)
        self.assertEqual(client.get(route).status_code, 404)
        self.assertEqual(client.get(queue).data["results"], [])
        reviewer.groups.add(group)
        client.force_authenticate(get_user_model().objects.get(pk=reviewer.pk))
        response = client.get(route)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["responses"][0]["answer"], 4)
        self.assertEqual(response.data["employee"], assignment.employee.display_name)
        self.assertIsNone(response.data["management_assignment_id"])
        query = {"training_version_id": assignment.training_version_id, "session_id": session.pk}
        results = client.get(queue, query)
        self.assertEqual(results.data["summary"]["submission_count"], 1)
        self.assertEqual(results.data["summary"]["questions"][0]["counts"], {"4": 1})
        self.assertEqual(client.get(queue, {**query, "session_id": session.pk + 1}).data["results"], [])
        self.assertEqual(client.post(route, {}, format="json").status_code, 405)
        client.force_authenticate(learner)
        self.assertEqual(client.get(route).status_code, 403)


class RoleBatchPreviewAPITests(CurriculumTestCase):
    def test_company_assigner_can_preview_without_configuration_and_stale_apply_is_rejected(self):
        user = get_user_model().objects.create_user(username="mobile-batch-only")
        user.user_permissions.add(Permission.objects.get(codename="add_trainingassignment"))
        owner = get_user_model().objects.create_user(username="mobile-role-owner", is_superuser=True)
        requirement = RoleTrainingRequirement.objects.create(
            job_role=self.role, training_version=self.version, due_in_days=30, created_by=owner,
        )
        candidate = Employee.objects.create(
            employee_code="ROLE-PREVIEW", display_name="Preview employee", department=self.department,
            job_role=self.role, date_joined=self.employee.date_joined,
        )
        client = APIClient()
        client.force_authenticate(user)
        self.assertEqual(client.get(reverse("api:v1:management-role-requirements")).status_code, 403)
        preview = client.get(reverse("api:v1:management-role-requirement-preview", kwargs={"pk": requirement.pk}))
        self.assertEqual(preview.status_code, 200, preview.data)
        self.assertEqual(preview.data["eligible_count"], 1)
        outcomes = {row["id"]: row["outcome"] for row in preview.data["results"]}
        self.assertEqual(outcomes[self.employee.pk], "ALREADY_ASSIGNED")
        self.assertEqual(outcomes[candidate.pk], "ELIGIBLE")
        self.assertFalse(TrainingAssignment.objects.filter(employee=candidate).exists())
        stale_revision = preview.data["requirement"]["updated_at"]
        client.force_authenticate(owner)
        update = client.patch(reverse("api:v1:management-role-requirement-detail", kwargs={"pk": requirement.pk}), {
            "due_in_days": 10, "expected_updated_at": stale_revision,
        }, format="json")
        self.assertEqual(update.status_code, 200, update.data)
        client.force_authenticate(user)
        route = reverse("api:v1:management-role-requirement-assign", kwargs={"pk": requirement.pk})
        self.assertEqual(client.post(route, {"expected_updated_at": stale_revision}, format="json").status_code, 409)
        self.assertFalse(TrainingAssignment.objects.filter(employee=candidate).exists())
        fresh = client.post(route, {"expected_updated_at": update.data["updated_at"]}, format="json")
        self.assertEqual(fresh.status_code, 200, fresh.data)
        self.assertEqual(fresh.data["created_count"], 1)
