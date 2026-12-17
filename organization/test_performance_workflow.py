"""Focused A5 MySQL regressions for evaluation history and training need review."""

from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError

from audit.models import AuditLog
from audit.services import AuditWriteError, record_event
from config.model_test_utils import CurriculumTestCase
from notifications.models import Notification
from training.models import Training, TrainingAssignment
from training.permissions import TEAM_ASSIGNMENT_PERMISSION

from .models import Employee
from .performance_models import (
    Competency, JobRoleCompetencyTarget, PerformanceEvaluation, RatingLevel, RatingScale,
    TrainingCompetencyMapping, TrainingNeed,
)
from .performance_services import (
    EVALUATE, REVIEW, VIEW_EVALUATIONS, create_evaluation, review_training_need, save_observations,
    visible_evaluations, visible_training_needs,
)


def grant(user, *permissions):
    for permission in permissions:
        app_label, codename = permission.split(".", 1)
        user.user_permissions.add(Permission.objects.get(content_type__app_label=app_label, codename=codename))


class PerformanceWorkflowTests(CurriculumTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        users = get_user_model().objects
        cls.company = users.create_user(username="a5-company", is_superuser=True)
        manager_group = Group.objects.get(name="Manager")
        cls.reviewer = users.create_user(username="a5-reviewer")
        cls.evaluator = users.create_user(username="a5-evaluator")
        cls.new_manager = users.create_user(username="a5-incoming")
        for user in (cls.reviewer, cls.evaluator, cls.new_manager):
            user.groups.add(manager_group)
        grant(cls.reviewer, VIEW_EVALUATIONS, REVIEW, TEAM_ASSIGNMENT_PERMISSION)
        grant(cls.evaluator, VIEW_EVALUATIONS, EVALUATE, REVIEW)
        grant(cls.new_manager, VIEW_EVALUATIONS, EVALUATE, REVIEW)

        def employee(code, user, manager=None):
            return Employee.objects.create(
                employee_code=code, display_name=code, user=user, reporting_manager=manager,
                department=cls.department, job_role=cls.role, date_joined=cls.employee.date_joined,
            )

        cls.review_manager = employee("A5-REVIEWER", cls.reviewer)
        cls.eval_manager = employee("A5-EVALUATOR", cls.evaluator, cls.review_manager)
        cls.incoming = employee("A5-INCOMING", cls.new_manager)
        cls.subject_user = users.create_user(username="a5-subject")
        cls.subject = employee("A5-SUBJECT", cls.subject_user, cls.eval_manager)
        cls.scale = RatingScale.objects.create(name="Practical proficiency")
        cls.learning = RatingLevel.objects.create(scale=cls.scale, value=2, label="Learning")
        cls.proficient = RatingLevel.objects.create(scale=cls.scale, value=4, label="Independent")
        cls.competency = Competency.objects.create(name="Machine isolation", description="Identify energy sources.")
        cls.target = JobRoleCompetencyTarget.objects.create(
            job_role=cls.role, competency=cls.competency, expected_level=cls.proficient,
        )
        TrainingCompetencyMapping.objects.create(training=cls.training, competency=cls.competency)

    def create_reviewable_evaluation(self, **kwargs):
        arguments = {
            "employee_id": self.subject.pk, "period_start": date(2026, 1, 1), "period_end": date(2026, 6, 30),
            "reviewer_id": self.reviewer.pk,
        }
        arguments.update(kwargs)
        return create_evaluation(self.evaluator, **arguments)

    def finalize(self, evaluation, observed=2):
        evaluation.refresh_from_db()
        expected_revision = (
            evaluation.draft_revision - 1
            if evaluation.status == PerformanceEvaluation.Status.FINALIZED
            else evaluation.draft_revision
        )
        return save_observations(
            self.evaluator, evaluation.pk, remarks="Evaluation completed",
            expected_revision=expected_revision, finalize=True,
            observations={
                item.pk: {"observed_value": observed, "evidence": "Observed a supervised demonstration.", "remarks": ""}
                for item in evaluation.items.all()
            },
        )

    def test_criteria_and_levels_are_snapshotted_and_finalized_records_cannot_change(self):
        evaluation = self.create_reviewable_evaluation()
        self.competency.description = "Updated guidance for future evaluations."
        self.competency.save()
        self.scale.name = "Replacement rubric"
        self.scale.save()
        self.learning.label = "Entered recently"
        self.learning.save()
        self.target.expected_level = self.learning
        self.target.save()

        with self.assertRaises(ValidationError):
            self.finalize(evaluation, observed=3)

        finalized = self.finalize(evaluation)
        item = finalized.items.get()
        self.assertEqual(item.competency_description_snapshot, "Identify energy sources.")
        self.assertEqual(item.scale_name_snapshot, "Practical proficiency")
        self.assertEqual(item.expected_value, 4)
        self.assertEqual(item.observed_label, "Learning")
        self.assertEqual(item.gap, 2)
        self.assertEqual(finalized.status, PerformanceEvaluation.Status.FINALIZED)
        self.assertEqual(item.training_needs.get().training, self.training)
        item.observed_value = 4
        with self.assertRaises(ValidationError):
            item.save()
        finalized.remarks = "Overwritten"
        with self.assertRaises(ValidationError):
            finalized.save()

    def test_incomplete_finalization_rolls_back_without_recommendations(self):
        evaluation = self.create_reviewable_evaluation()
        with self.assertRaises(ValidationError):
            save_observations(
                self.evaluator, evaluation.pk, observations={}, remarks="Incomplete",
                expected_revision=evaluation.draft_revision, finalize=True,
            )
        evaluation.refresh_from_db()
        self.assertEqual(evaluation.status, PerformanceEvaluation.Status.DRAFT)
        self.assertFalse(TrainingNeed.objects.filter(evaluation_item__evaluation=evaluation).exists())

    def test_retries_reuse_a_single_training_assignment_and_notification(self):
        extra = Competency.objects.create(name="Equipment inspection")
        JobRoleCompetencyTarget.objects.create(job_role=self.role, competency=extra, expected_level=self.proficient)
        TrainingCompetencyMapping.objects.create(training=self.training, competency=extra)
        evaluation = self.create_reviewable_evaluation()
        self.finalize(evaluation)
        self.finalize(evaluation)
        needs = list(visible_training_needs(self.reviewer).order_by("pk"))
        self.assertEqual(len(needs), 2)

        first = review_training_need(self.reviewer, needs[0].pk, approve=True)
        repeated = review_training_need(self.reviewer, first.pk, approve=True)
        second = review_training_need(self.reviewer, needs[1].pk, approve=True)

        self.assertEqual(first.reviewed_at, repeated.reviewed_at)
        self.assertEqual(first.assignment_id, second.assignment_id)
        self.assertEqual(first.assignment.training_version_id, self.version.pk)
        self.assertEqual(TrainingAssignment.objects.filter(employee=self.subject).count(), 1)
        self.assertEqual(Notification.objects.filter(assignment=first.assignment).count(), 1)
        self.assertEqual(AuditLog.objects.filter(
            action="training.trainingassignment.created", entity_id=str(first.assignment_id),
        ).count(), 1)

    def test_deactivated_mappings_and_no_gap_do_not_generate_recommendations(self):
        inactive_training = Training.objects.create(
            code="A5-ARCHIVED", catalog_title="Archived instruction", is_active=False, created_by=self.user,
        )
        TrainingCompetencyMapping.objects.create(training=inactive_training, competency=self.competency)
        evaluation = self.create_reviewable_evaluation()
        self.finalize(evaluation)
        self.assertEqual(list(visible_training_needs(self.reviewer).values_list("training_id", flat=True)), [
            self.training.pk,
        ])
        next_evaluation = self.create_reviewable_evaluation(
            period_start=date(2026, 7, 1), period_end=date(2026, 12, 31),
        )
        self.finalize(next_evaluation, observed=4)
        self.assertFalse(next_evaluation.items.get().training_needs.exists())

    def test_reporting_change_does_not_reveal_history_to_new_manager(self):
        evaluation = self.create_reviewable_evaluation()
        self.assertFalse(visible_evaluations(self.reviewer).filter(pk=evaluation.pk).exists())
        self.finalize(evaluation)
        self.assertTrue(visible_evaluations(self.evaluator).filter(pk=evaluation.pk).exists())
        self.assertTrue(visible_evaluations(self.reviewer).filter(pk=evaluation.pk).exists())
        self.subject.reporting_manager = self.incoming
        self.subject.save()
        for manager in (self.new_manager, self.evaluator, self.reviewer):
            self.assertFalse(visible_evaluations(manager).filter(pk=evaluation.pk).exists())
        self.assertTrue(visible_evaluations(self.company).filter(pk=evaluation.pk).exists())

    def test_self_evaluation_self_approval_and_assignment_scope_are_denied(self):
        grant(self.subject_user, VIEW_EVALUATIONS, EVALUATE)
        with self.assertRaises(PermissionDenied):
            create_evaluation(
                self.subject_user, employee_id=self.subject.pk,
                period_start=date(2026, 1, 1), period_end=date(2026, 6, 30),
            )
        evaluation = self.finalize(self.create_reviewable_evaluation())
        need = evaluation.items.get().training_needs.get()
        with self.assertRaises(PermissionDenied):
            review_training_need(self.evaluator, need.pk, approve=True)
        # The same request-level user object has its old grants cached.
        self.reviewer.has_perm(TEAM_ASSIGNMENT_PERMISSION)
        self.reviewer.groups.remove(Group.objects.get(name="Manager"))
        with self.assertRaises(PermissionDenied):
            review_training_need(self.reviewer, need.pk, approve=True)
        need.refresh_from_db()
        self.assertEqual(need.status, TrainingNeed.Status.PENDING)
        self.assertFalse(TrainingAssignment.objects.filter(employee=self.subject).exists())

    def test_unrelated_duplicate_assignment_is_not_adopted_or_reassigned(self):
        evaluation = self.finalize(self.create_reviewable_evaluation())
        need = evaluation.items.get().training_needs.get()
        existing = TrainingAssignment.objects.create(
            employee=self.subject, training_version=self.version, assigned_by=self.company,
            department_at_assignment=self.department, job_role_at_assignment=self.role,
        )
        with self.assertRaises(ValidationError):
            review_training_need(self.reviewer, need.pk, approve=True)
        need.refresh_from_db()
        self.assertEqual(need.status, TrainingNeed.Status.PENDING)
        self.assertEqual(list(TrainingAssignment.objects.filter(employee=self.subject)), [existing])
        self.assertFalse(Notification.objects.filter(assignment=existing).exists())

    def test_audit_failure_rolls_back_review_assignment_and_notification(self):
        evaluation = self.finalize(self.create_reviewable_evaluation())
        need = evaluation.items.get().training_needs.get()

        def fail_review(actor, action, target, **kwargs):
            if action == "organization.trainingneed.reviewed":
                raise AuditWriteError("Synthetic audit failure.")
            return record_event(actor, action, target, **kwargs)

        with patch("organization.performance_services.record_event", side_effect=fail_review):
            with self.assertRaises(AuditWriteError):
                review_training_need(self.reviewer, need.pk, approve=True)
        need.refresh_from_db()
        self.assertEqual(need.status, TrainingNeed.Status.PENDING)
        self.assertIsNone(need.assignment_id)
        self.assertFalse(TrainingAssignment.objects.filter(employee=self.subject).exists())
        self.assertFalse(Notification.objects.filter(employee=self.subject).exists())
