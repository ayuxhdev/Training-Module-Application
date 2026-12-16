from decimal import Decimal

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from assessments.models import Assessment, AssessmentQuestion
from certifications.models import Certificate
from certifications.services import issue_completed_assignment_certificate
from config.model_test_utils import CurriculumTestCase, load_pre_premium_certificate_fixture, save_historical_publication
from notifications.models import Notification
from organization.models import Employee
from training.builder_services import builder_publication_revision, publish_builder_version
from training.completion import reconcile_assignment
from training.models import Lesson, LessonProgress, Module, TrainingAssignment, TrainingVersion
from training.physical_services import (
    add_physical_participant,
    create_physical_session,
    record_physical_attendance,
    save_practical_evaluation,
)


class PhysicalQualificationTests(CurriculumTestCase):
    def setUp(self):
        self.trainer = get_user_model().objects.create_superuser(username="physical-cert-trainer")

    def physical_version(self, *, hybrid=False):
        kind = TrainingVersion.DeliveryType.HYBRID if hybrid else TrainingVersion.DeliveryType.PHYSICAL
        version = TrainingVersion.objects.create(
            training=self.training,
            version_number=2,
            title="In-person safety",
            delivery_type=kind,
            physical_delivery_notes="Bring protective clothing.",
            attendance_required=True,
            practical_evaluation_criteria="Demonstrate safe equipment handling.",
            practical_maximum_marks=Decimal("20"),
            practical_passing_marks=Decimal("15"),
            created_by=self.trainer,
        )
        if hybrid:
            module = Module.objects.create(training_version=version, title="Safety", position=1)
            lesson = Lesson.objects.create(
                module=module, title="Instructions", position=1,
                content_type=Lesson.ContentType.TEXT, body="Read the safety rules.",
            )
            final = Assessment.objects.create(training_version=version, kind=Assessment.Kind.FINAL, title="Final")
            AssessmentQuestion.objects.create(
                assessment=final, question_revision=self.revision, position=1, points=Decimal("2"),
            )
        if hybrid:
            version.status, version.published_at, version.published_by = "PUBLISHED", self.now, self.trainer
            save_historical_publication(version)
        else:
            version = publish_builder_version(
                self.trainer, version_id=version.pk, publication_revision=builder_publication_revision(version),
            )
            load_pre_premium_certificate_fixture(version)
        self.assignment = TrainingAssignment.objects.create(
            employee=self.employee, training_version=version, department_at_assignment=self.department,
            job_role_at_assignment=self.role, assigned_by=self.trainer, assigned_at=self.now,
        )
        session = create_physical_session(
            self.trainer, version.pk, scheduled_at=self.now, location="Workshop",
            trainer_id=self.trainer.pk, instructions="Use the east entrance.", remarks="Private trainer note",
        )
        participant = add_physical_participant(self.trainer, session.pk, assignment_id=self.assignment.pk)
        return version, participant

    def test_physical_certificate_needs_both_components_without_a_fake_attempt(self):
        version, participant = self.physical_version()
        self.assertEqual(version.status, TrainingVersion.Status.PUBLISHED)
        self.assertFalse(version.modules.exists())
        record_physical_attendance(self.trainer, participant.pk, attendance="PRESENT")
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.status, TrainingAssignment.Status.IN_PROGRESS)
        self.assertIsNotNone(self.assignment.started_at)
        self.assertIsNone(issue_completed_assignment_certificate(self.assignment.pk))
        save_practical_evaluation(
            self.trainer, participant.pk, marks_obtained=Decimal("15"), finalize=True,
        )

        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.status, TrainingAssignment.Status.COMPLETED)
        self.assertFalse(self.assignment.attempts.exists())
        certificate = Certificate.objects.get(assignment=self.assignment)
        self.assertIsNone(certificate.qualifying_final_attempt_id)
        self.assertEqual(certificate.qualifying_physical_participation_id, participant.pk)

        reconcile_assignment(self.assignment.pk, actor=self.trainer)
        self.assertEqual(issue_completed_assignment_certificate(self.assignment.pk).pk, certificate.pk)
        self.assertEqual(Notification.objects.filter(
            assignment=self.assignment, event_type=Notification.EventType.COMPLETED,
        ).count(), 1)

    def test_hybrid_online_pass_alone_cannot_complete_or_certify(self):
        version, participant = self.physical_version(hybrid=True)
        lesson = Lesson.objects.get(module__training_version=version)
        LessonProgress.objects.create(
            assignment=self.assignment, lesson=lesson, started_at=self.now,
            last_accessed_at=self.now, completed_at=self.now,
        )
        attempt = self.finish_attempt(assessment=version.assessments.get(kind=Assessment.Kind.FINAL))
        reconcile_assignment(self.assignment.pk, actor=self.employee_user)
        self.assignment.refresh_from_db()
        self.assertNotEqual(self.assignment.status, TrainingAssignment.Status.COMPLETED)
        self.assertFalse(Certificate.objects.filter(assignment=self.assignment).exists())

        record_physical_attendance(self.trainer, participant.pk, attendance="PRESENT")
        save_practical_evaluation(
            self.trainer, participant.pk, marks_obtained=Decimal("20"), finalize=True,
        )
        certificate = Certificate.objects.get(assignment=self.assignment)
        self.assertEqual(certificate.qualifying_final_attempt_id, attempt.pk)
        self.assertEqual(certificate.qualifying_physical_participation_id, participant.pk)

    def test_physical_details_are_owner_scoped_and_exclude_management_remarks(self):
        digital_assignment = self.assignment
        version, participant = self.physical_version()
        client = APIClient()
        url = reverse("api:v1:assignment-detail", args=[self.assignment.pk])
        self.assertEqual(client.get(url).status_code, 401)
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(self.employee_user).access_token}")
        response = client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["delivery_type"], version.delivery_type)
        self.assertEqual(response.data["modules"], [])
        details = response.data["physical"]
        self.assertFalse(details["physical_complete"])
        self.assertTrue(details["attendance_required"])
        self.assertTrue(details["practical_required"])
        self.assertEqual(len(details["sessions"]), 1)
        session = details["sessions"][0]
        self.assertEqual(session["id"], participant.session_id)
        self.assertEqual(session["instructions"], "Use the east entrance.")
        self.assertEqual(session["practical_status"], "PENDING")
        self.assertNotIn("remarks", session)
        self.assertNotIn("trainer", session)
        self.assertIsNone(client.get(
            reverse("api:v1:assignment-detail", args=[digital_assignment.pk]),
        ).data["physical"])

        other_user = get_user_model().objects.create_user(username="physical-cert-other")
        Employee.objects.create(
            user=other_user, employee_code="GN-OTHER-PHYSICAL", display_name="Other employee",
            department=self.department, job_role=self.role, date_joined=timezone.localdate(),
        )
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(other_user).access_token}")
        self.assertEqual(client.get(url).status_code, 404)
