"""Regressions for scoped proficiency, paired evidence and development follow-ups."""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from audit.services import AuditWriteError
from config.model_test_utils import CurriculumTestCase

from . import competency_services as services
from .competency_models import DevelopmentFollowUp, TrainingCompetencyObservation
from .performance_models import Competency, JobRoleCompetencyTarget, RatingLevel, RatingScale
from .performance_services import create_evaluation, save_observations


class CompetencyDevelopmentTests(CurriculumTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.coach = get_user_model().objects.create_user(username="competency-coach", is_superuser=True)
        cls.outsider = get_user_model().objects.create_user(username="competency-outsider")
        cls.scale = RatingScale.objects.create(name="Practical demonstration")
        cls.learning = RatingLevel.objects.create(scale=cls.scale, value=1, label="Learning")
        cls.independent = RatingLevel.objects.create(scale=cls.scale, value=3, label="Independent")
        cls.competency = Competency.objects.create(name="Equipment inspection")
        cls.target = JobRoleCompetencyTarget.objects.create(
            job_role=cls.role, competency=cls.competency, expected_level=cls.independent,
        )

    def test_observation_detail_links_employee_and_assignment(self):
        record = self.record(observations="Recorded baseline")
        self.client.force_login(self.coach)
        response = self.client.get(reverse("competency:observation-detail", args=[record.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Training assignment")
        self.assertContains(response, reverse("training:assignment-detail", args=[self.assignment.pk]))

    def test_followup_detail_links_assignment_and_preserves_scope(self):
        item = services.create_followup(
            self.coach, employee_id=self.employee.pk, title="Practice review",
            objective="Review equipment handling", reviewer_id=self.coach.pk,
            interval_days=30, competency_id=self.competency.pk, assignment_id=self.assignment.pk,
        )
        self.client.force_login(self.coach)
        response = self.client.get(reverse("competency:followup-detail", args=[item.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Training assignment")
        self.assertContains(response, reverse("training:assignment-detail", args=[self.assignment.pk]))

    def record(self, *, phase="BASELINE", rating=1, evaluated_on=None, **kwargs):
        return services.record_training_observation(
            self.coach, assignment_id=self.assignment.pk, competency_id=self.competency.pk, phase=phase,
            rating=rating, evaluated_on=evaluated_on or timezone.localdate(self.now) - timedelta(days=1), **kwargs,
        )

    def test_matrix_distinguishes_missing_ratings_and_incompatible_scales(self):
        self.assertEqual(services.competency_matrix(self.employee_user)[0]["status"], "NO_EVIDENCE")
        self.assertEqual(services.competency_matrix(self.outsider, employee_id=self.employee.pk), [])

        today = timezone.localdate()
        evaluation = create_evaluation(
            self.coach, employee_id=self.employee.pk, period_start=today - timedelta(days=1), period_end=today,
        )
        item = evaluation.items.get()
        save_observations(
            self.coach, evaluation.pk,
            observations={item.pk: {"observed_value": 1, "evidence": "Staff-only notes", "remarks": ""}},
            expected_revision=evaluation.draft_revision, finalize=True, remarks="",
        )
        row = services.competency_matrix(self.employee_user)[0]
        self.assertEqual((row["status"], row["gap"], row["observed"]["evidence"]), ("GAP", 2, ""))

        replacement = RatingScale.objects.create(name="Different rubric")
        self.target.expected_level = RatingLevel.objects.create(scale=replacement, value=3, label="Independent")
        self.target.save()
        row = services.competency_matrix(self.employee_user)[0]
        self.assertEqual((row["status"], row["gap"]), ("INCOMPARABLE", None))

    def test_training_observations_require_completion_and_keep_corrections(self):
        baseline = self.record(observations="Observed before training")
        self.assertEqual(self.record(observations="Observed before training").pk, baseline.pk)
        self.assertEqual(self.assignment.attempts.count(), 0)
        with self.assertRaises(ValidationError):
            self.record(phase="POST", rating=3, evaluated_on=timezone.localdate())
        self.complete_assignment()
        post = self.record(phase="POST", rating=3, evaluated_on=timezone.localdate())
        comparison = services.training_comparison(self.employee_user, post)
        self.assertEqual(comparison["change"], 2)
        self.assertEqual(comparison["baseline"]["observations"], "")

        correction = self.record(corrects_id=baseline.pk, rating=3, observations="Corrected observation")
        baseline.refresh_from_db()
        self.assertEqual(baseline.observed_value, 1)
        self.assertEqual(correction.revision, 2)
        self.assertEqual(services.training_comparison(self.employee_user, post)["change"], 0)
        with self.assertRaises(ValidationError):
            self.record(corrects_id=baseline.pk, rating=1, observations="An obsolete revision")

    def test_subject_cannot_author_evidence_and_outsider_cannot_read_it(self):
        self.employee_user.is_superuser = True
        self.employee_user.save()
        with self.assertRaises(PermissionDenied):
            services.record_training_observation(
                self.employee_user, assignment_id=self.assignment.pk, competency_id=self.competency.pk,
                phase="BASELINE", rating=1, evaluated_on=timezone.localdate(self.now) - timedelta(days=1),
            )
        observation = self.record()
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(reverse("competency:observation-detail", args=[observation.pk])).status_code, 404)

    def test_followup_outcome_is_idempotent_authorized_and_audited(self):
        item = services.create_followup(
            self.coach, employee_id=self.employee.pk, title="Practice check", objective="Inspect under supervision.",
            reviewer_id=self.coach.pk, interval_days=30, competency_id=self.competency.pk,
        )
        self.assertEqual(item.scheduled_for, timezone.localdate() + timedelta(days=30))
        self.assertTrue(services.visible_followups(self.employee_user).filter(pk=item.pk).exists())
        self.assertFalse(services.visible_followups(self.outsider).filter(pk=item.pk).exists())
        with self.assertRaises(PermissionDenied):
            services.resolve_followup(self.employee_user, item.pk, action="complete", observations="Self review")

        values = {"action": "complete", "observations": "Completed supervised review"}
        result = services.resolve_followup(self.coach, item.pk, **values)
        self.assertEqual(result.status, DevelopmentFollowUp.Status.COMPLETED)
        self.assertEqual(services.resolve_followup(self.coach, item.pk, **values).pk, result.pk)
        self.assertEqual(services.followup_payload(self.employee_user, result)["observations"], "")
        with self.assertRaises(ValidationError):
            services.resolve_followup(self.coach, item.pk, action="cancel", observations="Conflicting outcome")
        self.assertEqual(AuditLog.objects.filter(
            action="organization.developmentfollowup.resolved", entity_id=str(item.pk),
        ).count(), 1)

    def test_failed_audit_rolls_back_training_observation(self):
        with patch.object(services, "record_event", side_effect=AuditWriteError("test-only failure")):
            with self.assertRaises(AuditWriteError):
                self.record()
        self.assertFalse(TrainingCompetencyObservation.objects.filter(assignment=self.assignment).exists())
