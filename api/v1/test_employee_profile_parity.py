from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Barrier
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import Mock, patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import close_old_connections, connection, models
from django.test import SimpleTestCase
from django.urls import resolve, reverse
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIClient

from accounts.system_admin_services import EmployeeLinkConflict
from api.capabilities import mobile_capabilities
from audit.models import AuditLog
from audit.services import AuditWriteError
from certifications.services import issue_completed_assignment_certificate
from config.model_test_utils import CurriculumTestCase
from organization.forms import employee_profile_revision
from organization.models import (
    Department, Employee, EmployeeExperience, EmployeeQualification, JobRole,
)

from .development_views import DevelopmentConflict
from .management_serializers import EmployeeCreateSerializer, EmployeeProfileWriteSerializer
from .employee_login_views import CreateEmployeeLoginInput, EmployeeLoginAPI, LinkEmployeeLoginInput
from .employee_private_profiles import PrivateProfileInput


class EmployeeParityContracts(SimpleTestCase):
    def test_profile_revision_uses_exact_hex_wire_format_and_is_not_a_creation_field(self):
        revision = "a" * 64
        serializer = EmployeeProfileWriteSerializer(data={"profile_revision": revision}, partial=True)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["profile_revision"], revision)
        for invalid in ("", None, 1, int("1" * 64), "A" * 64, "a" * 63, "a" * 65, f" {revision}", f"{revision}\n"):
            with self.subTest(revision=invalid):
                serializer = EmployeeProfileWriteSerializer(data={"profile_revision": invalid}, partial=True)
                self.assertFalse(serializer.is_valid())
                self.assertIn("profile_revision", serializer.errors)
        serializer = EmployeeCreateSerializer(data={"profile_revision": revision}, partial=True)
        self.assertFalse(serializer.is_valid())
        self.assertIn("profile_revision", serializer.errors)

    def test_private_payload_rejects_derived_and_foreign_fields(self):
        for data in ({"age": 42}, {"qualifications": [{"employee_id": 4, "title": "Forged"}]},
                     {"date_of_birth": timezone.localdate() + timedelta(days=1)}):
            with self.subTest(data=data):
                self.assertFalse(PrivateProfileInput(data=data).is_valid())
        data = {"date_of_birth": None, "qualifications": [{"id": 7, "delete": True}]}
        form = PrivateProfileInput(data=data)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.validated_data, data)

    def test_login_contract_requires_confirmation_and_denies_credentials_and_privileges(self):
        create = {"username": "new.employee", "confirm": True}
        self.assertTrue(CreateEmployeeLoginInput(data=create).is_valid())
        for field in ("password", "is_active", "is_superuser", "groups", "user_permissions", "employee"):
            self.assertFalse(CreateEmployeeLoginInput(data={**create, field: "forged"}).is_valid())
        self.assertFalse(LinkEmployeeLoginInput(data={"account_id": 1, "confirm": False}).is_valid())
        for route in ("options", "create", "link"):
            url = reverse(f"api:v1:management-employee-login-{route}", kwargs={"pk": 7})
            self.assertTrue(issubclass(resolve(url).func.cls, EmployeeLoginAPI))

    def test_login_capability_and_endpoint_require_superuser_and_effective_account_grants(self):
        grants = {"auth.add_user", "auth.change_user"}
        actor = SimpleNamespace(pk=7, is_active=True, is_authenticated=True, is_superuser=True,
                                groups=Mock())
        actor.groups.filter.return_value.exists.return_value = False
        request = SimpleNamespace(user=actor)
        for superuser, permissions, eligible, allowed in (
            (True, set(), True, False),
            (True, {"auth.add_user"}, True, False),
            (True, {"auth.change_user"}, True, False),
            (False, grants, True, False),
            (True, grants, False, False),
            (True, grants, True, True),
        ):
            with self.subTest(superuser=superuser, permissions=permissions, eligible=eligible):
                actor.is_superuser = superuser
                actor.employee = None if eligible else SimpleNamespace(is_active=False)
                actor.has_perm = permissions.__contains__
                self.assertEqual("manage_employee_login" in mobile_capabilities(actor), allowed)
                with (patch("api.v1.development_views.DevelopmentAPIView.initial"),
                      patch("api.v1.employee_login_views.website_account_is_eligible", return_value=eligible)):
                    if allowed:
                        EmployeeLoginAPI().initial(request)
                    else:
                        with self.assertRaises(PermissionDenied):
                            EmployeeLoginAPI().initial(request)

    def test_link_operation_maps_linkage_conflicts_to_409_and_keeps_400_validation(self):
        api = EmployeeLoginAPI()
        for lang in ("en", "hi"):
            api.language = lang
            for message in (
                "This Employee already has an account link. Existing links cannot be replaced.",
                "This account is already linked to an Employee. Existing links cannot be replaced.",
                "This account is already linked to an Employee. Reload the account.",
            ):
                with self.subTest(language=lang, conflict=message):
                    with self.assertRaises(DevelopmentConflict):
                        api.link_operation(
                            lambda msg=message: (_ for _ in ()).throw(EmployeeLinkConflict({"employee": msg})),
                        )
            for message in (
                {"employee": "An inactive Employee cannot be linked to an active account here."},
                {"username": "A user with that username already exists."},
            ):
                with self.subTest(language=lang, validation=message):
                    with self.assertRaises(serializers.ValidationError):
                        api.link_operation(
                            lambda payload=message: (_ for _ in ()).throw(DjangoValidationError(payload)),
                        )


class EmployeeParityAPITests(CurriculumTestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = get_user_model().objects.create_superuser(username="parity-superuser")
        self.client.force_authenticate(self.admin)
        self.url = reverse("api:v1:management-employee-detail", kwargs={"pk": self.employee.pk})

    def grant(self, actor, *names):
        actor.user_permissions.add(*Permission.objects.filter(content_type__app_label="organization", codename__in=names))
        self.client.force_authenticate(get_user_model().objects.get(pk=actor.pk))

    def new_employee_data(self, code):
        return {"employee_code": code, "display_name": "New employee", "department": self.department.pk,
                "job_role": self.role.pk, "date_joined": self.now.date().isoformat()}

    def profile_patch(self, values):
        revision = self.client.get(self.url).data["profile_revision"]
        return self.client.patch(self.url, {"profile_revision": revision, **values}, format="json")

    def test_private_write_requires_both_grants_and_preserves_omissions(self):
        actor = get_user_model().objects.create_user(username="private-editor")
        self.employee.personal_email = "original@example.test"
        self.employee.save()
        kept = EmployeeQualification.objects.create(employee=self.employee, kind="EDUCATION", title="Original")
        values = {"private_profile": {"personal_phone": "123456", "qualifications": [
            {"kind": "PROFESSIONAL", "title": "Safety author"},
        ]}}
        self.grant(actor, "change_employee", "view_employee", "view_employee_private_profile")
        self.assertEqual(self.client.patch(self.url, values, format="json").status_code, 403)
        group = Group.objects.create(name="Private Profile Editors")
        group.permissions.add(Permission.objects.get(content_type__app_label="organization", codename="change_employee_private_profile"))
        actor.groups.add(group)
        self.client.force_authenticate(get_user_model().objects.get(pk=actor.pk))
        stale_revision = self.client.get(self.url).data["profile_revision"]
        updated = self.profile_patch(values)
        self.assertEqual(updated.status_code, 200, updated.data)
        detail = self.client.get(self.url).data["profile"]["private_profile"]
        self.assertEqual(detail["personal_email"], "original@example.test")
        self.assertEqual(detail["personal_phone"], "123456")
        self.assertIn(kept.pk, [row["id"] for row in detail["qualifications"]])
        audit = AuditLog.objects.get(action="organization.employee.private_profile_updated")
        self.assertEqual(audit.after_data, {"changed_fields": ["personal_phone", "qualifications"]})
        self.assertEqual(self.client.patch(self.url, {
            "profile_revision": stale_revision, "display_name": "Stale edit",
        }, format="json").status_code, 409)
        self.assertEqual(self.client.patch(self.url, {"display_name": "Missing token"}, format="json").status_code, 400)
        self.assertEqual(self.profile_patch({"private_profile": {"qualifications": [
            {"id": kept.pk, "delete": True},
        ]}}).status_code, 200)
        self.assertFalse(EmployeeQualification.objects.filter(pk=kept.pk).exists())

    def test_inline_errors_roll_back_employee_and_private_audit(self):
        foreign = Employee.objects.create(employee_code="FOREIGN", display_name="Outside profile",
                                          department=self.department, job_role=self.role, date_joined=self.now.date())
        item = EmployeeQualification.objects.create(employee=foreign, kind="EDUCATION", title="Original")
        error = self.profile_patch({"display_name": "Must roll back", "private_profile": {"qualifications": [
            {"id": item.pk, "title": "Forged"},
        ]}})
        self.assertEqual(error.status_code, 400, error.data)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.display_name, "Employee One")
        self.assertFalse(AuditLog.objects.filter(action="organization.employee.updated").exists())
        create = reverse("api:v1:management-employees")
        error = self.client.post(create, {**self.new_employee_data("FAILED-PROFILE"), "private_profile": {"experiences": [
            {"employer": "Factory", "job_title": "Engineer", "started_on": "2025-01-02", "ended_on": "2025-01-01"},
        ]}}, format="json")
        self.assertEqual(error.status_code, 400, error.data)
        self.assertFalse(Employee.objects.filter(employee_code="FAILED-PROFILE").exists())

    def test_employee_create_accepts_private_records_and_rejects_duplicate_employee(self):
        url = reverse("api:v1:management-employees")
        data = {**self.new_employee_data("PRIVATE-NEW"), "designation": "Assembler", "private_profile": {
            "date_of_birth": "1995-04-05", "experiences": [{"employer": "Plant", "job_title": "Assembler", "started_on": "2022-01-01"}],
        }}
        result = self.client.post(url, data, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        created = Employee.objects.get(pk=result.data["id"])
        self.assertEqual(created.date_of_birth.isoformat(), "1995-04-05")
        self.assertEqual(created.experiences.get().job_title, "Assembler")
        self.assertNotIn("private_profile", result.data)
        self.assertEqual(self.client.post(url, data, format="json").status_code, 400)

    def test_account_provisioning_is_superuser_only_credential_free_and_atomic(self):
        person = Employee.objects.create(employee_code="UNLINKED", display_name="Unlinked", department=self.department,
                                         job_role=self.role, date_joined=self.now.date())
        url = reverse("api:v1:management-employee-login-create", kwargs={"pk": person.pk})
        self.grant(self.user, "change_employee", "view_employee")
        payload = {"username": "created-for-employee", "confirm": True}
        self.assertEqual(self.client.post(url, payload, format="json").status_code, 403)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.post(url, {**payload, "password": "not-accepted"}, format="json").status_code, 400)
        with patch("accounts.system_admin_services.record_event", side_effect=AuditWriteError("injected")):
            with self.assertRaises(AuditWriteError):
                self.client.post(url, payload, format="json")
        person.refresh_from_db()
        self.assertIsNone(person.user_id)
        self.assertFalse(get_user_model().objects.filter(username=payload["username"]).exists())
        result = self.client.post(url, payload, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(result.data, {"employee_id": person.pk, "login_status": "INACTIVE"})
        person.refresh_from_db()
        self.assertFalse(person.user.has_usable_password())
        self.assertFalse(person.user.groups.exists())
        self.assertFalse(person.user.is_staff or person.user.is_superuser)
        self.assertEqual(self.client.post(url, payload, format="json").status_code, 409)

    def test_account_choices_and_link_preserve_unique_and_inactive_restrictions(self):
        person = Employee.objects.create(employee_code="INACTIVE-LINK", display_name="Inactive", department=self.department,
                                         job_role=self.role, date_joined=self.now.date(), is_active=False, deactivation_reason="Left")
        users = get_user_model().objects
        inactive = users.create_user(username="available-inactive", is_active=False)
        active = users.create_user(username="available-active")
        options = reverse("api:v1:management-employee-login-options", kwargs={"pk": person.pk})
        link = reverse("api:v1:management-employee-login-link", kwargs={"pk": person.pk})
        result = self.client.get(options, {"search": "available"})
        self.assertEqual(result.data["results"], [{"id": inactive.pk, "username": inactive.username, "is_active": False}])
        for target in (active, self.admin, self.employee_user):
            self.assertEqual(self.client.post(link, {"account_id": target.pk, "confirm": True}, format="json").status_code, 404)
        result = self.client.post(link, {"account_id": inactive.pk, "confirm": True}, format="json")
        self.assertEqual(result.status_code, 200, result.data)
        person.refresh_from_db()
        self.assertEqual(person.user_id, inactive.pk)
        self.assertTrue(AuditLog.objects.filter(action="accounts.user.employee_linked", entity_id=str(inactive.pk)).exists())

    def test_create_rejects_private_profile_without_change_private_permission(self):
        actor = get_user_model().objects.create_user(username="add-only-private-view")
        self.grant(actor, "add_employee", "view_employee", "view_employee_private_profile")
        url = reverse("api:v1:management-employees")
        response = self.client.post(
            url,
            {**self.new_employee_data("DENIED-CREATE"), "private_profile": {"personal_email": "blocked@example.test"}},
            format="json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Employee.objects.filter(employee_code="DENIED-CREATE").exists())

    def test_login_endpoints_reject_unauthorized_and_ineligible_superusers(self):
        target = Employee.objects.create(
            employee_code="LOGIN-TARGET", display_name="Target",
            department=self.department, job_role=self.role, date_joined=self.now.date(),
        )
        unlinked = get_user_model().objects.create_user(username="unlinked-candidate", is_active=False)
        self.grant(
            self.user, "view_employee", "change_employee",
            "view_employee_private_profile", "change_employee_private_profile",
        )
        endpoints = (
            ("get", reverse("api:v1:management-employee-login-options", kwargs={"pk": target.pk}), {}),
            ("post", reverse("api:v1:management-employee-login-create", kwargs={"pk": target.pk}), {"username": "x", "confirm": True}),
            ("post", reverse("api:v1:management-employee-login-link", kwargs={"pk": target.pk}), {"account_id": unlinked.pk, "confirm": True}),
        )
        for method, url, payload in endpoints:
            with self.subTest(actor="non-superuser", url=url):
                res = getattr(self.client, method)(url, payload, format="json")
                self.assertEqual(res.status_code, 403)

        ineligible_su = get_user_model().objects.create_superuser(username="ineligible-su")
        Employee.objects.create(
            employee_code="INACTIVE-SU", display_name="Inactive SU", user=ineligible_su,
            department=self.department, job_role=self.role, date_joined=self.now.date(),
            is_active=False, deactivation_reason="Separated",
        )
        self.client.force_authenticate(get_user_model().objects.get(pk=ineligible_su.pk))
        for method, url, payload in endpoints:
            with self.subTest(actor="ineligible-superuser", url=url):
                res = getattr(self.client, method)(url, payload, format="json")
                self.assertEqual(res.status_code, 403)

    def test_cross_hierarchy_private_access_denied_for_scoped_manager(self):
        manager_group, _ = Group.objects.get_or_create(name="Manager")
        mgr_user = get_user_model().objects.create_user(username="scoped-mgr-user")
        mgr_user.groups.add(manager_group)
        mgr_emp = Employee.objects.create(
            employee_code="MGR-ONE", display_name="Scoped Manager", user=mgr_user,
            department=self.department, job_role=self.role, date_joined=self.now.date(),
        )
        outsider = Employee.objects.create(
            employee_code="OUT-001", display_name="Out of Team",
            department=self.department, job_role=self.role, date_joined=self.now.date(),
            personal_email="secret@example.test",
        )
        direct_report = Employee.objects.create(
            employee_code="IN-001", display_name="Direct Report", reporting_manager=mgr_emp,
            department=self.department, job_role=self.role, date_joined=self.now.date(),
            personal_email="team@example.test",
        )
        self.grant(mgr_user, "view_employee", "view_employee_private_profile", "change_employee_private_profile")
        outsider_url = reverse("api:v1:management-employee-detail", kwargs={"pk": outsider.pk})
        report_url = reverse("api:v1:management-employee-detail", kwargs={"pk": direct_report.pk})
        self.assertEqual(self.client.get(outsider_url).status_code, 404)
        self.assertEqual(
            self.client.patch(outsider_url, {"private_profile": {"personal_phone": "999"}}, format="json").status_code,
            403,
        )
        report_res = self.client.get(report_url)
        self.assertEqual(report_res.status_code, 200)
        self.assertEqual(report_res.data["profile"]["private_profile"]["personal_email"], "team@example.test")

    def test_experience_ownership_and_private_patch_audit_rollback(self):
        foreign = Employee.objects.create(
            employee_code="FOREIGN-EXP", display_name="Foreign",
            department=self.department, job_role=self.role, date_joined=self.now.date(),
        )
        foreign_exp = EmployeeExperience.objects.create(
            employee=foreign, employer="Other Co", job_title="Tech", started_on="2021-01-01",
        )
        res = self.profile_patch({"private_profile": {"experiences": [{"id": foreign_exp.pk, "delete": True}]}})
        self.assertEqual(res.status_code, 400)
        self.assertTrue(EmployeeExperience.objects.filter(pk=foreign_exp.pk).exists())

        before_audit = AuditLog.objects.count()
        with patch("api.v1.employee_private_profiles.record_event", side_effect=AuditWriteError("injected")):
            with self.assertRaises(AuditWriteError):
                self.profile_patch({
                        "display_name": "Rolled Back Name",
                        "private_profile": {
                            "personal_email": "rolledback@example.test",
                            "qualifications": [{"kind": "EDUCATION", "title": "Should Roll Back"}],
                        },
                })
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.display_name, "Employee One")
        self.assertEqual(self.employee.personal_email, "")
        self.assertFalse(self.employee.qualifications.filter(title="Should Roll Back").exists())
        self.assertEqual(AuditLog.objects.count(), before_audit)

    def test_privileged_linked_account_protected_on_inactive_private_edit(self):
        admin_group, _ = Group.objects.get_or_create(name="Administrator")
        privileged = get_user_model().objects.create_user(username="linked-admin", is_active=True)
        privileged.groups.add(admin_group)
        inactive_emp = Employee.objects.create(
            employee_code="PRIV-INACTIVE", display_name="Privileged Inactive", user=privileged,
            department=self.department, job_role=self.role, date_joined=self.now.date(),
            is_active=False, deactivation_reason="Left",
        )
        self.grant(
            self.user, "view_employee", "change_employee",
            "view_employee_private_profile", "change_employee_private_profile",
        )
        url = reverse("api:v1:management-employee-detail", kwargs={"pk": inactive_emp.pk})
        # Saving an inactive employee disables the linked login. Recreate an
        # independently re-enabled login to exercise the privileged-target guard.
        get_user_model().objects.filter(pk=privileged.pk).update(is_active=True)
        before = AuditLog.objects.count()
        res = self.client.patch(url, {
            "profile_revision": employee_profile_revision(inactive_emp),
            "private_profile": {"personal_phone": "5550100"},
        }, format="json")
        self.assertEqual(res.status_code, 403, res.data)
        privileged.refresh_from_db()
        inactive_emp.refresh_from_db()
        self.assertTrue(privileged.is_active)
        self.assertEqual(inactive_emp.personal_phone, "")
        self.assertEqual(AuditLog.objects.count(), before)

    def test_private_update_recomputes_age_and_preserves_history(self):
        attempt = self.complete_assignment()
        cert = issue_completed_assignment_certificate(self.assignment.pk, actor=self.admin)
        self.assertIsNotNone(cert)
        self.assertEqual(cert.qualifying_final_attempt_id, attempt.pk)
        kept_qual = EmployeeQualification.objects.create(
            employee=self.employee, kind="EDUCATION", title="Kept Cert",
        )
        kept_exp = EmployeeExperience.objects.create(
            employee=self.employee, employer="Seed Plant", job_title="Operator", started_on="2020-01-01",
        )
        today = timezone.localdate()
        dob = date(today.year - 30, today.month, today.day)
        res = self.profile_patch({
            "designation": "Senior Operator", "private_profile": {"date_of_birth": dob.isoformat()},
        })
        self.assertEqual(res.status_code, 200, res.data)
        detail = self.client.get(self.url).data
        self.assertEqual(detail["profile"]["private_profile"]["age"], 30)
        self.assertEqual([q["id"] for q in detail["profile"]["private_profile"]["qualifications"]], [kept_qual.pk])
        self.assertEqual([e["id"] for e in detail["profile"]["private_profile"]["experiences"]], [kept_exp.pk])
        self.assertEqual(len(detail["profile"]["assignments"]), 1)
        self.assertEqual(len(detail["profile"]["assessments"]), 2)
        self.assertEqual(detail["profile"]["certificates"][0]["id"], cert.pk)
        self.assertEqual(attempt.assignment_id, self.assignment.pk)

    def test_competing_link_conflicts_return_409_while_validation_stays_400(self):
        target = Employee.objects.create(
            employee_code="RACE-SIM", display_name="Race Target",
            department=self.department, job_role=self.role, date_joined=self.now.date(),
        )
        unlinked = get_user_model().objects.create_user(username="race-sim-user", is_active=False)
        create_url = reverse("api:v1:management-employee-login-create", kwargs={"pk": target.pk})
        link_url = reverse("api:v1:management-employee-login-link", kwargs={"pk": target.pk})
        with patch(
            "api.v1.employee_login_views.create_system_user",
            side_effect=EmployeeLinkConflict({"employee": "This Employee already has an account link. Existing links cannot be replaced."}),
        ):
            self.assertEqual(
                self.client.post(create_url, {"username": "loser-user", "confirm": True}, format="json").status_code,
                409,
            )
        self.assertFalse(get_user_model().objects.filter(username="loser-user").exists())

        with patch(
            "api.v1.employee_login_views.link_system_user_employee",
            side_effect=EmployeeLinkConflict({"employee": "This account is already linked to an Employee. Existing links cannot be replaced."}),
        ):
            self.assertEqual(
                self.client.post(link_url, {"account_id": unlinked.pk, "confirm": True}, format="json").status_code,
                409,
            )

        with patch(
            "api.v1.employee_login_views.link_system_user_employee",
            side_effect=DjangoValidationError({"employee": "An inactive Employee cannot be linked to an active account here."}),
        ):
            self.assertEqual(
                self.client.post(link_url, {"account_id": unlinked.pk, "confirm": True}, format="json").status_code,
                400,
            )


@skipUnless(connection.vendor == "mysql", "MySQL concurrency tests require MySQL.")
class EmployeeProfileConcurrencyTests(SimpleTestCase):
    databases = {"default"}

    def setUp(self):
        self.assertEqual(connection.vendor, "mysql")
        self.assertTrue(connection.settings_dict["NAME"].startswith("test_"))
        self.assertTrue(connection.get_autocommit())
        self.marker = "parity-conc-" + uuid4().hex[:12]
        self.users = []
        self.employee_ids = []
        self.department_id = self.role_id = None
        self.addCleanup(self.cleanup_fixtures)
        self.superuser = self.make_user("su", is_superuser=True)
        self.second_superuser = self.make_user("su-2", is_superuser=True)
        self.inactive_candidate = self.make_user("inactive-link", is_active=False)
        department = Department.objects.create(code=self.marker, name="Concurrency Dept")
        self.department_id = department.pk
        role = JobRole.objects.create(code=self.marker, name="Concurrency Role")
        self.role_id = role.pk
        self.emp_a = self.make_employee("A", department, role)
        self.emp_b = self.make_employee("B", department, role)

    def make_user(self, suffix, **kwargs):
        user = get_user_model().objects.create_user(username=f"{self.marker}-{suffix}", **kwargs)
        self.users.append(user.pk)
        return user

    def make_employee(self, suffix, department, role):
        employee = Employee.objects.create(
            employee_code=f"{self.marker}-{suffix}", display_name=f"Concurrent {suffix}",
            department=department, job_role=role, date_joined="2026-01-01",
        )
        self.employee_ids.append(employee.pk)
        return employee

    def cleanup_fixtures(self):
        created_users = list(
            get_user_model().objects.filter(username__startswith=f"{self.marker}-created-").values_list("pk", flat=True),
        )
        all_users = list({*self.users, *created_users})
        for model, filters in (
            (AuditLog, {"actor_id__in": all_users}),
            (EmployeeQualification, {"employee_id__in": self.employee_ids}),
            (EmployeeExperience, {"employee_id__in": self.employee_ids}),
            (Employee, {"pk__in": self.employee_ids}),
            (get_user_model(), {"pk__in": all_users}),
            (Department, {"pk": self.department_id}),
            (JobRole, {"pk": self.role_id}),
        ):
            models.QuerySet(model, using="default").filter(**filters)._raw_delete("default")
        connection.close()

    def run_in_thread(self, fn):
        close_old_connections()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET SESSION innodb_lock_wait_timeout=10")
            return fn()
        finally:
            connection.close()

    def test_competing_login_create_for_same_employee(self):
        url = reverse("api:v1:management-employee-login-create", kwargs={"pk": self.emp_a.pk})
        barrier = Barrier(2)

        def worker(actor, username):
            client = APIClient()
            client.force_authenticate(actor)
            barrier.wait(timeout=5)
            return client.post(url, {"username": username, "confirm": True}, format="json")

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(self.run_in_thread, lambda: worker(self.superuser, f"{self.marker}-created-1"))
            f2 = pool.submit(self.run_in_thread, lambda: worker(self.second_superuser, f"{self.marker}-created-2"))
            r1, r2 = f1.result(timeout=15), f2.result(timeout=15)

        statuses = sorted([r1.status_code, r2.status_code])
        self.assertEqual(statuses, [201, 409])
        self.assertEqual(
            get_user_model().objects.filter(username__startswith=f"{self.marker}-created-").count(),
            1,
        )
        self.assertEqual(AuditLog.objects.filter(actor_id__in=self.users, action="accounts.user.created").count(), 1)
        self.assertEqual(AuditLog.objects.filter(actor_id__in=self.users, action="accounts.user.employee_linked").count(), 1)

    def test_competing_login_link_same_account_to_different_employees(self):
        barrier = Barrier(2)

        def worker(actor, emp_pk):
            client = APIClient()
            client.force_authenticate(actor)
            url = reverse("api:v1:management-employee-login-link", kwargs={"pk": emp_pk})
            barrier.wait(timeout=5)
            return client.post(url, {"account_id": self.inactive_candidate.pk, "confirm": True}, format="json")

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(self.run_in_thread, lambda: worker(self.superuser, self.emp_a.pk))
            f2 = pool.submit(self.run_in_thread, lambda: worker(self.second_superuser, self.emp_b.pk))
            r1, r2 = f1.result(timeout=15), f2.result(timeout=15)

        self.assertEqual(sorted([r1.status_code, r2.status_code]), [200, 409])
        self.assertEqual(Employee.objects.filter(user_id=self.inactive_candidate.pk).count(), 1)
        self.assertEqual(
            AuditLog.objects.filter(actor_id__in=self.users, action="accounts.user.employee_linked").count(),
            1,
        )

    def test_concurrent_profile_edits_reject_the_stale_revision_and_can_retry(self):
        url = reverse("api:v1:management-employee-detail", kwargs={"pk": self.emp_a.pk})
        barrier = Barrier(2)

        revision = employee_profile_revision(self.emp_a)

        def patch_worker(actor, payload):
            client = APIClient()
            client.force_authenticate(actor)
            barrier.wait(timeout=5)
            return client.patch(url, {"profile_revision": revision, "private_profile": payload}, format="json")

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(
                self.run_in_thread,
                lambda: patch_worker(self.superuser, {"qualifications": [{"kind": "EDUCATION", "title": "Thread One"}]}),
            )
            f2 = pool.submit(
                self.run_in_thread,
                lambda: patch_worker(self.second_superuser, {"experiences": [{"employer": "Plant B", "job_title": "Lead", "started_on": "2023-01-01"}]}),
            )
            r1, r2 = f1.result(timeout=15), f2.result(timeout=15)

        self.assertEqual(sorted([r1.status_code, r2.status_code]), [200, 409], (r1.data, r2.data))
        client = APIClient()
        client.force_authenticate(self.superuser)
        current = client.get(url).data["profile_revision"]
        missing = (
            {"qualifications": [{"kind": "EDUCATION", "title": "Thread One"}]}
            if r1.status_code == 409 else
            {"experiences": [{"employer": "Plant B", "job_title": "Lead", "started_on": "2023-01-01"}]}
        )
        retry = client.patch(url, {"profile_revision": current, "private_profile": missing}, format="json")
        self.assertEqual(retry.status_code, 200, retry.data)
        self.assertEqual(EmployeeQualification.objects.filter(employee_id=self.emp_a.pk, title="Thread One").count(), 1)
        self.assertEqual(EmployeeExperience.objects.filter(employee_id=self.emp_a.pk, employer="Plant B").count(), 1)
