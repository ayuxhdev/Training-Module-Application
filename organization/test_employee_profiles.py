"""Focused A3 employee profile, privacy and reporting regressions."""

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, models
from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone, translation

from certifications.services import issue_completed_assignment_certificate
from config.model_test_utils import CurriculumTestCase
from training.models import (
    PhysicalTrainingParticipant, PhysicalTrainingSession, PracticalEvaluation,
    TrainingAssignment, TrainingVersion,
)

from organization.forms import employee_profile_revision
from .models import Employee, EmployeeExperience, EmployeeQualification
from .profile_history import _practical_history, employee_learning_history
from .scopes import employee_scope


class ExpandedEmployeeProfileTests(CurriculumTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        users = get_user_model().objects
        cls.admin = users.create_user(username="a3-admin", is_superuser=True)
        cls.manager_user = users.create_user(username="a3-manager")
        cls.manager_user.groups.add(Group.objects.get(name="Manager"))
        cls.user.groups.add(Group.objects.get(name="Training Coordinator"))
        cls.employee_user.groups.add(Group.objects.get(name="Employee"))
        cls.manager = Employee.objects.create(
            employee_code="A3-MANAGER", display_name="Department head", user=cls.manager_user,
            department=cls.department, job_role=cls.role, date_joined=cls.employee.date_joined,
        )
        cls.employee.reporting_manager = cls.manager
        cls.employee.save()

    def add_employee(self, code, *, manager=None, user=None):
        return Employee.objects.create(
            employee_code=code, display_name=code, reporting_manager=manager, user=user,
            department=self.department, job_role=self.role, date_joined=self.employee.date_joined,
        )

    def add_practical_assignment(self, title, *, employee=None, assigned_at=None):
        version = TrainingVersion.objects.create(
            training=self.training,
            version_number=self.training.versions.count() + 1,
            title=title,
            created_by=self.user,
            delivery_type=TrainingVersion.DeliveryType.PHYSICAL,
            physical_delivery_notes="Bring the required equipment.",
            practical_evaluation_criteria="Demonstrate the safe procedure.",
            practical_maximum_marks=Decimal("20.00"),
            practical_passing_marks=Decimal("12.00"),
        )
        version.status = TrainingVersion.Status.PUBLISHED
        version.published_at = timezone.now()
        version.published_by = self.user
        version.save()
        target_employee = employee or self.employee
        assignment = TrainingAssignment.objects.create(
            employee=target_employee,
            training_version=version,
            assigned_by=self.user,
            department_at_assignment=target_employee.department,
            job_role_at_assignment=target_employee.job_role,
            assigned_at=assigned_at or timezone.now(),
        )
        return version, assignment

    def add_practical_participant(
        self, assignment, version, *, scheduled_at, evaluation_status=None, marks=None,
    ):
        session = PhysicalTrainingSession.objects.create(
            training_version=version,
            scheduled_at=scheduled_at,
            location="Training room",
            trainer=self.user,
        )
        participant = PhysicalTrainingParticipant.objects.create(
            assignment=assignment,
            session=session,
            attendance=PhysicalTrainingParticipant.Attendance.PRESENT,
            attendance_by=self.user,
            attendance_recorded_at=scheduled_at + timedelta(minutes=1),
        )
        if evaluation_status is not None:
            PracticalEvaluation.objects.create(
                participant=participant,
                status=evaluation_status,
                marks_obtained=marks,
                evaluator=self.user,
                evaluated_at=scheduled_at + timedelta(minutes=2),
            )
        return participant, session

    def detail_url(self, employee=None):
        return reverse("organization:employee-detail", args=[(employee or self.employee).pk])

    def edit_url(self):
        return reverse("organization:employee-update", args=[self.employee.pk])

    def employee_fields(self, **changes):
        self.employee.refresh_from_db()
        return {
            "profile_revision": employee_profile_revision(self.employee),
            "employee_code": self.employee.employee_code,
            "display_name": self.employee.display_name,
            "designation": self.employee.designation,
            "user": self.employee.user_id,
            "department": self.employee.department_id,
            "job_role": self.employee.job_role_id,
            "reporting_manager": self.manager.pk,
            "date_joined": self.employee.date_joined.isoformat(),
            **changes,
        }

    def private_record_fields(self, *, qualifications=0, existing_qualifications=0, experiences=0):
        return {
            "private_profile": "1",
            "qualifications-TOTAL_FORMS": qualifications,
            "qualifications-INITIAL_FORMS": existing_qualifications,
            "experiences-TOTAL_FORMS": experiences,
            "experiences-INITIAL_FORMS": 0,
        }

    def test_existing_required_fields_still_suffice_and_age_follows_the_birthday(self):
        profile = self.add_employee("A3-LEGACY")
        self.assertIsNone(profile.age)
        self.assertEqual(profile.designation, "")
        self.assertFalse(profile.qualifications.exists())
        self.assertFalse(profile.experiences.exists())

        profile.date_of_birth = date(1990, 6, 12)
        profile.save()
        for today, age in ((date(2020, 6, 11), 29), (date(2020, 6, 12), 30)):
            with self.subTest(today=today), patch("organization.models.timezone.localdate", return_value=today):
                self.assertEqual(profile.age, age)
        profile.date_of_birth = date(2099, 6, 12)
        with self.assertRaises(ValidationError):
            profile.save()

    def test_experience_dates_and_qualification_kind_are_validated(self):
        with self.assertRaises(ValidationError):
            EmployeeExperience.objects.create(
                employee=self.employee, employer="Prior employer", job_title="Inspector",
                started_on=date(2020, 3, 2), ended_on=date(2020, 3, 1),
            )
        with self.assertRaises(ValidationError):
            EmployeeQualification.objects.create(employee=self.employee, kind="UNKNOWN", title="Unknown")

    def test_manager_needs_an_explicit_grant_to_see_private_fields(self):
        self.employee.designation = "Senior inspector"
        self.employee.personal_email = "private-a3@example.test"
        self.employee.photo_key = "reserved-a3-photo-key"
        self.employee.save()
        EmployeeQualification.objects.create(
            employee=self.employee, kind=EmployeeQualification.Kind.EDUCATION, title="Private diploma",
        )
        EmployeeExperience.objects.create(
            employee=self.employee, employer="Private employer", job_title="Inspector", started_on=date(2009, 1, 1),
        )

        self.client.force_login(self.manager_user)
        denied_fields = self.client.get(self.detail_url())
        self.assertContains(denied_fields, "Senior inspector")
        for private_value in ("private-a3@example.test", "Private diploma", "Private employer", "reserved-a3-photo-key"):
            self.assertNotContains(denied_fields, private_value)

        grant = Permission.objects.get(content_type__app_label="organization", codename="view_employee_private_profile")
        self.manager_user.user_permissions.add(grant)
        allowed_fields = self.client.get(self.detail_url())
        self.assertIn("no-store", allowed_fields.headers["Cache-Control"])
        for private_value in ("private-a3@example.test", "Private diploma", "Private employer"):
            self.assertContains(allowed_fields, private_value)
        self.assertNotContains(allowed_fields, "reserved-a3-photo-key")
        self.assertEqual(self.client.get(self.detail_url(self.add_employee("A3-OUTSIDE"))).status_code, 404)

    def test_ordinary_editor_cannot_submit_private_fields(self):
        self.client.force_login(self.user)
        for grant_view in (False, True):
            with self.subTest(grant_view=grant_view):
                if grant_view:
                    self.user.user_permissions.add(Permission.objects.get(
                        content_type__app_label="organization", codename="view_employee_private_profile",
                    ))
                response = self.client.post(self.edit_url(), self.employee_fields(
                    display_name="Must not persist", personal_email="forged-a3@example.test", private_profile="1",
                ))
                self.assertEqual(response.status_code, 403)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.display_name, "Employee One")
        self.assertEqual(self.employee.personal_email, "")

    def test_authorized_profile_edit_persists_multiple_records_and_legacy_edit_preserves_them(self):
        fields = self.employee_fields(designation="Senior inspector", personal_email="private-a3@example.test")
        fields.update(self.private_record_fields(qualifications=2, experiences=2))
        fields.update({
            "qualifications-0-kind": EmployeeQualification.Kind.EDUCATION,
            "qualifications-0-title": "Education record",
            "qualifications-1-kind": EmployeeQualification.Kind.PROFESSIONAL,
            "qualifications-1-title": "Professional record",
            "experiences-0-employer": "Prior employer",
            "experiences-0-job_title": "Inspector",
            "experiences-0-started_on": "2008-01-01",
            "experiences-0-ended_on": "2009-01-01",
            "experiences-1-employer": "Another employer",
            "experiences-1-job_title": "Senior inspector",
            "experiences-1-started_on": "2009-02-01",
        })
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(self.edit_url(), fields).status_code, 302)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.designation, "Senior inspector")
        self.assertEqual(self.employee.qualifications.count(), 2)
        self.assertEqual(self.employee.experiences.count(), 2)

        self.client.force_login(self.user)
        legacy_fields = self.employee_fields(display_name="Updated")
        del legacy_fields["designation"]
        self.assertEqual(self.client.post(self.edit_url(), legacy_fields).status_code, 302)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.display_name, "Updated")
        self.assertEqual(self.employee.designation, "Senior inspector")
        self.assertEqual(self.employee.personal_email, "private-a3@example.test")
        self.assertEqual(self.employee.qualifications.count(), 2)
        self.assertEqual(self.employee.experiences.count(), 2)

    def test_private_formset_rejects_record_id_from_another_employee_without_partial_update(self):
        foreign = self.add_employee("A3-FOREIGN")
        qualification = EmployeeQualification.objects.create(
            employee=foreign, kind=EmployeeQualification.Kind.EDUCATION, title="Foreign diploma",
        )
        fields = self.employee_fields(display_name="Must not persist")
        fields.update(self.private_record_fields(qualifications=1, existing_qualifications=1))
        fields.update({
            "qualifications-0-id": qualification.pk,
            "qualifications-0-kind": EmployeeQualification.Kind.EDUCATION,
            "qualifications-0-title": "Must not persist",
            "qualifications-0-DELETE": "on",
        })
        self.client.force_login(self.admin)
        response = self.client.post(self.edit_url(), fields)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "An existing profile record is invalid.")
        self.employee.refresh_from_db()
        qualification.refresh_from_db()
        self.assertEqual(self.employee.display_name, "Employee One")
        self.assertEqual(qualification.title, "Foreign diploma")
        self.assertEqual(qualification.employee_id, foreign.pk)

    def test_photo_submissions_are_disabled_even_for_an_authorized_editor(self):
        self.client.force_login(self.admin)
        for fields in (
            {"photo_key": "must-not-be-stored"},
            {"photo": SimpleUploadedFile("profile.jpg", b"synthetic-image", content_type="image/jpeg")},
        ):
            response = self.client.post(self.edit_url(), self.employee_fields(**fields))
            self.assertEqual(response.status_code, 403)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.photo_key, "")

    def test_deep_reporting_chain_preserves_each_manager_scope_and_own_learning(self):
        middle_user = get_user_model().objects.create_user(username="a3-middle-manager")
        middle_user.groups.add(Group.objects.get(name="Manager"))
        middle = self.add_employee("A3-REGIONAL", manager=self.employee, user=middle_user)
        supervisor = self.add_employee("A3-SUPERVISOR", manager=middle)
        report = self.add_employee("A3-REPORT", manager=supervisor)
        outside = self.add_employee("A3-OUTSIDE")
        self.assertCountEqual(employee_scope(self.manager_user), (self.manager, self.employee, middle, supervisor, report))
        self.assertCountEqual(employee_scope(middle_user), (middle, supervisor, report))

        assignment = TrainingAssignment.objects.create(
            employee=middle, training_version=self.version, department_at_assignment=middle.department,
            job_role_at_assignment=middle.job_role, assigned_by=self.user,
        )
        own = employee_learning_history(middle_user, middle)
        self.assertEqual([row.pk for row in own["assignments"]], [assignment.pk])
        self.assertFalse(employee_learning_history(self.manager_user, outside)["can_view_assignments"])
        self.client.force_login(middle_user)
        self.assertEqual(self.client.get(self.detail_url(report)).status_code, 200)
        self.assertEqual(self.client.get(self.detail_url(self.employee)).status_code, 404)

    def test_history_uses_actual_progress_and_limits_certificate_access(self):
        final_attempt = self.complete_assignment()
        certificate = issue_completed_assignment_certificate(self.assignment.pk)
        self.assertIsNotNone(certificate)

        manager_history = employee_learning_history(self.manager_user, self.employee)
        self.assertEqual(manager_history["metrics"]["completed"], 1)
        self.assertEqual(manager_history["metrics"]["completion_percent"], 100)
        self.assertIn(final_attempt, manager_history["attempts"])
        self.assertEqual(len(manager_history["certificates"]), 1)
        self.assertIsNone(manager_history["certificates"][0]["number"])
        self.assertIsNone(manager_history["certificates"][0]["pk"])

        self.client.force_login(self.manager_user)
        manager_response = self.client.get(self.detail_url())
        self.assertContains(manager_response, self.version.title)
        self.assertNotContains(manager_response, certificate.certificate_number)

        own = employee_learning_history(self.employee_user, self.employee)
        self.assertEqual(own["certificates"][0]["number"], certificate.certificate_number)
        self.assertEqual(own["certificates"][0]["pk"], certificate.pk)

    def test_practical_history_uses_scoped_participant_status_without_evaluator_details(self):
        now = timezone.now()
        version, assignment = self.add_practical_assignment("Safety practical")
        _, session = self.add_practical_participant(
            assignment,
            version,
            scheduled_at=now - timedelta(days=1),
            evaluation_status=PracticalEvaluation.Status.FINALIZED,
            marks=Decimal("11.00"),
        )
        self.add_practical_participant(
            assignment,
            version,
            scheduled_at=now - timedelta(days=2),
            evaluation_status=PracticalEvaluation.Status.PENDING,
            marks=Decimal("20.00"),
        )

        outside = self.add_employee("A3-OUTSIDE-PRACTICAL")
        _, outside_assignment = self.add_practical_assignment(
            "Outside practical", employee=outside,
        )
        outside_participant, _ = self.add_practical_participant(
            outside_assignment,
            outside_assignment.training_version,
            scheduled_at=now - timedelta(hours=12),
            evaluation_status=PracticalEvaluation.Status.FINALIZED,
            marks=Decimal("20.00"),
        )

        _, mismatched_assignment = self.add_practical_assignment("Mismatched practical")
        mismatched_participant, _ = self.add_practical_participant(
            mismatched_assignment,
            mismatched_assignment.training_version,
            scheduled_at=now - timedelta(hours=6),
            evaluation_status=PracticalEvaluation.Status.FINALIZED,
            marks=Decimal("20.00"),
        )
        # Model validation normally forbids this; emulate a legacy mismatch without weakening queryset safeguards.
        mismatched_participant.session_id = session.pk
        models.Model.save(mismatched_participant, update_fields=["session"])

        history = employee_learning_history(self.manager_user, self.employee)
        practical = history["practical_evaluations"]
        self.assertEqual(len(practical), 2)
        self.assertNotIn(outside_participant.assignment.training_version.title, {
            entry["training_version"] for entry in practical
        })
        self.assertNotIn(mismatched_assignment.training_version.title, {
            entry["training_version"] for entry in practical
        })
        evaluation = practical[0]
        self.assertEqual(evaluation["training"], self.version.training.catalog_title)
        self.assertEqual(evaluation["training_version"], version.title)
        self.assertEqual(evaluation["scheduled_at"], session.scheduled_at)
        self.assertEqual(evaluation["status"], "FINALIZED")
        self.assertIs(evaluation["passed"], False)
        self.assertEqual(evaluation["attendance"], "PRESENT")
        pending = practical[1]
        self.assertEqual(pending["status"], PracticalEvaluation.Status.PENDING)
        self.assertIsNone(pending["passed"])
        self.assertEqual(set(evaluation), {
            "training", "training_version", "scheduled_at", "status", "passed", "attendance",
        })

    def test_practical_history_includes_results_beyond_the_assignment_window(self):
        now = timezone.now()
        older_assigned_at = now - timedelta(days=60)
        version, assignment = self.add_practical_assignment(
            "Older practical assignment", assigned_at=older_assigned_at,
        )
        self.add_practical_participant(
            assignment,
            version,
            scheduled_at=now - timedelta(hours=1),
            evaluation_status=PracticalEvaluation.Status.FINALIZED,
            marks=Decimal("18.00"),
        )

        for index in range(19):
            assigned_at = now - timedelta(days=40 - index)
            newer_version, newer_assignment = self.add_practical_assignment(
                f"Newer practical {index}", assigned_at=assigned_at,
            )
            self.add_practical_participant(
                newer_assignment,
                newer_version,
                scheduled_at=now - timedelta(days=20 - index),
                evaluation_status=PracticalEvaluation.Status.FINALIZED,
                marks=Decimal("18.00"),
            )

        history = employee_learning_history(self.manager_user, self.employee)
        recent_assignment_ids = {row.pk for row in history["assignments"]}
        self.assertNotIn(assignment.pk, recent_assignment_ids)
        self.assertEqual(len(history["practical_evaluations"]), 20)
        self.assertEqual(
            history["practical_evaluations"][0]["training_version"],
            version.title,
        )
        self.assertIs(history["practical_evaluations"][0]["passed"], True)

    def test_practical_history_query_count_is_bounded_by_assignment_count(self):
        now = timezone.now()
        assignments = []
        version, assignment = self.add_practical_assignment("Bounded practical 0")
        assignments.append(assignment)
        self.add_practical_participant(
            assignment,
            version,
            scheduled_at=now - timedelta(days=2),
            evaluation_status=PracticalEvaluation.Status.FINALIZED,
            marks=Decimal("18.00"),
        )
        single_assignments = TrainingAssignment.objects.filter(pk=assignment.pk)
        with CaptureQueriesContext(connection) as single_queries:
            self.assertEqual(len(_practical_history(single_assignments)), 1)

        for index in range(1, 20):
            version, assignment = self.add_practical_assignment(f"Bounded practical {index}")
            assignments.append(assignment)
            self.add_practical_participant(
                assignment,
                version,
                scheduled_at=now - timedelta(days=index + 2),
                evaluation_status=PracticalEvaluation.Status.FINALIZED,
                marks=Decimal("18.00"),
            )
        all_assignments = TrainingAssignment.objects.filter(pk__in=[row.pk for row in assignments])
        with CaptureQueriesContext(connection) as many_queries:
            self.assertEqual(len(_practical_history(all_assignments)), 20)
        self.assertEqual(len(single_queries), 1)
        self.assertEqual(len(many_queries), 1)

    def test_profile_account_and_assignment_actions_remain_permission_aware(self):
        self.employee.user = self.employee_user
        self.employee.save()
        self.client.force_login(self.admin)
        response = self.client.get(self.detail_url())
        self.assertContains(response, "Manage account")
        self.assertContains(response, "Assign training")

        self.client.force_login(self.manager_user)
        response = self.client.get(self.detail_url())
        self.assertNotContains(response, "Manage account")

    def test_directory_empty_state_and_account_status_are_contextual(self):
        self.employee.user = self.employee_user
        self.employee.save()
        self.client.force_login(self.admin)
        directory = self.client.get(reverse("organization:employee-list"), {"q": "no-such-employee"})
        self.assertContains(
            directory,
            "No employees match the current search and filters.",
            status_code=200,
        )
        directory = self.client.get(reverse("organization:employee-list"))
        self.assertContains(directory, "Login account")
        self.assertContains(directory, "Employee directory")

    def test_profile_links_only_in_scope_physical_training_evidence(self):
        version = TrainingVersion.objects.create(
            training=self.training, version_number=2, title="Safety practical", created_by=self.user,
            delivery_type=TrainingVersion.DeliveryType.PHYSICAL,
            physical_delivery_notes="Bring protective equipment.", attendance_required=True,
        )
        version.status = TrainingVersion.Status.PUBLISHED
        version.published_by = self.user
        version.published_at = timezone.now()
        version.save()
        assignment = TrainingAssignment.objects.create(
            employee=self.employee, training_version=version, assigned_by=self.user,
            department_at_assignment=self.department, job_role_at_assignment=self.role,
        )
        physical_url = reverse("training:assignment-detail", args=[assignment.pk])
        digital_url = reverse("training:assignment-detail", args=[self.assignment.pk])

        self.client.force_login(self.manager_user)
        response = self.client.get(self.detail_url())
        self.assertContains(response, f'href="{physical_url}#physical-progress-heading"')
        self.assertNotContains(response, f'href="{digital_url}#physical-progress-heading"')
        self.assertContains(self.client.get(physical_url), 'id="physical-progress-heading"')

        outside_user = get_user_model().objects.create_user(username="profile-outside-manager")
        outside_user.groups.add(Group.objects.get(name="Manager"))
        self.add_employee("A3-OUTSIDE-MANAGER", user=outside_user)
        self.client.force_login(outside_user)
        self.assertEqual(self.client.get(self.detail_url()).status_code, 404)
        self.assertEqual(self.client.get(physical_url).status_code, 404)


class EmployeeAssessmentHistoryDisplayTests(SimpleTestCase):
    def test_pending_grade_is_not_a_failure_and_expired_pass_keeps_its_result(self):
        with translation.override("en"):
            page = render_to_string("organization/employee_profile_learning.html", {
                "learning": {"can_view_assignments": True, "attempts": [
                    {"status": "PENDING_REVIEW", "passed": None, "score_points": 99, "maximum_points": 100},
                    {"status": "EXPIRED", "passed": True, "score_points": 10, "maximum_points": 10},
                ]},
            })

        self.assertIn("Pending evaluation</span>", page)
        self.assertIn("Passed</span>", page)
        self.assertIn("Time expired</span>", page)
        self.assertNotIn("Not passed", page)
        self.assertNotIn("99 / 100", page)
        self.assertIn("10 / 10", page)
