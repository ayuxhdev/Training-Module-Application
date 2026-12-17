"""Phase A5 website workflow and historical performance visibility."""

from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import Client
from django.urls import reverse

from config.model_test_utils import CurriculumTestCase
from training.models import TrainingAssignment

from .models import Employee, JobRole
from .performance_services import save_observations
from .performance_models import (
    Competency,
    JobRoleCompetencyTarget,
    PerformanceEvaluation,
    RatingLevel,
    RatingScale,
    TrainingCompetencyMapping,
    TrainingNeed,
)


class PerformanceWebsiteTests(CurriculumTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        users = get_user_model().objects
        cls.evaluator = users.create_user(username="a5-evaluator", is_superuser=True)
        cls.reviewer = users.create_user(username="a5-reviewer", is_superuser=True)
        cls.subject = Employee.objects.create(
            employee_code="A5-SUBJECT", display_name="Performance subject",
            department=cls.department, job_role=cls.role, date_joined=cls.employee.date_joined,
        )
        cls.scale = RatingScale.objects.create(name="Site proficiency")
        cls.observed = RatingLevel.objects.create(scale=cls.scale, value=1, label="Developing")
        cls.expected = RatingLevel.objects.create(scale=cls.scale, value=3, label="Independent")
        cls.competency = Competency.objects.create(name="Site safety")
        JobRoleCompetencyTarget.objects.create(
            job_role=cls.role, competency=cls.competency, expected_level=cls.expected,
        )
        TrainingCompetencyMapping.objects.create(training=cls.training, competency=cls.competency)

    def start_evaluation(self, *, evaluator=None):
        self.client.force_login(evaluator or self.evaluator)
        response = self.client.post(reverse("organization:performance-evaluation-create"), {
            "employee": self.subject.pk,
            "period_start": date(2026, 1, 1).isoformat(),
            "period_end": date(2026, 2, 1).isoformat(),
        })
        self.assertEqual(response.status_code, 302)
        return PerformanceEvaluation.objects.get(employee=self.subject)

    def finalize(self, evaluation):
        item = evaluation.items.get()
        detail = reverse("organization:performance-evaluation", args=[evaluation.pk])
        response = self.client.post(detail, {
            "draft_revision": evaluation.draft_revision,
            "remarks": "Confidential notes for the review",
            "action": "finalize",
            f"competency-{item.pk}-observed_value": self.observed.value,
            f"competency-{item.pk}-evidence": "Synthetic observation evidence",
            f"competency-{item.pk}-remarks": "",
        })
        self.assertEqual(response.status_code, 302)
        evaluation.refresh_from_db()
        self.assertEqual(evaluation.status, PerformanceEvaluation.Status.FINALIZED)
        return item.training_needs.get()

    def create_manager(self, name):
        user = get_user_model().objects.create_user(username=name)
        user.groups.add(Group.objects.get(name="Manager"))
        user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="organization",
            codename__in=["view_employee", "view_performanceevaluation", "evaluate_employees", "review_training_needs"],
        ))
        return Employee.objects.create(
            employee_code=name.upper(), display_name=name, user=user,
            department=self.department, job_role=self.role, date_joined=self.employee.date_joined,
        )

    def test_approval_creates_one_assignment_and_repeat_is_safe(self):
        evaluation = self.start_evaluation()
        need = self.finalize(evaluation)
        review = reverse("organization:performance-need", args=[need.pk])

        author = self.client.get(review)
        self.assertContains(author, "Training recommendation")
        self.assertNotContains(author, "Record review")
        self.assertEqual(self.client.post(review, {"action": "approve"}).status_code, 403)

        self.client.force_login(self.reviewer)
        self.assertContains(self.client.get(review), "Approve and assign")
        for _ in range(2):
            self.assertRedirects(self.client.post(review, {"action": "approve"}), review)
        need.refresh_from_db()
        self.assertEqual(need.status, TrainingNeed.Status.APPROVED)
        self.assertEqual(need.assignment.employee_id, self.subject.pk)
        self.assertEqual(need.assignment.training_version_id, self.version.pk)
        self.assertEqual(TrainingAssignment.objects.filter(employee=self.subject).count(), 1)

    def test_rejection_requires_explanation_and_does_not_assign(self):
        need = self.finalize(self.start_evaluation())
        review = reverse("organization:performance-need", args=[need.pk])
        self.client.force_login(self.reviewer)
        self.assertContains(
            self.client.post(review, {"action": "reject"}),
            "Enter a reason for rejecting this training need.",
        )
        self.assertRedirects(self.client.post(review, {
            "action": "reject", "remarks": "Already addressed through approved coaching.",
        }), review)
        need.refresh_from_db()
        self.assertEqual(need.status, TrainingNeed.Status.REJECTED)
        self.assertIsNone(need.assignment_id)

    def test_reporting_change_does_not_transfer_performance_history(self):
        prior = self.create_manager("a5-prior-manager")
        incoming = self.create_manager("a5-new-manager")
        self.subject.reporting_manager = prior
        self.subject.save()
        evaluation = self.start_evaluation(evaluator=prior.user)
        need = self.finalize(evaluation)
        detail = reverse("organization:performance-evaluation", args=[evaluation.pk])
        need_detail = reverse("organization:performance-need", args=[need.pk])
        profile = reverse("organization:employee-detail", args=[self.subject.pk])
        self.assertContains(self.client.get(detail), "Synthetic observation evidence")
        self.assertContains(self.client.get(profile), detail)

        self.subject.reporting_manager = incoming
        self.subject.save()
        for user in (prior.user, incoming.user):
            with self.subTest(user=user.pk):
                self.client.force_login(user)
                self.assertEqual(self.client.get(detail).status_code, 404)
                self.assertEqual(self.client.get(need_detail).status_code, 404)
        self.assertNotContains(self.client.get(profile), detail)
        self.assertNotContains(self.client.get(profile), need_detail)

    def test_configuration_readiness_reports_authoritative_prerequisites(self):
        self.client.force_login(self.evaluator)
        response = self.client.get(reverse("organization:performance-configuration"))
        self.assertEqual(response.status_code, 200)
        readiness = {item["key"]: item for item in response.context["readiness"]}
        self.assertTrue(readiness["rating-scales"]["complete"])
        self.assertTrue(readiness["rating-levels"]["complete"])
        self.assertTrue(readiness["competencies"]["complete"])
        self.assertTrue(readiness["role-targets"]["complete"])
        self.assertTrue(readiness["training-mappings"]["complete"])
        self.assertContains(response, "Setup readiness")
        self.assertContains(response, "Configure")

    def test_evaluation_create_explains_missing_job_role_targets(self):
        empty_role = JobRole.objects.create(code="A5-NO-TARGET", name="Role without targets")
        employee = Employee.objects.create(
            employee_code="A5-NO-TARGET", display_name="No target employee",
            department=self.department, job_role=empty_role, date_joined=self.employee.date_joined,
        )
        self.client.force_login(self.evaluator)
        response = self.client.get(
            reverse("organization:performance-evaluation-create"),
            {"employee": employee.pk},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Missing competency targets")
        self.assertContains(response, "Configure job-role targets")

    def test_training_needs_empty_state_distinguishes_missing_finalization_and_mappings(self):
        self.client.force_login(self.evaluator)
        mapping = TrainingCompetencyMapping.objects.get(training=self.training, competency=self.competency)
        mapping.is_active = False
        mapping.save()
        response = self.client.get(reverse("organization:performance-needs"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No finalized employee evaluations")
        self.assertContains(response, "No active competency-to-training mappings")

    def test_recommendation_detail_shows_gap_relationship_and_review_access(self):
        need = self.finalize(self.start_evaluation())
        detail = reverse("organization:performance-need", args=[need.pk])
        self.client.force_login(self.reviewer)
        response = self.client.get(detail)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Expected level")
        self.assertContains(response, "Observed level")
        self.assertContains(response, "Identified gap")
        self.assertContains(response, "Approve and assign")

    def test_evaluation_posts_require_csrf_and_configuration_requires_permission(self):
        self.client.force_login(self.employee_user)
        config = reverse("organization:performance-configuration")
        self.assertEqual(self.client.get(config).status_code, 403)
        self.assertEqual(self.client.get(reverse("organization:performance-evaluations")).status_code, 403)

        client = Client(enforce_csrf_checks=True)
        client.force_login(self.evaluator)
        response = client.post(reverse("organization:performance-evaluation-create"), {
            "employee": self.subject.pk, "period_start": "2026-01-01", "period_end": "2026-02-01",
        })
        self.assertEqual(response.status_code, 403)
        self.assertFalse(PerformanceEvaluation.objects.filter(employee=self.subject).exists())

    def test_website_rejects_stale_and_missing_draft_revision_and_preserves_newer_data(self):
        evaluation = self.start_evaluation()
        item = evaluation.items.get()
        detail = reverse("organization:performance-evaluation", args=[evaluation.pk])

        # Website loads hidden draft_revision=1 cleanly.
        initial = self.client.get(detail)
        self.assertContains(initial, 'name="draft_revision" value="1"')

        # Another client (e.g. Android API / service) updates draft_revision to 2.
        save_observations(
            self.evaluator,
            evaluation.pk,
            expected_revision=1,
            remarks="Newer saved evaluation remarks",
            observations={
                item.pk: {
                    "observed_value": self.expected.value,
                    "evidence": "Newer authoritative evidence",
                    "remarks": "Newer competency note",
                },
            },
            finalize=False,
        )

        # Website post carrying stale revision 1 fails with HTTP 409 and preserves newer DB values.
        stale = self.client.post(detail, {
            "draft_revision": 1,
            "remarks": "Stale website remarks",
            "action": "finalize",
            f"competency-{item.pk}-observed_value": self.observed.value,
            f"competency-{item.pk}-evidence": "Stale website evidence",
            f"competency-{item.pk}-remarks": "",
        })
        self.assertEqual(stale.status_code, 409)
        self.assertContains(stale, "Reload evaluation", status_code=409)
        evaluation.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual(evaluation.status, PerformanceEvaluation.Status.DRAFT)
        self.assertEqual(evaluation.draft_revision, 2)
        self.assertEqual(evaluation.remarks, "Newer saved evaluation remarks")
        self.assertEqual(item.observed_value, self.expected.value)
        self.assertEqual(item.evidence, "Newer authoritative evidence")

        # Omitted draft_revision cannot bypass protection on website form.
        missing = self.client.post(detail, {
            "remarks": "Missing revision post",
            "action": "save",
            f"competency-{item.pk}-observed_value": self.observed.value,
            f"competency-{item.pk}-evidence": "",
            f"competency-{item.pk}-remarks": "",
        })
        self.assertEqual(missing.status_code, 200)
        evaluation.refresh_from_db()
        self.assertEqual(evaluation.draft_revision, 2)
        self.assertEqual(evaluation.remarks, "Newer saved evaluation remarks")

        # Reloading picks up draft_revision=2 and finalizes cleanly.
        refreshed = self.client.get(detail)
        self.assertContains(refreshed, 'name="draft_revision" value="2"')
        ok = self.client.post(detail, {
            "draft_revision": 2,
            "remarks": "Verified refreshed finalize",
            "action": "finalize",
            f"competency-{item.pk}-observed_value": self.observed.value,
            f"competency-{item.pk}-evidence": "Refreshed evidence",
            f"competency-{item.pk}-remarks": "",
        })
        self.assertRedirects(ok, detail)
        evaluation.refresh_from_db()
        self.assertEqual(evaluation.status, PerformanceEvaluation.Status.FINALIZED)
        self.assertEqual(evaluation.draft_revision, 3)

        # Late stale post against now-finalized record also fails with HTTP 409.
        late = self.client.post(detail, {
            "draft_revision": 1,
            "remarks": "Very stale save",
            "action": "save",
            f"competency-{item.pk}-observed_value": self.expected.value,
            f"competency-{item.pk}-evidence": "Overwrite attempt",
            f"competency-{item.pk}-remarks": "",
        })
        self.assertEqual(late.status_code, 409)
        evaluation.refresh_from_db()
        self.assertEqual(evaluation.remarks, "Verified refreshed finalize")
