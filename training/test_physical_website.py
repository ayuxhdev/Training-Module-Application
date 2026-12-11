from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from config.model_test_utils import CurriculumTestCase
from organization.models import Employee

from .models import PhysicalTrainingParticipant, PhysicalTrainingSession, TrainingAssignment, TrainingVersion
from .physical_forms import PhysicalSessionForm
from .physical_services import (
    TrainerEligibilityError, add_physical_participant, create_physical_session, update_physical_session,
)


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

    def physical_version(self, *, attendance, practical):
        version = TrainingVersion.objects.create(
            training=self.version.training, title="Eligibility test",
            version_number=self.version.training.versions.count() + 1,
            created_by=self.manager, delivery_type=TrainingVersion.DeliveryType.PHYSICAL,
            physical_delivery_notes="Bring the required protective equipment.",
            attendance_required=attendance,
            practical_evaluation_criteria="Demonstrate the procedure." if practical else "",
            practical_maximum_marks=20 if practical else None,
            practical_passing_marks=12 if practical else None,
        )
        version.status = TrainingVersion.Status.PUBLISHED
        version.published_at = self.now
        version.published_by = self.manager
        version.save()
        return version

    def grant_direct(self, user, codename):
        permission = Permission.objects.get(content_type__app_label="training", codename=codename)
        user.user_permissions.add(permission)

    def form_data(self, version, trainer):
        scheduled_at = timezone.localtime(timezone.now() + timedelta(days=1))
        return {
            "version": version.pk,
            "scheduled_at": scheduled_at.strftime("%Y-%m-%dT%H:%M"),
            "location": "Training room",
            "trainer": trainer.pk,
        }

    def test_trainer_choices_match_each_version_requirement_and_support_direct_group_and_superuser_grants(self):
        users = get_user_model().objects
        attendance_direct = users.create_user(username="attendance-direct")
        self.grant_direct(attendance_direct, "record_physical_attendance")

        attendance_group = users.create_user(username="attendance-group")
        attendance_permission = Permission.objects.get(
            content_type__app_label="training", codename="record_physical_attendance",
        )
        attendance_role = Group.objects.create(name="Attendance trainers")
        attendance_role.permissions.add(attendance_permission)
        attendance_group.groups.add(attendance_role)

        practical_direct = users.create_user(username="practical-direct")
        self.grant_direct(practical_direct, "record_practical_evaluation")
        practical_group = users.create_user(username="practical-group")
        practical_permission = Permission.objects.get(
            content_type__app_label="training", codename="record_practical_evaluation",
        )
        practical_role = Group.objects.create(name="Practical trainers")
        practical_role.permissions.add(practical_permission)
        practical_group.groups.add(practical_role)

        combined = users.create_user(username="combined-trainer")
        self.grant_direct(combined, "record_physical_attendance")
        group = Group.objects.create(name="Practical permission")
        group.permissions.add(practical_permission)
        combined.groups.add(group)

        inactive_user = users.create_user(username="inactive-trainer", is_active=False)
        self.grant_direct(inactive_user, "record_physical_attendance")
        inactive_employee = users.create_user(username="inactive-employee-trainer")
        self.grant_direct(inactive_employee, "record_physical_attendance")
        Employee.objects.create(
            employee_code="INACTIVE-TRAINER", display_name="Inactive trainer",
            department=self.department, job_role=self.role, date_joined=timezone.localdate(),
            user=inactive_employee, is_active=False, deactivation_reason="Trainer left the company.",
        )
        # Exercise employee eligibility independently of the linked account's active flag.
        users.filter(pk=inactive_employee.pk).update(is_active=True)

        attendance_version = self.physical_version(attendance=True, practical=False)
        practical_version = self.physical_version(attendance=False, practical=True)
        combined_version = self.physical_version(attendance=True, practical=True)

        def choices(version):
            form = PhysicalSessionForm(data=self.form_data(version, self.manager))
            return set(form.fields["trainer"].queryset.values_list("pk", flat=True))

        attendance_choices = choices(attendance_version)
        practical_choices = choices(practical_version)
        combined_choices = choices(combined_version)

        self.assertIn(attendance_direct.pk, attendance_choices)
        self.assertIn(attendance_group.pk, attendance_choices)
        self.assertIn(combined.pk, attendance_choices)
        self.assertIn(self.manager.pk, attendance_choices)
        self.assertNotIn(practical_direct.pk, attendance_choices)

        self.assertIn(practical_direct.pk, practical_choices)
        self.assertIn(practical_group.pk, practical_choices)
        self.assertIn(combined.pk, practical_choices)
        self.assertIn(self.manager.pk, practical_choices)
        self.assertNotIn(attendance_direct.pk, practical_choices)

        self.assertIn(combined.pk, combined_choices)
        self.assertIn(self.manager.pk, combined_choices)
        self.assertNotIn(attendance_direct.pk, combined_choices)
        self.assertNotIn(practical_direct.pk, combined_choices)
        for excluded in (inactive_user, inactive_employee):
            self.assertNotIn(excluded.pk, attendance_choices)
            self.assertNotIn(excluded.pk, combined_choices)

    def test_create_and_edit_forms_use_selected_version_and_reject_tampered_trainer(self):
        attendance_version = self.physical_version(attendance=True, practical=False)
        practical_version = self.physical_version(attendance=False, practical=True)
        practical_trainer = get_user_model().objects.create_user(username="practical-only")
        self.grant_direct(practical_trainer, "record_practical_evaluation")

        invalid_form = PhysicalSessionForm(data=self.form_data(attendance_version, practical_trainer))
        self.assertFalse(invalid_form.is_valid())
        self.assertIn("authorized for all requirements", str(invalid_form.errors["trainer"]))

        valid_form = PhysicalSessionForm(data=self.form_data(practical_version, practical_trainer))
        self.assertTrue(valid_form.is_valid(), valid_form.errors)

        self.client.force_login(self.manager)
        create_response = self.client.post(
            reverse("training:physical-session-create"),
            self.form_data(practical_version, practical_trainer),
        )
        self.assertEqual(create_response.status_code, 302)
        created_session = PhysicalTrainingSession.objects.get(
            training_version=practical_version, trainer=practical_trainer,
        )

        edit_data = self.form_data(practical_version, practical_trainer)
        edit_data.pop("version")
        edit_form = PhysicalSessionForm(data=edit_data, session=created_session)
        self.assertTrue(edit_form.is_valid(), edit_form.errors)
        edit_response = self.client.post(
            reverse("training:physical-session-edit", args=[created_session.pk]), edit_data,
        )
        self.assertEqual(edit_response.status_code, 302)

        unauthorized = get_user_model().objects.create_user(username="unqualified-trainer")
        tampered_response = self.client.post(
            reverse("training:physical-session-create"),
            self.form_data(practical_version, unauthorized),
        )
        self.assertEqual(tampered_response.status_code, 400)
        self.assertContains(tampered_response, "authorized for all requirements", status_code=400)
        self.assertFalse(PhysicalTrainingSession.objects.filter(trainer=unauthorized).exists())

    def test_schedule_service_revalidates_trainer_permissions_after_form_validation(self):
        version = self.physical_version(attendance=True, practical=False)
        form_data = self.form_data(version, self.trainer)
        form = PhysicalSessionForm(data=form_data)
        self.assertTrue(form.is_valid(), form.errors)

        self.trainer.user_permissions.clear()
        with self.assertRaises(TrainerEligibilityError):
            create_physical_session(self.manager, version.pk, **form.session_values)
        self.assertFalse(PhysicalTrainingSession.objects.filter(training_version=version).exists())

        genuine_actor = get_user_model().objects.create_user(username="not-a-session-manager")
        with self.assertRaises(PermissionDenied):
            create_physical_session(genuine_actor, version.pk, **form.session_values)

    def test_edit_service_revalidates_trainer_permissions_after_form_validation(self):
        session = self.session
        before = (session.trainer_id, session.scheduled_at, session.location)
        edit_data = self.form_data(self.version, self.trainer)
        edit_data.pop("version")
        form = PhysicalSessionForm(data=edit_data, session=session)
        self.assertTrue(form.is_valid(), form.errors)

        self.trainer.user_permissions.clear()
        with self.assertRaises(TrainerEligibilityError):
            update_physical_session(self.manager, session.pk, **form.session_values)
        session.refresh_from_db()
        self.assertEqual((session.trainer_id, session.scheduled_at, session.location), before)

    def test_trainer_options_endpoint_is_permission_checked_and_version_scoped(self):
        attendance_version = self.physical_version(attendance=True, practical=False)
        practical_only = get_user_model().objects.create_user(username="endpoint-practical-only")
        self.grant_direct(practical_only, "record_practical_evaluation")
        endpoint = reverse("training:physical-trainer-options")

        self.client.force_login(self.manager)
        response = self.client.get(endpoint, {"version_id": attendance_version.pk})
        self.assertEqual(response.status_code, 200)
        result_ids = {row["id"] for row in response.json()["results"]}
        self.assertIn(self.trainer.pk, result_ids)
        self.assertNotIn(practical_only.pk, result_ids)
        self.assertEqual(self.client.get(endpoint, {"version_id": "invalid"}).status_code, 400)

        self.client.force_login(self.employee_user)
        self.assertEqual(self.client.get(endpoint, {"version_id": attendance_version.pk}).status_code, 403)

    def test_create_view_maps_trainer_eligibility_but_preserves_actor_permission_denial(self):
        data = self.form_data(self.version, self.trainer)
        self.client.force_login(self.manager)
        with patch(
            "training.physical_views.create_physical_session",
            side_effect=TrainerEligibilityError("Choose an eligible trainer."),
        ):
            response = self.client.post(reverse("training:physical-session-create"), data)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.context["form"].errors["trainer"], ["Choose an eligible trainer."])
        self.assertContains(response, 'id="id_trainer_helptext" role="status"', status_code=400)

        with patch(
            "training.physical_views.create_physical_session",
            side_effect=PermissionDenied,
        ):
            response = self.client.post(reverse("training:physical-session-create"), data)
        self.assertEqual(response.status_code, 403)

    def test_edit_view_maps_trainer_eligibility_but_preserves_actor_permission_denial(self):
        data = self.form_data(self.version, self.trainer)
        data.pop("version")
        edit_url = reverse("training:physical-session-edit", args=[self.session.pk])
        self.client.force_login(self.manager)
        with patch(
            "training.physical_views.update_physical_session",
            side_effect=TrainerEligibilityError("Choose an eligible trainer."),
        ):
            response = self.client.post(edit_url, data)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.context["form"].errors["trainer"], ["Choose an eligible trainer."])

        with patch(
            "training.physical_views.update_physical_session",
            side_effect=PermissionDenied,
        ):
            response = self.client.post(edit_url, data)
        self.assertEqual(response.status_code, 403)

    def test_contextual_create_preselects_exact_version_and_general_create_stays_unselected(self):
        self.client.force_login(self.manager)
        response = self.client.get(
            reverse("training:physical-session-create"),
            {"version": self.version.pk},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["selected_version"].pk, self.version.pk)
        self.assertEqual(response.context["form"].initial["version"].pk, self.version.pk)

        general = self.client.get(reverse("training:physical-session-create"))
        self.assertEqual(general.status_code, 200)
        self.assertIsNone(general.context["selected_version"])
        self.assertIsNone(general.context["form"].initial.get("version"))

        invalid = self.client.get(
            reverse("training:physical-session-create"),
            {"version": "not-an-id"},
        )
        self.assertEqual(invalid.status_code, 404)

    def test_session_list_filters_by_exact_version_and_detail_exposes_operational_status(self):
        self.client.force_login(self.manager)
        filtered = self.client.get(
            reverse("training:physical-session-list"),
            {"version": self.version.pk},
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.context["session_filter_version"].pk, self.version.pk)
        self.assertContains(filtered, "Workshop")

        unrelated = self.physical_version(attendance=True, practical=False)
        other_session = create_physical_session(
            self.manager, unrelated.pk, scheduled_at=self.now, location="Other physical room",
            trainer_id=self.trainer.pk,
        )
        other_filtered = self.client.get(
            reverse("training:physical-session-list"), {"version": unrelated.pk},
        )
        self.assertEqual(other_filtered.status_code, 200)
        self.assertEqual(other_filtered.context["session_filter_version"].pk, unrelated.pk)
        self.assertEqual(list(other_filtered.context["page"].object_list), [other_session])
        self.assertNotContains(other_filtered, "Workshop")
        filtered = self.client.get(
            reverse("training:physical-session-list"), {"version": self.version.pk},
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(list(filtered.context["page"].object_list), [self.session])
        self.assertNotContains(filtered, "Other physical room")

        digital = TrainingVersion.objects.get(training=self.training, version_number=1)
        draft = TrainingVersion.objects.create(
            training=self.training, title="Draft physical", version_number=4,
            created_by=self.manager, delivery_type=TrainingVersion.DeliveryType.PHYSICAL,
        )
        missing_id = max(TrainingVersion.objects.values_list("pk", flat=True)) + 1
        for version_id in (digital.pk, draft.pk, missing_id):
            with self.subTest(version_id=version_id):
                self.assertEqual(self.client.get(
                    reverse("training:physical-session-list"), {"version": version_id},
                ).status_code, 404)

        detail = self.client.get(reverse("training:physical-session-detail", args=[self.session.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Session information")
        self.assertContains(detail, "Participants")
        self.assertContains(detail, "Attendance")
        self.assertContains(detail, "Practical evaluation")

    def test_participant_add_exposes_empty_eligibility_and_preserves_exact_assignment_scope(self):
        self.client.force_login(self.manager)
        response = self.client.get(
            reverse("training:physical-participant-add", args=[self.session.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("eligible_participant_count", response.context)
        eligible_count = response.context["eligible_participant_count"]

        unrelated = TrainingAssignment.objects.exclude(training_version=self.version).first()
        if unrelated:
            post = self.client.post(
                reverse("training:physical-participant-add", args=[self.session.pk]),
                {"assignment": unrelated.pk},
            )
            self.assertEqual(post.status_code, 400)
            self.assertEqual(post.context["eligible_participant_count"], eligible_count)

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
