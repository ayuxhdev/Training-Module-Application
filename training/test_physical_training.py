"""A6 regressions for persisted requirements and authorized physical evidence."""

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.utils import timezone

from assessments.models import (
    Assessment, AssessmentAttempt, AssessmentQuestion, AttemptAnswer, Question, QuestionOption, QuestionRevision,
)
from audit.models import AuditLog
from audit.services import AuditWriteError
from certifications.models import Certificate
from config.model_test_utils import load_pre_premium_certificate_fixture, save_historical_publication
from notifications.models import Notification
from organization.models import Department, Employee, JobRole

from .completion import reconcile_assignment
from .models import Lesson, LessonProgress, Module, Training, TrainingAssignment, TrainingVersion
from .physical_services import (
    add_physical_participant, create_physical_session, learner_physical_status, manageable_physical_sessions,
    record_physical_attendance, save_practical_evaluation, set_physical_session_status,
)


class PhysicalTrainingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.admin = users.create_user(username="physical-admin", is_superuser=True)
        cls.trainer = users.create_user(username="physical-trainer")
        cls.outsider = users.create_user(username="other-physical-trainer")
        cls.learner = users.create_user(username="physical-learner")
        permissions = Permission.objects.filter(
            content_type__app_label="training",
            codename__in=["record_physical_attendance", "record_practical_evaluation"],
        )
        for actor in (cls.trainer, cls.outsider, cls.learner):
            actor.user_permissions.add(*permissions)
        cls.department = Department.objects.create(code="PHY", name="Physical training")
        cls.role = JobRole.objects.create(code="TECH", name="Technician")
        cls.employee = Employee.objects.create(
            employee_code="A6-001", display_name="Physical learner", department=cls.department,
            job_role=cls.role, date_joined=timezone.localdate(), user=cls.learner,
        )
        cls.training = Training.objects.create(code="PHY", catalog_title="Practical training", created_by=cls.admin)

    def make_version(self, *, hybrid=False, practical=False, attendance=True):
        version = TrainingVersion.objects.create(
            training=self.training, version_number=self.training.versions.count() + 1, title="Physical training",
            created_by=self.admin, delivery_type="HYBRID" if hybrid else "PHYSICAL",
            physical_delivery_notes="Bring protective equipment.", attendance_required=attendance,
            practical_evaluation_criteria="Demonstrate the procedure." if practical else "",
            practical_maximum_marks=Decimal("20.00") if practical else None,
            practical_passing_marks=Decimal("12.00") if practical else None,
        )
        return version

    def publish(self, version):
        version.status = version.Status.PUBLISHED
        version.published_by = self.admin
        version.published_at = timezone.now()
        version.save()

    def assign(self, version):
        return TrainingAssignment.objects.create(
            training_version=version, employee=self.employee, assigned_by=self.admin,
            department_at_assignment=self.department, job_role_at_assignment=self.role,
        )

    def session(self, version, *, trainer=None, when=None):
        return create_physical_session(
            self.admin, version.pk, trainer_id=(trainer or self.trainer).pk, location="Training room",
            scheduled_at=when or timezone.now() - timedelta(hours=1), instructions="Use the side door.",
        )

    def enroll(self, session, assignment):
        return add_physical_participant(self.admin, session.pk, assignment_id=assignment.pk)

    def test_physical_publication_requires_complete_configuration(self):
        version = self.make_version(attendance=False)
        with self.assertRaisesMessage(ValidationError, "Require attendance, practical evaluation, or both."):
            self.publish(version)
        version.practical_evaluation_criteria = "Demonstrate the procedure."
        version.practical_maximum_marks = Decimal("10.00")
        version.practical_passing_marks = Decimal("11.00")
        with self.assertRaisesMessage(ValidationError, "cannot exceed maximum marks"):
            self.publish(version)
        version.practical_passing_marks = Decimal("9.00")
        self.publish(version)
        version.practical_passing_marks = Decimal("5.00")
        with self.assertRaises(ValidationError):
            version.save()

    def test_qualifying_attendance_completes_retired_assignment_and_issues_certificate_once(self):
        version = self.make_version()
        self.publish(version)
        load_pre_premium_certificate_fixture(version)
        assignment = self.assign(version)
        version.status = version.Status.RETIRED
        version.save()
        participant = self.enroll(self.session(version), assignment)
        stale = type(participant).objects.select_related("assignment").get(pk=participant.pk)
        self.assertEqual(stale.assignment.status, assignment.Status.ASSIGNED)

        first = record_physical_attendance(self.trainer, participant.pk, attendance="PRESENT")
        retry = record_physical_attendance(self.trainer, participant.pk, attendance="PRESENT")
        assignment.refresh_from_db()
        self.assertEqual(assignment.status, assignment.Status.COMPLETED)
        self.assertEqual(first.attendance_recorded_at, retry.attendance_recorded_at)
        certificate = Certificate.objects.get(assignment=assignment)
        self.assertEqual(certificate.qualifying_physical_participation_id, participant.pk)
        self.assertIsNone(certificate.qualifying_final_attempt_id)
        self.assertEqual(Notification.objects.filter(assignment=assignment, event_type="COMPLETED").count(), 1)
        self.assertEqual(AuditLog.objects.filter(action="training.physical_attendance.recorded").count(), 1)

        stale.attendance = "ABSENT"
        stale.attendance_by = self.trainer
        stale.attendance_recorded_at = timezone.now()
        with self.assertRaises(ValidationError):
            stale.save()
        with self.assertRaises(ValidationError):
            set_physical_session_status(self.admin, participant.session_id, status="CANCELLED")

    def test_duplicate_enrollment_is_idempotent_and_cross_version_is_rejected(self):
        version = self.make_version()
        self.publish(version)
        assignment = self.assign(version)
        session = self.session(version)
        self.assertEqual(self.enroll(session, assignment).pk, self.enroll(session, assignment).pk)
        self.assertEqual(AuditLog.objects.filter(action="training.physical_participant.added").count(), 1)

        other_version = self.make_version()
        self.publish(other_version)
        with self.assertRaisesMessage(ValidationError, "does not belong"):
            self.enroll(self.session(other_version), assignment)

    def test_assigned_trainer_scope_and_self_recording_protection(self):
        version = self.make_version(practical=True)
        self.publish(version)
        assignment = self.assign(version)
        participant = self.enroll(self.session(version), assignment)
        self.assertFalse(manageable_physical_sessions(self.outsider).exists())
        with self.assertRaises(PermissionDenied):
            record_physical_attendance(self.outsider, participant.pk, attendance="PRESENT")
        self_owned = self.enroll(self.session(version, trainer=self.learner), assignment)
        with self.assertRaises(PermissionDenied):
            record_physical_attendance(self.learner, self_owned.pk, attendance="PRESENT")
        with self.assertRaises(PermissionDenied):
            save_practical_evaluation(self.learner, self_owned.pk, marks_obtained=Decimal("15"), finalize=True)

    def test_pending_and_cross_session_practical_marks_never_complete(self):
        version = self.make_version(practical=True)
        self.publish(version)
        load_pre_premium_certificate_fixture(version)
        assignment = self.assign(version)
        first = self.enroll(self.session(version), assignment)
        second = self.enroll(self.session(version), assignment)
        record_physical_attendance(self.trainer, first.pk, attendance="PRESENT")
        save_practical_evaluation(self.trainer, first.pk, marks_obtained=Decimal("12"), remarks="Trainer-only feedback.")
        save_practical_evaluation(self.trainer, second.pk, marks_obtained=Decimal("20"), finalize=True)
        with self.assertRaisesMessage(ValidationError, "configured maximum"):
            save_practical_evaluation(self.trainer, first.pk, marks_obtained=Decimal("20.01"), finalize=True)
        assignment.refresh_from_db()
        self.assertEqual(assignment.status, assignment.Status.IN_PROGRESS)
        self.assertFalse(Certificate.objects.filter(assignment=assignment).exists())
        physical = learner_physical_status(assignment)
        self.assertFalse(physical["physical_complete"])
        self.assertEqual([item["practical_status"] for item in physical["sessions"]], ["PENDING", "FINALIZED"])
        self.assertNotIn("Trainer-only feedback.", str(physical))

        save_practical_evaluation(self.trainer, first.pk, marks_obtained=Decimal("11.99"), finalize=True)
        self.assertFalse(Certificate.objects.filter(assignment=assignment).exists())
        save_practical_evaluation(self.trainer, first.pk, marks_obtained=Decimal("12"), finalize=True)
        self.assertEqual(
            Certificate.objects.get(assignment=assignment).qualifying_physical_participation_id, first.pk,
        )

    def test_future_evidence_and_audit_failure_are_not_persisted(self):
        version = self.make_version()
        self.publish(version)
        assignment = self.assign(version)
        future = self.enroll(self.session(version, when=timezone.now() + timedelta(days=1)), assignment)
        with self.assertRaisesMessage(ValidationError, "only after the session starts"):
            record_physical_attendance(self.trainer, future.pk, attendance="PRESENT")

        participant = self.enroll(self.session(version), assignment)
        with patch("training.physical_services.record_event", side_effect=AuditWriteError("Required audit failed.")):
            with self.assertRaises(AuditWriteError):
                record_physical_attendance(self.trainer, participant.pk, attendance="PRESENT")
        participant.refresh_from_db()
        self.assertEqual(participant.attendance, participant.Attendance.NOT_RECORDED)
        self.assertFalse(Certificate.objects.filter(assignment=assignment).exists())

    def test_passing_the_online_final_still_requires_physical_evidence(self):
        version = self.make_version(hybrid=True)
        module = Module.objects.create(training_version=version, title="Read", position=1)
        lesson = Lesson.objects.create(module=module, title="Directions", content_type="TEXT", body="Instructions.", position=1)
        question = Question.objects.create(code="A6-HYBRID", topic="Physical safety", created_by=self.admin)
        revision = QuestionRevision.objects.create(
            question=question, revision_number=1, prompt="Wear safety boots?", created_by=self.admin,
        )
        correct = QuestionOption.objects.create(question_revision=revision, text="Yes", position=1, is_correct=True)
        QuestionOption.objects.create(question_revision=revision, text="No", position=2)
        revision.status = "FROZEN"
        revision.frozen_at = timezone.now()
        revision.save()
        final = Assessment.objects.create(training_version=version, title="Online final", kind="FINAL")
        item = AssessmentQuestion.objects.create(assessment=final, question_revision=revision, position=1)
        version.status, version.published_at, version.published_by = "PUBLISHED", timezone.now(), self.admin
        save_historical_publication(version)
        assignment = self.assign(version)
        now = timezone.now()
        LessonProgress.objects.create(
            assignment=assignment, lesson=lesson, started_at=now, last_accessed_at=now, completed_at=now,
        )
        attempt = AssessmentAttempt.objects.create(
            assignment=assignment, assessment=final, attempt_number=1, started_at=now,
            maximum_points=item.points, pass_percentage_snapshot=final.pass_percentage,
        )
        AttemptAnswer.objects.create(
            attempt=attempt, assessment_question=item, presented_position=1, selected_option=correct,
            answered_at=now, points_possible=item.points, points_awarded=item.points, is_correct=True,
        )
        attempt.status = "SUBMITTED"
        attempt.submitted_at = timezone.now()
        attempt.score_points = item.points
        attempt.passed = True
        attempt.save()
        reconcile_assignment(assignment.pk, actor=self.learner)
        assignment.refresh_from_db()
        self.assertEqual(assignment.status, assignment.Status.ASSIGNED)
        self.assertFalse(Certificate.objects.filter(assignment=assignment).exists())

        participant = self.enroll(self.session(version), assignment)
        record_physical_attendance(self.trainer, participant.pk, attendance="PRESENT")
        certificate = Certificate.objects.get(assignment=assignment)
        self.assertEqual(certificate.qualifying_final_attempt_id, attempt.pk)
        self.assertEqual(certificate.qualifying_physical_participation_id, participant.pk)
