"""Combined completion and certificate regressions for the revised final exam."""

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.utils import timezone

from assessments.exam_services import finalize_review, get_attempt, save_answers, start_attempt
from assessments.models import Assessment, AssessmentAttempt, AssessmentQuestion, Question, QuestionRevision
from certifications.models import Certificate
from config.model_test_utils import CurriculumTestCase, load_pre_premium_certificate_fixture
from training.models import Lesson, LessonProgress, Module, TrainingAssignment, TrainingVersion
from training.physical_services import add_physical_participant, create_physical_session, record_physical_attendance


class RevisedExamQualificationTests(CurriculumTestCase):
    def setUp(self):
        self.reviewer = get_user_model().objects.create_superuser(username="a7-exam-reviewer")

    def publish_exam(self, *, hybrid, descriptive):
        self.exam_version = TrainingVersion.objects.create(
            training=self.training, version_number=2, title="Revised safety exam", created_by=self.reviewer,
            delivery_type=TrainingVersion.DeliveryType.HYBRID if hybrid else TrainingVersion.DeliveryType.DIGITAL,
            physical_delivery_notes="Bring protective equipment." if hybrid else "",
            attendance_required=hybrid,
        )
        module = Module.objects.create(training_version=self.exam_version, title="Instructions", position=1)
        lesson = Lesson.objects.create(
            module=module, title="Safety instructions", position=1, content_type=Lesson.ContentType.TEXT,
            body="Follow the safety protocol.",
        )
        self.exam = Assessment.objects.create(
            training_version=self.exam_version, kind=Assessment.Kind.FINAL, title="Final exam",
            max_attempts=3, pass_percentage=Decimal("100"), time_limit_minutes=10,
            shuffle_questions=True, shuffle_options=True,
        )
        self.objective = AssessmentQuestion.objects.create(
            assessment=self.exam, question_revision=self.revision, position=1, points=Decimal("1"),
        )
        if descriptive:
            question = Question.objects.create(code="A7-CERT-WRITTEN", created_by=self.reviewer)
            written = QuestionRevision.objects.create(
                question=question, revision_number=1, question_type=QuestionRevision.QuestionType.DESCRIPTIVE,
                prompt="Explain the steps for safe isolation.", created_by=self.reviewer,
            )
            written.status = QuestionRevision.Status.FROZEN
            written.frozen_at = self.now
            written.save()
            self.descriptive = AssessmentQuestion.objects.create(
                assessment=self.exam, question_revision=written, position=2, points=Decimal("5"),
                evaluation_criteria="Correctly identify the isolation and verification steps.",
                minimum_passing_points=Decimal("3"),
            )
        self.exam_version.status = TrainingVersion.Status.PUBLISHED
        self.exam_version.published_at = self.now
        self.exam_version.published_by = self.reviewer
        self.exam_version.save()
        self.assertTrue(self.exam_version.revised_final)
        load_pre_premium_certificate_fixture(self.exam_version)
        self.assertFalse(self.version.revised_final)

        self.exam_assignment = TrainingAssignment.objects.create(
            employee=self.employee, training_version=self.exam_version, department_at_assignment=self.department,
            job_role_at_assignment=self.role, assigned_by=self.reviewer, assigned_at=self.now,
        )
        LessonProgress.objects.create(
            assignment=self.exam_assignment, lesson=lesson, started_at=self.now,
            last_accessed_at=self.now, completed_at=self.now,
        )

    def expire_with_saved_answers(self, answers):
        attempt, _ = start_attempt(self.employee_user, self.exam_assignment.pk, self.exam.pk)
        save_answers(self.employee_user, attempt.pk, revision=attempt.response_version, answers=answers)
        with patch("assessments.exam_services.timezone.now", return_value=attempt.deadline_at):
            return get_attempt(self.employee_user, attempt.pk)

    def test_digital_deadline_pass_qualifies_using_saved_answers(self):
        self.publish_exam(hybrid=False, descriptive=False)
        attempt = self.expire_with_saved_answers({str(self.objective.pk): self.correct_option.pk})
        self.assertEqual(attempt.status, AssessmentAttempt.Status.EXPIRED)
        self.assertTrue(attempt.passed)
        self.exam_assignment.refresh_from_db()
        self.assertEqual(self.exam_assignment.status, TrainingAssignment.Status.COMPLETED)
        certificate = Certificate.objects.get(assignment=self.exam_assignment)
        self.assertEqual(certificate.qualifying_final_attempt_id, attempt.pk)
        self.assertIsNone(certificate.qualifying_physical_participation_id)

    def test_hybrid_pending_mark_and_missing_attendance_independently_block_certificate(self):
        self.publish_exam(hybrid=True, descriptive=True)
        attempt = self.expire_with_saved_answers({
            str(self.objective.pk): self.correct_option.pk,
            str(self.descriptive.pk): "Isolate and verify the equipment.",
        })
        self.assertEqual(attempt.status, AssessmentAttempt.Status.PENDING_REVIEW)
        self.assertFalse(Certificate.objects.filter(assignment=self.exam_assignment).exists())

        answer = attempt.answers.get(assessment_question=self.descriptive)
        finalized_at = attempt.deadline_at + timedelta(seconds=1)
        with patch("assessments.exam_services.timezone.now", return_value=finalized_at):
            outcome = finalize_review(
                self.reviewer, attempt.pk, grades={answer.pk: {"marks": Decimal("4"), "remarks": "Verified."}},
            )
            self.assertTrue(outcome.passed)
            self.assertFalse(Certificate.objects.filter(assignment=self.exam_assignment).exists())
            session = create_physical_session(
                self.reviewer, self.exam_version.pk, trainer_id=self.reviewer.pk,
                scheduled_at=self.now, location="Workshop",
            )
            participation = add_physical_participant(self.reviewer, session.pk, assignment_id=self.exam_assignment.pk)
            record_physical_attendance(self.reviewer, participation.pk, attendance="PRESENT")

        certificate = Certificate.objects.get(assignment=self.exam_assignment)
        self.assertEqual(certificate.qualifying_final_attempt_id, attempt.pk)
        self.assertEqual(certificate.qualifying_physical_participation_id, participation.pk)
