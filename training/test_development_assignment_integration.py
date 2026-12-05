"""A9.2 regressions at existing assignment and notification boundaries."""

from datetime import timedelta

from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from config.model_test_utils import CurriculumTestCase
from notifications.models import Notification
from notifications.services import create_development_followup_notification
from organization.competency_models import DevelopmentFollowUp
from organization.development_models import TrainingPrerequisite

from .models import RoleTrainingRequirement, Training, TrainingAssignment, TrainingVersion
from .prerequisites import configure_prerequisite


class DevelopmentAssignmentIntegrationTests(CurriculumTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.user.is_superuser = True
        cls.user.save(update_fields=["is_superuser"])
        cls.target = Training.objects.create(code="A9.2-TARGET", catalog_title="Target", created_by=cls.user)
        cls.target_version = TrainingVersion.objects.create(
            training=cls.target, version_number=1, title="In-person target", created_by=cls.user,
            delivery_type=TrainingVersion.DeliveryType.PHYSICAL,
            physical_delivery_notes="Bring personal protective equipment.", attendance_required=True,
        )
        cls.target_version.status = TrainingVersion.Status.PUBLISHED
        cls.target_version.published_by = cls.user
        cls.target_version.published_at = timezone.now()
        cls.target_version.save()

    def assign_target(self):
        return TrainingAssignment.objects.create(
            employee=self.employee, training_version=self.target_version, assigned_by=self.user,
            job_role_at_assignment=self.role, department_at_assignment=self.department,
        )

    def test_new_assignment_requires_evidence_and_existing_assignment_stays_pinned(self):
        existing = self.assign_target()
        configure_prerequisite(self.user, self.target.pk, self.training.pk)
        existing.refresh_from_db()
        self.assertEqual(existing.status, TrainingAssignment.Status.ASSIGNED)
        self.assertEqual(existing.training_version_id, self.target_version.pk)
        existing.status = TrainingAssignment.Status.CANCELLED
        existing.cancelled_at = timezone.now()
        existing.cancellation_reason = "Synthetic test"
        existing.save()
        existing.status = TrainingAssignment.Status.ASSIGNED
        existing.cancelled_at = None
        existing.cancellation_reason = ""
        with self.assertRaisesMessage(ValidationError, "has not completed"):
            existing.save()
        self.complete_assignment()
        existing.save()
        existing.refresh_from_db()
        self.assertEqual(existing.status, TrainingAssignment.Status.ASSIGNED)

    def test_mandatory_requirement_and_prerequisite_conflict_is_rejected_in_both_orders(self):
        role_requirement = RoleTrainingRequirement.objects.create(
            job_role=self.role, training_version=self.target_version, created_by=self.user,
        )
        with self.assertRaisesMessage(ValidationError, "Mandatory role training"):
            configure_prerequisite(self.user, self.target.pk, self.training.pk)
        self.assertFalse(TrainingPrerequisite.objects.filter(training=self.target).exists())
        role_requirement.is_active = False
        role_requirement.save()
        configure_prerequisite(self.user, self.target.pk, self.training.pk)
        role_requirement.is_active = True
        with self.assertRaisesMessage(ValidationError, "Mandatory role training"):
            role_requirement.save()
        role_requirement.refresh_from_db()
        self.assertFalse(role_requirement.is_active)

    def test_unlinked_followup_notice_stays_private_and_legacy_android_serialization_safe(self):
        self.employee_user.groups.add(Group.objects.get(name="Employee"))
        item = DevelopmentFollowUp.objects.create(
            employee=self.employee, reviewer=self.user, created_by=self.user,
            title="Private detailed objective", objective="Confidential observation",
            scheduled_for=timezone.localdate() + timedelta(days=7),
        )
        notice, created = create_development_followup_notification(item)
        self.assertTrue(created)
        repeated, recreated = create_development_followup_notification(item)
        self.assertEqual(repeated.pk, notice.pk)
        self.assertFalse(recreated)
        self.assertIsNone(notice.assignment_id)

        website = Client()
        website.force_login(self.employee_user)
        inbox = website.get(reverse("notifications:inbox"))
        self.assertContains(inbox, "A development follow-up was scheduled")
        self.assertNotContains(inbox, "Confidential observation")
        self.assertNotContains(inbox, "Private detailed objective")

        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(self.employee_user).access_token}")
        response = client.get(reverse("api:v1:notification-list"))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(any(row["id"] == notice.pk for row in response.data["results"]))
        self.assertTrue(Notification.objects.filter(pk=notice.pk, read_at__isnull=True).exists())
