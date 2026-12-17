from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import Mock, patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import close_old_connections, connection
from django.test import SimpleTestCase
from django.urls import resolve, reverse
from django.utils import timezone
from rest_framework.test import APIClient

from api.capabilities import can_use_mobile, mobile_capabilities
from audit.models import AuditLog
from audit.services import AuditWriteError, record_event
from config.model_test_utils import CurriculumTestCase
from notifications.models import Notification
from organization.models import Employee
from organization.performance_forms import EvaluationObservationsForm, ObservationForm, TrainingNeedReviewForm
from organization.performance_models import (
    Competency, EvaluationCompetency, JobRoleCompetencyTarget, PerformanceEvaluation, RatingLevel, RatingScale,
    TrainingCompetencyMapping, TrainingNeed,
)
from organization.performance_services import (
    EVALUATE, REVIEW, VIEW_COMPANY, VIEW_EVALUATIONS, DraftConflictError, create_evaluation, review_training_need,
    save_observations,
)
from organization.test_development_workflows import physical_training
from organization.test_performance_workflow import grant
from training.builder_services import builder_publication_revision
from training.models import TrainingAssignment, TrainingVersion
from training.permissions import TEAM_ASSIGNMENT_PERMISSION

from .performance_views import EvaluationWrite, NeedDecision, PerformanceAPI
from .training_management_services import transition_version


def url(suffix, **kwargs):
    return reverse(f"api:v1:management-performance-{suffix}", kwargs=kwargs or None)


class PerformanceAPIContractTests(SimpleTestCase):
    def test_routes_and_strict_actions(self):
        for name, kwargs in (("evaluations", {}), ("evaluation", {"pk": 1}), ("subjects", {}),
                             ("reviewers", {"employee_pk": 1}), ("needs", {}), ("need", {"pk": 1})):
            self.assertTrue(issubclass(resolve(url(name, **kwargs)).func.cls, PerformanceAPI))
        row = {"id": 10, "observed_value": 2, "evidence": "Evidence", "remarks": ""}
        valid = {"action": "save", "draft_revision": 1, "remarks": "", "observations": [row]}
        self.assertTrue(EvaluationWrite(data=valid).is_valid())
        self.assertFalse(EvaluationWrite(data={**valid, "observations": [row, row]}).is_valid())
        self.assertFalse(EvaluationWrite(data={**valid, "action": "approve"}).is_valid())
        for bad_revision in (None, 0, -1, "abc", True, False):
            with self.subTest(bad_revision=bad_revision):
                self.assertFalse(EvaluationWrite(data={**valid, "draft_revision": bad_revision}).is_valid())
        missing_rev = {"action": "save", "remarks": "", "observations": [row]}
        self.assertFalse(EvaluationWrite(data=missing_rev).is_valid())
        self.assertFalse(NeedDecision(data={"action": "approve", "training_version_id": 7}).is_valid())
        self.assertFalse(NeedDecision(data={"action": "approved"}).is_valid())
        self.assertFalse(EvaluationObservationsForm({"action": "save", "remarks": ""}).is_valid())
        self.assertFalse(EvaluationObservationsForm({"action": "save", "remarks": "", "draft_revision": 0}).is_valid())
        self.assertTrue(EvaluationObservationsForm({"action": "save", "remarks": "", "draft_revision": 2}).is_valid())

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

    def write(self, draft, *, observed=2, item_id=None, action="finalize", revision=None, remarks="Checked safely"):
        return self.client.post(url("evaluation", pk=draft["id"]), {
            "action": action,
            "draft_revision": draft["draft_revision"] if revision is None else revision,
            "remarks": remarks,
            "observations": [{"id": item_id or draft["criteria"][0]["id"], "observed_value": observed,
                              "evidence": "Observed isolation", "remarks": "Practice needed"}]}, format="json")

    def test_scoped_search_draft_and_immutable_history(self):
        subjects = self.client.get(url("subjects"), {"search": self.subject.employee_code})
        self.assertEqual([row["id"] for row in subjects.data["results"]], [self.subject.pk])
        self.assertEqual(subjects.data["results"][0]["job_role"], self.role.name)
        self.assertTrue(subjects.data["results"][0]["has_competency_targets"])
        self.assertEqual(self.create(employee_id=self.manager.pk).status_code, 404)
        self.assertEqual(self.create(employee_id=2**40).status_code, 404)
        draft = self.draft()
        self.assertEqual(draft["draft_revision"], 1)
        self.assertEqual(self.create().status_code, 400)
        self.client.force_authenticate(self.outsider)
        self.assertEqual(self.client.get(url("evaluation", pk=draft["id"])).status_code, 404)
        self.assertEqual(self.client.get(url("needs")).data["results"], [])
        self.assertEqual(self.client.get(url("needs"), {"page": 99}).data["error"]["code"], "invalid_page")
        self.client.force_authenticate(self.reviewer)
        self.assertEqual(self.client.get(url("evaluation", pk=draft["id"])).status_code, 404)
        self.client.force_authenticate(self.author)
        self.assertEqual(self.write(draft, item_id=2**40).status_code, 400)
        self.assertEqual(self.write(draft, observed=3).status_code, 400)
        saved = self.write(draft, action="save")
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.data["draft_revision"], 2)
        finalized = self.write(saved.data)
        self.assertEqual(finalized.status_code, 200, finalized.data)
        self.assertEqual(finalized.data["status"], "FINALIZED")
        self.assertEqual(finalized.data["draft_revision"], 3)
        self.assertEqual(finalized.data["criteria"][0]["gap"], 2)
        self.assertFalse(finalized.data["can_edit"])
        # Current finalized revision rejects forged draft edits (400); legitimate finalize retry stays 200.
        self.assertEqual(self.write(finalized.data, action="save", observed=4).status_code, 400)
        self.assertEqual(self.write(draft, item_id=2**40).status_code, 400)
        retried = self.write(saved.data)
        self.assertEqual(retried.status_code, 200)
        self.assertEqual(retried.data["training_need_count"], 1)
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
        self.assertEqual(approved.data["management_assignment_id"], approved.data["assignment"]["id"])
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
        self.assertIsNone(history.data["management_assignment_id"])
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

    def test_optimistic_concurrency_cross_client_stale_draft_and_audit_rollback(self):
        client_a = self.draft()
        client_b = self.client.get(url("evaluation", pk=client_a["id"])).data
        self.assertEqual(client_a["draft_revision"], 1)
        self.assertEqual(client_b["draft_revision"], 1)

        # Missing or malformed tokens cannot bypass protection.
        for bad_payload in (
            {"action": "save", "remarks": "No revision", "observations": []},
            {"action": "save", "draft_revision": "bad", "remarks": "", "observations": []},
            {"action": "save", "draft_revision": 0, "remarks": "", "observations": []},
            {"action": "save", "draft_revision": True, "remarks": "", "observations": []},
        ):
            self.assertEqual(
                self.client.post(url("evaluation", pk=client_a["id"]), bad_payload, format="json").status_code,
                400,
            )

        # Client A saves newer rating, evidence, and remarks -> revision increments to 2.
        save_a = self.write(client_a, observed=4, action="save", remarks="Device A remarks")
        self.assertEqual(save_a.status_code, 200, save_a.data)
        self.assertEqual(save_a.data["draft_revision"], 2)

        # Client B attempts stale save and stale finalization using revision 1 -> HTTP 409, no mutation or audit.
        audits_before = AuditLog.objects.count()
        stale_save = self.write(client_b, observed=2, action="save", remarks="Stale B")
        stale_finalize = self.write(client_b, observed=2, action="finalize", remarks="Stale B finalize")
        self.assertEqual(stale_save.status_code, 409)
        self.assertEqual(stale_finalize.status_code, 409)
        self.assertEqual(AuditLog.objects.count(), audits_before)

        current = self.client.get(url("evaluation", pk=client_a["id"])).data
        self.assertEqual(current["draft_revision"], 2)
        self.assertEqual(current["remarks"], "Device A remarks")
        self.assertEqual(current["criteria"][0]["observed_value"], 4)

        # Finalization audit failure rolls back observations, revision, status, and generated needs.
        def fail_finalize_audit(actor, action, *args, **kwargs):
            if action == "organization.performanceevaluation.finalized":
                raise AuditWriteError("Synthetic finalization audit failure")
            return record_event(actor, action, *args, **kwargs)

        with patch("organization.performance_services.record_event", side_effect=fail_finalize_audit):
            with self.assertRaises(AuditWriteError):
                self.write(current, observed=2, action="finalize", remarks="Failed finalize")
        after_fail = self.client.get(url("evaluation", pk=client_a["id"])).data
        self.assertEqual(after_fail["status"], "DRAFT")
        self.assertEqual(after_fail["draft_revision"], 2)
        self.assertEqual(after_fail["remarks"], "Device A remarks")
        self.assertEqual(after_fail["criteria"][0]["observed_value"], 4)
        self.assertEqual(self.client.get(url("needs"), {"evaluation_id": client_a["id"]}).data["results"], [])

        # Refreshing revision succeeds and finalizes cleanly.
        finalized = self.write(current, observed=2, action="finalize", remarks="Final remarks")
        self.assertEqual(finalized.status_code, 200, finalized.data)
        self.assertEqual(finalized.data["status"], "FINALIZED")
        self.assertEqual(finalized.data["draft_revision"], 3)

        # Competing stale finalize with different payload (even against pre-finalization revision 2) is rejected (409).
        competing = self.write(current, observed=4, action="finalize", remarks="Divergent finalize")
        self.assertEqual(competing.status_code, 409)
        # Competing stale finalize from older revision 1 is also rejected (409).
        older = self.write(client_b, observed=2, action="finalize", remarks="Checked safely")
        self.assertEqual(older.status_code, 409)

        # Legitimate idempotent finalization retry using pre-finalization revision 2 and matching payload returns 200.
        idempotent = self.write(current, observed=2, action="finalize", remarks="Final remarks")
        self.assertEqual(idempotent.status_code, 200, idempotent.data)
        self.assertEqual(idempotent.data["status"], "FINALIZED")

    def test_authorization_permissions_and_deadline_validation_boundaries(self):
        # Outsider/unauthorized user gets 404/403 before revision checks leak conflict status.
        draft = self.draft()
        self.client.force_authenticate(self.outsider)
        self.assertEqual(
            self.client.post(url("evaluation", pk=draft["id"]), {
                "action": "save", "draft_revision": 1, "remarks": "Probe", "observations": [],
            }, format="json").status_code,
            404,
        )
        # The API rejects a forged reviewer choice. The service also denies a
        # direct call when the locked nominee lacks reviewer authority.
        self.client.force_authenticate(self.author)
        rejected = self.create(reviewer_id=self.outsider.pk)
        self.assertEqual(rejected.status_code, 400, rejected.data)
        self.assertIn("reviewer", rejected.data["error"]["fields"])
        with self.assertRaises(PermissionDenied):
            create_evaluation(
                self.author, employee_id=self.subject.pk, reviewer_id=self.outsider.pk,
                period_start=self.now.date(), period_end=self.now.date(),
            )
        self.assertEqual(PerformanceEvaluation.objects.filter(employee=self.subject).count(), 1)
        # Foreign observation ID rejected without modifying existing observation.
        item = EvaluationCompetency.objects.get(evaluation_id=draft["id"])
        item.observed_value = 2
        with self.assertRaises(ValidationError):
            save_observations(
                self.author, draft["id"], expected_revision=1, remarks="",
                observations={999999: {"observed_value": 2, "evidence": "", "remarks": ""}},
            )
        eval_obj = PerformanceEvaluation.objects.get(pk=draft["id"])
        self.assertEqual(eval_obj.draft_revision, 1)

        # Finalize evaluation and verify cross-hierarchy, self-approval, deadline, and retired-version protections.
        self.client.force_authenticate(self.author)
        fin = self.write(draft, observed=2, action="finalize", remarks="Ready for review")
        self.assertEqual(fin.status_code, 200)
        need = TrainingNeed.objects.get(evaluation_item__evaluation_id=draft["id"])

        # Cross-hierarchy manager cannot view or mutate TNI.
        self.client.force_authenticate(self.outsider)
        self.assertEqual(self.client.get(url("need", pk=need.pk)).status_code, 404)
        self.assertEqual(self.client.post(url("need", pk=need.pk), {"action": "approve"}, format="json").status_code, 404)

        # Subject employee cannot self-approve even with REVIEW + VIEW_COMPANY grants.
        grant(self.subject.user, VIEW_EVALUATIONS, REVIEW, VIEW_COMPANY)
        with self.assertRaises(PermissionDenied):
            review_training_need(self.subject.user, need.pk, approve=True)

        # Past due date rejected cleanly on approval (400 / ValidationError).
        self.client.force_authenticate(self.reviewer)
        past = (timezone.localdate() - timedelta(days=2)).isoformat()
        bad_deadline = self.client.post(
            url("need", pk=need.pk), {"action": "approve", "due_date": past}, format="json",
        )
        self.assertEqual(bad_deadline.status_code, 400)
        need.refresh_from_db()
        self.assertEqual(need.status, TrainingNeed.Status.PENDING)

        # Retiring the only published version prevents approval without leaving partial state.
        grant(self.user, "training.view_trainingversion", "training.change_trainingversion")
        retired = transition_version(self.user, self.version.pk, publish=False)
        self.assertEqual(retired.status, TrainingVersion.Status.RETIRED)
        self.assertTrue(AuditLog.objects.filter(
            actor=self.user, action="training.trainingversion.retired", entity_id=str(retired.pk),
        ).exists())
        no_version = self.client.post(url("need", pk=need.pk), {"action": "approve"}, format="json")
        self.assertEqual(no_version.status_code, 400, no_version.data)
        need.refresh_from_db()
        self.assertEqual(need.status, TrainingNeed.Status.PENDING)
        self.assertIsNone(need.assignment_id)
        self.assertFalse(AuditLog.objects.filter(
            action="organization.trainingneed.reviewed", entity_id=str(need.pk),
        ).exists())

        # Publish a successor because a retired version cannot be republished.
        successor = TrainingVersion.objects.create(
            training=self.training, version_number=retired.version_number + 1, title="Safety v2",
            created_by=self.user, delivery_type=TrainingVersion.DeliveryType.PHYSICAL,
            physical_delivery_notes="Bring protective equipment.", attendance_required=True,
        )
        published = transition_version(
            self.user, successor.pk, publish=True, publication_revision=builder_publication_revision(successor),
        )
        future = (timezone.localdate() + timedelta(days=7)).isoformat()
        ok = self.client.post(url("need", pk=need.pk), {"action": "approve", "due_date": future}, format="json")
        self.assertEqual(ok.status_code, 200, ok.data)
        self.assertEqual(ok.data["assignment"]["version_id"], published.pk)
        self.assertIsNotNone(ok.data["assignment"]["due_at"])
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.training_version_id, retired.pk)


@skipUnless(connection.vendor == "mysql", "MySQL transaction concurrency tests require the test MySQL database.")
class PerformanceConcurrencyTests(SimpleTestCase):
    databases = {"default"}

    def _require_disposable_mysql(self):
        if connection.vendor != "mysql" or not str(connection.settings_dict.get("NAME", "")).startswith("test_"):
            self.skipTest("Multi-connection concurrency tests run only against disposable test_ MySQL schemas.")

    def _setup_fixture(self):
        self._require_disposable_mysql()
        from organization.models import Department, JobRole
        suffix = uuid4().hex[:8]
        users = get_user_model().objects
        author = users.create_user(username=f"conc-eval-{suffix}")
        reviewer_a = users.create_user(username=f"conc-rev-a-{suffix}", is_superuser=True)
        reviewer_b = users.create_user(username=f"conc-rev-b-{suffix}", is_superuser=True)
        subject_user = users.create_user(username=f"conc-subj-{suffix}")
        grant(author, VIEW_EVALUATIONS, EVALUATE, REVIEW, VIEW_COMPANY)
        dept = Department.objects.create(code=f"CD{suffix[:4]}", name=f"Dept {suffix}")
        role = JobRole.objects.create(code=f"CR{suffix[:4]}", name=f"Role {suffix}")
        today = timezone.localdate()
        reviewer_emp = Employee.objects.create(
            employee_code=f"CRV{suffix[:4]}", display_name="Reviewer", user=reviewer_a,
            department=dept, job_role=role, date_joined=today,
        )
        author_emp = Employee.objects.create(
            employee_code=f"CAU{suffix[:4]}", display_name="Author", user=author,
            reporting_manager=reviewer_emp, department=dept, job_role=role, date_joined=today,
        )
        subject = Employee.objects.create(
            employee_code=f"CSJ{suffix[:4]}", display_name="Subject", user=subject_user,
            reporting_manager=author_emp, department=dept, job_role=role, date_joined=today,
        )
        training, _ = physical_training(f"CT{suffix}", reviewer_a)
        scale = RatingScale.objects.create(name=f"Scale {suffix}")
        RatingLevel.objects.create(scale=scale, value=1, label="Low")
        high = RatingLevel.objects.create(scale=scale, value=3, label="High")
        comp = Competency.objects.create(name=f"Comp {suffix}")
        JobRoleCompetencyTarget.objects.create(job_role=role, competency=comp, expected_level=high)
        TrainingCompetencyMapping.objects.create(training=training, competency=comp)
        evaluation = create_evaluation(
            author, employee_id=subject.pk, reviewer_id=reviewer_a.pk,
            period_start=today - timedelta(days=30), period_end=today,
        )
        return author, reviewer_a, reviewer_b, subject, evaluation

    def _run_concurrent(self, *workers):
        barrier = Barrier(len(workers))

        def invoke(fn):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return ("ok", fn())
            except Exception as exc:  # pragma: no cover - classified by test assertions
                return ("err", exc)
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=len(workers)) as pool:
            return list(pool.map(invoke, workers))

    def test_competing_finalizations_allow_one_and_reject_divergent_stale_draft(self):
        author, _, _, subject, evaluation = self._setup_fixture()
        item = evaluation.items.get()

        def finalize_one(observed, remark):
            return save_observations(
                author, evaluation.pk, expected_revision=1, remarks=remark,
                observations={item.pk: {"observed_value": observed, "evidence": remark, "remarks": ""}},
                finalize=True,
            )

        outcomes = self._run_concurrent(
            lambda: finalize_one(1, "Thread 1"),
            lambda: finalize_one(3, "Thread 2"),
        )
        statuses = [kind for kind, _ in outcomes]
        self.assertEqual(statuses.count("ok"), 1, outcomes)
        self.assertEqual(statuses.count("err"), 1, outcomes)
        err = next(val for kind, val in outcomes if kind == "err")
        self.assertIsInstance(err, DraftConflictError)
        evaluation.refresh_from_db()
        self.assertEqual(evaluation.status, PerformanceEvaluation.Status.FINALIZED)
        self.assertEqual(evaluation.draft_revision, 2)
        self.assertEqual(
            AuditLog.objects.filter(
                action="organization.performanceevaluation.finalized", entity_id=str(evaluation.pk),
            ).count(),
            1,
        )
        expected_needs = 1 if evaluation.items.get().gap else 0
        self.assertEqual(TrainingNeed.objects.filter(evaluation_item__evaluation=evaluation).count(), expected_needs)

    def test_competing_approve_approve_creates_single_assignment_notification_and_audit(self):
        author, reviewer_a, reviewer_b, subject, evaluation = self._setup_fixture()
        item = evaluation.items.get()
        save_observations(
            author, evaluation.pk, expected_revision=1, remarks="Final",
            observations={item.pk: {"observed_value": 1, "evidence": "Gap", "remarks": ""}},
            finalize=True,
        )
        need = TrainingNeed.objects.get(evaluation_item__evaluation=evaluation)

        outcomes = self._run_concurrent(
            lambda: review_training_need(reviewer_a, need.pk, approve=True),
            lambda: review_training_need(reviewer_b, need.pk, approve=True),
        )
        self.assertEqual([kind for kind, _ in outcomes].count("ok"), 1, outcomes)
        self.assertIsInstance(next(value for kind, value in outcomes if kind == "err"), ValidationError)
        need.refresh_from_db()
        self.assertEqual(need.status, TrainingNeed.Status.APPROVED)
        self.assertEqual(TrainingAssignment.objects.filter(employee=subject).count(), 1)
        self.assertEqual(Notification.objects.filter(assignment=need.assignment).count(), 1)
        self.assertEqual(
            AuditLog.objects.filter(action="organization.trainingneed.reviewed", entity_id=str(need.pk)).count(),
            1,
        )

    def test_competing_approve_reject_leaves_single_consistent_decision(self):
        author, reviewer_a, reviewer_b, subject, evaluation = self._setup_fixture()
        item = evaluation.items.get()
        save_observations(
            author, evaluation.pk, expected_revision=1, remarks="Final",
            observations={item.pk: {"observed_value": 1, "evidence": "Gap", "remarks": ""}},
            finalize=True,
        )
        need = TrainingNeed.objects.get(evaluation_item__evaluation=evaluation)

        outcomes = self._run_concurrent(
            lambda: review_training_need(reviewer_a, need.pk, approve=True),
            lambda: review_training_need(reviewer_b, need.pk, approve=False, remarks="Not needed"),
        )
        self.assertEqual([kind for kind, _ in outcomes].count("ok"), 1, outcomes)
        self.assertIsInstance(next(value for kind, value in outcomes if kind == "err"), ValidationError)
        need.refresh_from_db()
        if need.status == TrainingNeed.Status.APPROVED:
            self.assertEqual(TrainingAssignment.objects.filter(employee=subject).count(), 1)
            self.assertEqual(Notification.objects.filter(assignment=need.assignment).count(), 1)
        else:
            self.assertEqual(need.status, TrainingNeed.Status.REJECTED)
            self.assertIsNone(need.assignment_id)
            self.assertEqual(TrainingAssignment.objects.filter(employee=subject).count(), 0)
        self.assertEqual(
            AuditLog.objects.filter(action="organization.trainingneed.reviewed", entity_id=str(need.pk)).count(),
            1,
        )
