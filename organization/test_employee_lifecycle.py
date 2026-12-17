"""Website employee lifecycle regressions using ordinary transaction fixtures."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from audit.models import AuditLog
from audit.services import AuditWriteError

from .forms import employee_profile_revision, EmployeeForm
from .models import Department, Employee, JobRole
from .views import _lock_employee_mutation_users


class WebsiteEmployeeLockContractTests(SimpleTestCase):
    def test_user_locks_are_ordered_and_only_the_disable_target_is_exclusive(self):
        actor = Mock(pk=20, is_superuser=False)
        actor.has_perm.return_value = True
        target = Mock(pk=10)
        actor_rows = object()
        order = []

        def exclusive_lock():
            order.append(("exclusive", target.pk))
            return SimpleNamespace(first=lambda: target)

        def user_for_pk(*, pk):
            return SimpleNamespace(select_for_update=exclusive_lock) if pk == target.pk else actor_rows

        def share_lock(rows):
            self.assertIs(rows, actor_rows)
            order.append(("shared", actor.pk))
            return actor

        with (
            patch("organization.views.get_user_model") as user_model,
            patch("organization.views._lock_for_read", share_lock),
            patch("organization.views.website_account_is_eligible", return_value=True),
            patch("organization.views._lock_linked_user_groups") as lock_groups,
            patch("organization.views.require_lifecycle_permission", return_value=actor) as authorize,
        ):
            user_model.return_value.objects.filter = user_for_pk
            self.assertEqual(_lock_employee_mutation_users(
                SimpleNamespace(pk=actor.pk), "organization.change_employee",
                target_id=target.pk, exclusive_target=True,
            ), (actor, target))

        self.assertEqual(order, [("exclusive", target.pk), ("shared", actor.pk)])
        lock_groups.assert_called_once_with(actor, target)
        authorize.assert_called_once_with(actor, "organization.change_employee", using=actor._state.db)

    def test_stale_request_authority_cannot_override_ineligible_locked_actor(self):
        request_actor = Mock(pk=20)
        locked_actor = Mock(pk=20)
        with (
            patch("organization.views.get_user_model"),
            patch("organization.views._lock_for_read", return_value=locked_actor),
            patch("organization.views.website_account_is_eligible", return_value=False) as eligibility,
        ):
            with self.assertRaises(PermissionDenied):
                _lock_employee_mutation_users(request_actor, "organization.change_employee")
        eligibility.assert_called_once_with(locked_actor)
        request_actor.has_perm.assert_not_called()


class WebsiteEmployeeLifecycleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user_model = get_user_model()
        cls.actor = cls.user_model.objects.create_user(username="web-lifecycle-coordinator")
        cls.actor.groups.add(Group.objects.get(name="Training Coordinator"))
        cls.target = cls.user_model.objects.create_user(username="web-lifecycle-target")
        cls.department = Department.objects.create(code="WLC", name="Lifecycle department")
        cls.role = JobRole.objects.create(code="WLC", name="Lifecycle job role")
        cls.employee = Employee.objects.create(
            employee_code="WLC-1", display_name="Employee profile", department=cls.department,
            job_role=cls.role, date_joined="2026-01-01",
        )

    def setUp(self):
        self.client.force_login(self.actor)
        self.create_url = reverse("organization:employee-create")
        self.edit_url = reverse("organization:employee-update", args=[self.employee.pk])
        self.deactivate_url = reverse("organization:employee-deactivate", args=[self.employee.pk])

    def profile_data(self, *, code=None, user=None):
        return {
            "employee_code": code or self.employee.employee_code,
            "profile_revision": employee_profile_revision(Employee.objects.get(pk=self.employee.pk)),
            "display_name": "Edited profile",
            "department": self.department.pk,
            "job_role": self.role.pk,
            "date_joined": "2026-01-01",
            "reporting_manager": "",
            "user": user.pk if user is not None else "",
        }

    def assert_late_promotion_blocks_link(self, url, *, code=None):
        original = EmployeeForm.is_valid

        def promote_after_validation(form):
            valid = original(form)
            if valid:
                self.user_model.objects.filter(pk=self.target.pk).update(is_staff=True)
            return valid

        with patch.object(EmployeeForm, "is_valid", promote_after_validation):
            response = self.client.post(url, self.profile_data(code=code, user=self.target))

        self.assertEqual(response.status_code, 200)
        self.assertIn("You cannot link a privileged login account.", response.context["form"].errors["user"])
        self.assertFalse(Employee.objects.filter(user=self.target).exists())
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.display_name, "Employee profile")
        if code:
            self.assertFalse(Employee.objects.filter(employee_code=code).exists())
        self.assertFalse(AuditLog.objects.filter(actor=self.actor).exists())

    def test_create_rechecks_target_privilege_after_form_validation(self):
        self.assert_late_promotion_blocks_link(self.create_url, code="WLC-NEW")

    def test_first_link_rechecks_target_privilege_after_form_validation(self):
        self.assert_late_promotion_blocks_link(self.edit_url)

    def test_linked_privileged_profile_can_be_edited_and_link_remains_immutable(self):
        self.target.is_superuser = True
        self.target.save(update_fields=["is_superuser"])
        self.employee.user = self.target
        self.employee.save()

        response = self.client.post(self.edit_url, self.profile_data(user=self.target))
        self.assertRedirects(response, reverse("organization:employee-list"), fetch_redirect_response=False)
        self.employee.refresh_from_db()
        self.target.refresh_from_db()
        self.assertEqual(self.employee.display_name, "Edited profile")
        self.assertEqual(self.employee.user_id, self.target.pk)
        self.assertTrue(self.target.is_superuser)
        self.assertTrue(self.target.is_active)
        event = AuditLog.objects.get(action="organization.employee.updated", entity_id=str(self.employee.pk))
        self.assertEqual(event.actor_id, self.actor.pk)
        self.assertEqual(event.before_data["display_name"], "Employee profile")
        self.assertEqual(event.after_data["display_name"], "Edited profile")

        response = self.client.post(self.edit_url, self.profile_data())
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.user_id, self.target.pk)
        self.assertEqual(AuditLog.objects.filter(actor=self.actor).count(), 1)

    def test_stale_actor_linked_to_inactive_employee_is_denied_at_mutation(self):
        linked_actor = Employee.objects.create(
            employee_code="WLC-ACTOR", display_name="Lifecycle actor", user=self.actor,
            department=self.department, job_role=self.role, date_joined="2026-01-01",
        )
        original = EmployeeForm.is_valid

        def revoke_after_validation(form):
            valid = original(form)
            if valid:
                linked_actor.is_active = False
                linked_actor.deactivation_reason = "Synthetic eligibility fixture"
                linked_actor.save()
                self.user_model.objects.filter(pk=self.actor.pk).update(is_active=True)
            return valid

        with patch.object(EmployeeForm, "is_valid", revoke_after_validation):
            response = self.client.post(self.create_url, self.profile_data(code="WLC-NEW", user=self.target))

        self.assertEqual(response.status_code, 403)
        self.assertTrue(self.user_model.objects.get(pk=self.actor.pk).is_active)
        self.assertFalse(Employee.objects.filter(pk=linked_actor.pk, is_active=True).exists())
        self.assertFalse(Employee.objects.filter(employee_code="WLC-NEW").exists())
        self.assertFalse(AuditLog.objects.filter(actor=self.actor).exists())

    def test_profile_edit_cannot_implicitly_disable_protected_reenabled_login(self):
        self.employee.user = self.target
        self.employee.is_active = False
        self.employee.deactivation_reason = "Synthetic eligibility fixture"
        self.employee.save()
        self.user_model.objects.filter(pk=self.target.pk).update(is_active=True, is_staff=True)

        response = self.client.post(self.edit_url, self.profile_data(user=self.target))

        self.assertEqual(response.status_code, 200)
        self.assertIn("user", response.context["form"].errors)
        self.employee.refresh_from_db()
        self.target.refresh_from_db()
        self.assertFalse(self.employee.is_active)
        self.assertEqual(self.employee.display_name, "Employee profile")
        self.assertTrue(self.target.is_active)
        self.assertFalse(AuditLog.objects.filter(actor=self.actor).exists())

    def test_deactivation_audit_failure_rolls_back_employee_and_login(self):
        self.employee.user = self.target
        self.employee.save()

        with patch("organization.views.record_event", side_effect=AuditWriteError("Synthetic audit failure")):
            with self.assertRaises(AuditWriteError):
                self.client.post(self.deactivate_url, {"reason": "Lifecycle test"})

        self.employee.refresh_from_db()
        self.target.refresh_from_db()
        self.assertTrue(self.employee.is_active)
        self.assertIsNone(self.employee.deactivated_at)
        self.assertEqual(self.employee.deactivation_reason, "")
        self.assertTrue(self.target.is_active)
        self.assertFalse(AuditLog.objects.filter(actor=self.actor).exists())
