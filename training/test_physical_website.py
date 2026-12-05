from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client
from django.urls import reverse

from config.model_test_utils import CurriculumTestCase

from .models import PhysicalTrainingParticipant, PhysicalTrainingSession, TrainingAssignment, TrainingVersion
from .physical_services import add_physical_participant, create_physical_session


class PhysicalTrainingWebsiteTests(CurriculumTestCase):
    def setUp(self):
        user_model = get_user_model()
        self.manager = user_model.objects.create_superuser(username="physical-website-manager")
        self.trainer = user_model.objects.create_user(username="physical-website-trainer")
        self.trainer.user_permissions.add(Permission.objects.get(
            content_type__app_label="training", codename="record_physical_attendance",
        ))
        self.version = TrainingVersion.objects.create(
            training=self.training, title="In-person safety", version_number=2, created_by=self.manager,
            delivery_type=TrainingVersion.DeliveryType.PHYSICAL,
            physical_delivery_notes="Bring protective clothing.", attendance_required=True,
        )
        self.version.status = TrainingVersion.Status.PUBLISHED
        self.version.published_at = self.now
        self.version.published_by = self.manager
        self.version.save()
        self.assignment = TrainingAssignment.objects.create(
            employee=self.employee, training_version=self.version, department_at_assignment=self.department,
            job_role_at_assignment=self.role, assigned_at=self.now, assigned_by=self.manager,
        )
        self.session = self.schedule("Workshop")
        self.participant = add_physical_participant(self.manager, self.session.pk, assignment_id=self.assignment.pk)

    def schedule(self, location, trainer=None):
        return create_physical_session(
            self.manager, self.version.pk, scheduled_at=self.now, location=location,
            trainer_id=(trainer or self.trainer).pk,
        )

    def test_trainer_records_attendance_only_for_their_session(self):
        other = self.schedule("Other location", trainer=self.manager)
        self.client.force_login(self.trainer)
        self.assertContains(
            self.client.get(reverse("training:physical-session-list")), "Workshop",
        )
        self.assertEqual(
            self.client.get(reverse("training:physical-session-detail", args=[other.pk])).status_code, 404,
        )
        forged = reverse("training:physical-attendance", args=[other.pk, self.participant.pk])
        self.assertEqual(self.client.post(forged, {"attendance": "PRESENT"}).status_code, 404)
        unauthorised_status = reverse("training:physical-session-status", args=[self.session.pk])
        self.assertEqual(self.client.post(unauthorised_status, {"status": "CANCELLED"}).status_code, 403)

        attendance = reverse("training:physical-attendance", args=[self.session.pk, self.participant.pk])
        self.assertEqual(self.client.post(attendance, {"attendance": "PRESENT"}).status_code, 302)
        self.participant.refresh_from_db()
        self.assignment.refresh_from_db()
        self.assertEqual(self.participant.attendance, PhysicalTrainingParticipant.Attendance.PRESENT)
        self.assertEqual(self.assignment.status, TrainingAssignment.Status.COMPLETED)

    def test_schedule_and_participant_list_require_explicit_permissions_and_csrf(self):
        schedule = reverse("training:physical-session-create")
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.manager)
        self.assertContains(client.get(schedule), "Schedule physical training")
        self.assertEqual(client.post(schedule, {}).status_code, 403)
        self.client.force_login(self.employee_user)
        self.assertEqual(self.client.get(schedule).status_code, 403)
        self.assertEqual(
            self.client.get(reverse("training:physical-session-detail", args=[self.session.pk])).status_code, 404,
        )
        self.assertEqual(PhysicalTrainingSession.objects.filter(training_version=self.version).count(), 1)

    def test_manager_rejects_assignment_for_another_version_and_preserves_participant(self):
        unrelated = TrainingAssignment.objects.filter(employee=self.employee).exclude(pk=self.assignment.pk).get()
        self.client.force_login(self.manager)
        response = self.client.post(
            reverse("training:physical-participant-add", args=[self.session.pk]), {"assignment": unrelated.pk},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(list(self.session.participants.values_list("pk", flat=True)), [self.participant.pk])
