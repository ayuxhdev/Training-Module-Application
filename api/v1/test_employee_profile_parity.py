from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import SimpleTestCase
from django.urls import resolve, reverse
from django.utils import timezone
from rest_framework.test import APIClient

from audit.models import AuditLog
from audit.services import AuditWriteError
from config.model_test_utils import CurriculumTestCase
from organization.models import Employee, EmployeeQualification

from .employee_login_views import CreateEmployeeLoginInput, EmployeeLoginAPI, LinkEmployeeLoginInput
from .employee_private_profiles import PrivateProfileInput


class EmployeeParityContracts(SimpleTestCase):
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
        updated = self.client.patch(self.url, values, format="json")
        self.assertEqual(updated.status_code, 200, updated.data)
        detail = self.client.get(self.url).data["profile"]["private_profile"]
        self.assertEqual(detail["personal_email"], "original@example.test")
        self.assertEqual(detail["personal_phone"], "123456")
        self.assertIn(kept.pk, [row["id"] for row in detail["qualifications"]])
        audit = AuditLog.objects.get(action="organization.employee.private_profile_updated")
        self.assertEqual(audit.after_data, {"changed_fields": ["personal_phone", "qualifications"]})
        self.assertEqual(self.client.patch(self.url, {"private_profile": {"qualifications": [
            {"id": kept.pk, "delete": True},
        ]}}, format="json").status_code, 200)
        self.assertFalse(EmployeeQualification.objects.filter(pk=kept.pk).exists())

    def test_inline_errors_roll_back_employee_and_private_audit(self):
        foreign = Employee.objects.create(employee_code="FOREIGN", display_name="Outside profile",
                                          department=self.department, job_role=self.role, date_joined=self.now.date())
        item = EmployeeQualification.objects.create(employee=foreign, kind="EDUCATION", title="Original")
        error = self.client.patch(self.url, {"display_name": "Must roll back", "private_profile": {"qualifications": [
            {"id": item.pk, "title": "Forged"},
        ]}}, format="json")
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
