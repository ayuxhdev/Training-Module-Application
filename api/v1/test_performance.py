from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import SimpleTestCase
from django.urls import resolve, reverse
from rest_framework.test import APIClient

from api.capabilities import can_use_mobile, mobile_capabilities
from audit.models import AuditLog
from audit.services import AuditWriteError, record_event
from config.model_test_utils import CurriculumTestCase
from notifications.models import Notification
from organization.models import Employee
from organization.performance_forms import ObservationForm, TrainingNeedReviewForm
from organization.performance_models import Competency, JobRoleCompetencyTarget, RatingLevel, RatingScale, TrainingCompetencyMapping
from organization.performance_services import EVALUATE, REVIEW, VIEW_COMPANY, VIEW_EVALUATIONS
from organization.test_performance_workflow import grant
from training.models import TrainingAssignment
from training.permissions import TEAM_ASSIGNMENT_PERMISSION

from .performance_views import EvaluationWrite, NeedDecision, PerformanceAPI


def url(suffix, **kwargs):
    return reverse(f"api:v1:management-performance-{suffix}", kwargs=kwargs or None)


class PerformanceAPIContractTests(SimpleTestCase):
    def test_routes_and_strict_actions(self):
        for name, kwargs in (("evaluations", {}), ("evaluation", {"pk": 1}), ("subjects", {}),
                             ("reviewers", {"employee_pk": 1}), ("needs", {}), ("need", {"pk": 1})):
            self.assertTrue(issubclass(resolve(url(name, **kwargs)).func.cls, PerformanceAPI))
        row = {"id": 10, "observed_value": 2, "evidence": "Evidence", "remarks": ""}
        valid = {"action": "save", "remarks": "", "observations": [row]}
        self.assertTrue(EvaluationWrite(data=valid).is_valid())
        self.assertFalse(EvaluationWrite(data={**valid, "observations": [row, row]}).is_valid())
        self.assertFalse(EvaluationWrite(data={**valid, "action": "approve"}).is_valid())
        self.assertFalse(NeedDecision(data={"action": "approve", "training_version_id": 7}).is_valid())
        self.assertFalse(NeedDecision(data={"action": "approved"}).is_valid())

    def test_only_view_permission_admits_roleless_performance_account(self):
        for permissions, allowed in (({EVALUATE, REVIEW}, False), ({VIEW_EVALUATIONS}, True)):
            actor = SimpleNamespace(pk=10, is_authenticated=True, is_active=True,
                                    groups=Mock(), has_perm=lambda permission: permission in permissions)
            actor.groups.filter.return_value.exists.return_value = False
            self.assertEqual("performance_reviews" in mobile_capabilities(actor), allowed)
            self.assertEqual(can_use_mobile(actor), allowed)

    def test_website_forms_validate_snapshot_rating_and_rejection_fields_offline(self):
        item = SimpleNamespace(pk=8, observed_value=None, evidence="", remarks="",
                               rating_options=[{"value": 2, "label": "Learning"}, {"value": 4, "label": "Independent"}])
        self.assertTrue(ObservationForm({"competency-8-observed_value": 2}, item=item).is_valid())
        self.assertFalse(ObservationForm({"competency-8-observed_value": 3}, item=item).is_valid())
        self.assertFalse(TrainingNeedReviewForm({"action": "reject"}).is_valid())
        self.assertFalse(TrainingNeedReviewForm({"action": "reject", "remarks": "Wrong need", "due_date": "2026-12-18"}).is_valid())


class PerformanceAPITests(CurriculumTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        users = get_user_model().objects
        cls.author = users.create_user(username="performance-author")
        cls.reviewer = users.create_user(username="performance-reviewer")
        cls.outsider = users.create_user(username="performance-outsider")
        for actor in (cls.author, cls.reviewer, cls.outsider):
            actor.groups.add(Group.objects.get(name="Manager"))
        grant(cls.author, VIEW_EVALUATIONS, EVALUATE, REVIEW)
        grant(cls.outsider, VIEW_EVALUATIONS, EVALUATE)
        group = Group.objects.create(name="Mobile performance reviewers")
        for permission in (VIEW_EVALUATIONS, REVIEW, TEAM_ASSIGNMENT_PERMISSION):
            app, codename = permission.split(".", 1)
            group.permissions.add(Permission.objects.get(content_type__app_label=app, codename=codename))
        cls.reviewer.groups.add(group)
        placement = {"department": cls.department, "job_role": cls.role, "date_joined": cls.now.date()}
        reviewer = Employee.objects.create(employee_code="PERF-R", display_name="Reviewer", user=cls.reviewer, **placement)
        cls.manager = Employee.objects.create(employee_code="PERF-M", display_name="Evaluator", user=cls.author,
                                              reporting_manager=reviewer, **placement)
        subject_user = users.create_user(username="performance-subject")
        cls.subject = Employee.objects.create(employee_code="PERF-S", display_name="Subject", user=subject_user,
                                              reporting_manager=cls.manager, **placement)
        scale = RatingScale.objects.create(name="Shop skills")
        RatingLevel.objects.create(scale=scale, value=2, label="Learning")
        target = RatingLevel.objects.create(scale=scale, value=4, label="Independent")
        skill = Competency.objects.create(name="Isolation")
        JobRoleCompetencyTarget.objects.create(job_role=cls.role, competency=skill, expected_level=target)
        TrainingCompetencyMapping.objects.create(training=cls.training, competency=skill)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.author)

    def create(self, **overrides):
        return self.client.post(url("evaluations"), {"employee_id": self.subject.pk, "reviewer_id": self.reviewer.pk,
            "period_start": "2026-01-01", "period_end": "2026-06-30", **overrides}, format="json")

    def draft(self):
        response = self.create()
        self.assertEqual(response.status_code, 201, response.data)
        return response.data

    def write(self, draft, *, observed=2, item_id=None, action="finalize"):
        return self.client.post(url("evaluation", pk=draft["id"]), {"action": action, "remarks": "Checked safely",
            "observations": [{"id": item_id or draft["criteria"][0]["id"], "observed_value": observed,
                              "evidence": "Observed isolation", "remarks": "Practice needed"}]}, format="json")

    def test_scoped_search_draft_and_immutable_history(self):
        subjects = self.client.get(url("subjects"), {"search": self.subject.employee_code})
        self.assertEqual([row["id"] for row in subjects.data["results"]], [self.subject.pk])
        self.assertEqual(self.create(employee_id=self.manager.pk).status_code, 404)
        self.assertEqual(self.create(employee_id=2**40).status_code, 404)
        draft = self.draft()
        self.assertEqual(self.create().status_code, 400)
        self.client.force_authenticate(self.outsider)
        self.assertEqual(self.client.get(url("evaluation", pk=draft["id"])).status_code, 404)
        self.assertEqual(self.client.get(url("needs")).data["results"], [])
        self.client.force_authenticate(self.reviewer)
        self.assertEqual(self.client.get(url("evaluation", pk=draft["id"])).status_code, 404)
        self.client.force_authenticate(self.author)
        self.assertEqual(self.write(draft, item_id=2**40).status_code, 400)
        self.assertEqual(self.write(draft, observed=3).status_code, 400)
        self.assertEqual(self.write(draft, action="save").status_code, 200)
        finalized = self.write(draft)
        self.assertEqual(finalized.status_code, 200, finalized.data)
        self.assertEqual(finalized.data["status"], "FINALIZED")
        self.assertEqual(finalized.data["criteria"][0]["gap"], 2)
        self.assertFalse(finalized.data["can_edit"])
        self.assertEqual(self.write(draft, action="save", observed=4).status_code, 400)
        self.assertEqual(self.write(draft, item_id=2**40).status_code, 400)
        self.assertEqual(self.write(draft).data["training_need_count"], 1)
        self.assertEqual(AuditLog.objects.filter(action="organization.performanceevaluation.finalized").count(), 1)

    def test_reviewer_approval_rollback_and_idempotent_assignment(self):
        draft = self.draft()
        self.assertEqual(self.write(draft).status_code, 200)
        listed = self.client.get(url("needs"), {"evaluation_id": draft["id"]}).data["results"]
        detail = url("need", pk=listed[0]["id"])
        self.assertEqual(self.client.post(detail, {"action": "approve"}, format="json").status_code, 403)
        self.client.force_authenticate(self.reviewer)
        self.assertTrue(self.client.get(detail).data["can_approve"])
        self.assertEqual(self.client.post(detail, {"action": "reject"}, format="json").status_code, 400)
        def fail_need_audit(actor, action, *args, **kwargs):
            if action == "organization.trainingneed.reviewed":
                raise AuditWriteError("Injected audit failure")
            return record_event(actor, action, *args, **kwargs)
        with patch("organization.performance_services.record_event", side_effect=fail_need_audit):
            with self.assertRaises(AuditWriteError):
                self.client.post(detail, {"action": "approve"}, format="json")
        self.assertEqual(self.client.get(detail).data["status"], "PENDING")
        self.assertFalse(TrainingAssignment.objects.filter(employee=self.subject).exists())
        approved = self.client.post(detail, {"action": "approve"}, format="json")
        repeated = self.client.post(detail, {"action": "approve"}, format="json")
        self.assertEqual(approved.status_code, 200, approved.data)
        self.assertEqual(repeated.status_code, 200, repeated.data)
        self.assertEqual(approved.data["assignment"], repeated.data["assignment"])
        self.assertEqual(approved.data["assignment"]["version_id"], self.version.pk)
        self.assertEqual(TrainingAssignment.objects.filter(employee=self.subject).count(), 1)
        self.assertEqual(Notification.objects.filter(assignment_id=approved.data["assignment"]["id"]).count(), 1)
        self.assertEqual(AuditLog.objects.filter(action="organization.trainingneed.reviewed").count(), 1)
        changed = self.client.post(detail, {"action": "reject", "remarks": "Change decision"}, format="json")
        self.assertEqual(changed.status_code, 400)
        company_viewer = get_user_model().objects.create_user(username="performance-company-viewer")
        grant(company_viewer, VIEW_EVALUATIONS, VIEW_COMPANY)
        self.client.force_authenticate(company_viewer)
        history = self.client.get(detail)
        self.assertEqual(history.status_code, 200, history.data)
        self.assertEqual(history.data["assignment"], {
            "due_at": approved.data["assignment"]["due_at"],
            "version_number": self.version.version_number,
            "version_title": self.version.title,
        })

    def test_rejection_is_audited_without_an_assignment(self):
        draft = self.draft()
        self.assertEqual(self.write(draft).status_code, 200)
        self.client.force_authenticate(self.reviewer)
        needs = self.client.get(url("needs"), {"employee_id": self.subject.pk, "status": "PENDING"}).data["results"]
        self.assertEqual(len(needs), 1)
        endpoint = url("need", pk=needs[0]["id"])
        rejected = self.client.post(endpoint, {"action": "reject", "remarks": "Covered by another course."}, format="json")
        self.assertEqual(rejected.status_code, 200, rejected.data)
        self.assertEqual(rejected.data["status"], "REJECTED")
        self.assertIsNone(rejected.data["assignment"])
        self.assertFalse(rejected.data["can_reject"])
        self.assertEqual(rejected.data["review_remarks"], "Covered by another course.")
        self.assertFalse(TrainingAssignment.objects.filter(employee=self.subject).exists())
        self.assertEqual(AuditLog.objects.filter(action="organization.trainingneed.reviewed").count(), 1)
