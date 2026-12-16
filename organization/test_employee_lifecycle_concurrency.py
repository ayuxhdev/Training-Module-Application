"""Guarded MySQL serialization for website Employee writes and account promotion."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest import skipUnless
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.db import close_old_connections, connection, models, transaction
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from accounts.system_admin_services import update_system_user_groups
from audit.models import AuditLog
from config.role_requirement_test_config import ENGINE
from config.role_requirement_test_runner import require_authorized_connection

from organization.forms import employee_profile_revision
from .models import Department, Employee, JobRole
from .views import EmployeeCreateView, EmployeeUpdateView, deactivate_employee


GUARDED_MYSQL = (
    settings.DATABASES.get("default", {}).get("ENGINE") == ENGINE
    and hasattr(settings, "INTEGRATION_TEST_CONFIG")
)


@skipUnless(GUARDED_MYSQL, "Requires the explicitly approved guarded MySQL integration profile.")
class WebsiteEmployeeLifecycleMySQLTests(SimpleTestCase):
    databases = {"default"} if GUARDED_MYSQL else set()

    def setUp(self):
        require_authorized_connection(connection)
        self.assertTrue(connection.get_autocommit())
        self.marker = "a24-" + uuid4().hex[:16]
        self.user_ids = []
        self.department_id = self.role_id = None
        self.user_model = get_user_model()
        self.addCleanup(self.cleanup_fixtures)
        self.admin_group = Group.objects.get(name="Administrator")
        self.actor = self.make_user("coordinator")
        self.actor.groups.add(Group.objects.get(name="Training Coordinator"))
        self.promoter = self.make_user("promoter", is_staff=True, is_superuser=True)
        self.target = self.make_user("target")
        self.department_id = Department.objects.create(code=self.marker, name="Lifecycle test department").pk
        self.role_id = JobRole.objects.create(code=self.marker, name="Lifecycle test job role").pk

    def make_user(self, suffix, **fields):
        user = self.user_model.objects.create_user(username=f"{self.marker}-{suffix}", **fields)
        self.user_ids.append(user.pk)
        return user

    def create_employee(self, *, linked):
        return Employee.objects.create(
            employee_code=f"{self.marker}-old", display_name="Original profile",
            department_id=self.department_id, job_role_id=self.role_id, date_joined="2026-01-01",
            user=self.target if linked else None,
        )

    def cleanup_fixtures(self):
        require_authorized_connection(connection)
        # The test owns only these fresh users, employee codes and reference rows.
        with transaction.atomic():
            for model, filters in (
                (AuditLog, {"actor_id__in": self.user_ids}),
                (Employee, {
                    "employee_code__in": [f"{self.marker}-old", f"{self.marker}-new"],
                    "department_id": self.department_id, "job_role_id": self.role_id,
                }),
                (self.user_model.groups.through, {"user_id__in": self.user_ids}),
                (self.user_model, {"pk__in": self.user_ids}),
                (Department, {"pk": self.department_id}),
                (JobRole, {"pk": self.role_id}),
            ):
                models.QuerySet(model, using="default").filter(**filters)._raw_delete("default")
        connection.close()

    def promote(self):
        return update_system_user_groups(self.promoter, self.target.pk, [self.admin_group])

    def website_mutation(self, operation, employee):
        if operation == "deactivate":
            view = deactivate_employee
            kwargs = {"pk": employee.pk}
            url = reverse("organization:employee-deactivate", kwargs=kwargs)
            data = {"reason": "Synthetic employee deactivation"}
        else:
            creating = operation == "create"
            view = EmployeeCreateView.as_view() if creating else EmployeeUpdateView.as_view()
            kwargs = {} if creating else {"pk": employee.pk}
            route = "organization:employee-create" if creating else "organization:employee-update"
            url = reverse(route, kwargs=kwargs)
            data = {
                "employee_code": f"{self.marker}-new" if creating else employee.employee_code,
                "display_name": "Linked profile", "user": self.target.pk, "reporting_manager": "",
                "department": self.department_id, "job_role": self.role_id, "date_joined": "2026-01-01",
            }
            if not creating:
                data["profile_revision"] = employee_profile_revision(employee)
        request = RequestFactory().post(url, data)
        request.user = self.user_model.objects.get(pk=self.actor.pk)
        try:
            response = view(request, **kwargs)
        except PermissionDenied:
            return 403
        if response.status_code == 200:
            self.assertIn("user", response.context_data["form"].errors)
        return response.status_code

    def run_in_worker(self, operation, observer=None):
        close_old_connections()
        try:
            require_authorized_connection(connection)
            with connection.cursor() as cursor:
                cursor.execute("SET SESSION innodb_lock_wait_timeout=10")
            if observer is None:
                return operation()
            with connection.execute_wrapper(observer):
                return operation()
        finally:
            connection.close()

    def run_in_commit_order(self, first_operation, second_operation, *, contested_user_id=None):
        if contested_user_id is None:
            contested_user_id = self.target.pk
        first_ready, second_at_lock, second_has_lock, release = (Event() for _ in range(4))
        user_table = connection.ops.quote_name(self.user_model._meta.db_table).lower()

        def hold_first_commit():
            with transaction.atomic():
                outcome = first_operation()
                first_ready.set()
                if not release.wait(15):
                    raise AssertionError("First transaction did not receive the release signal.")
            return outcome

        def observe_target_lock(execute, sql, params, many, context):
            locking_read = "FOR UPDATE" in sql.upper() or "FOR SHARE" in sql.upper()
            target_lock = (
                locking_read and user_table in sql.lower()
                and contested_user_id in (params or ())
            )
            if target_lock:
                second_at_lock.set()
            result = execute(sql, params, many, context)
            if target_lock:
                second_has_lock.set()
            return result

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.run_in_worker, hold_first_commit)
            try:
                self.assertTrue(first_ready.wait(15), "First transaction never reached its commit boundary.")
                second = pool.submit(self.run_in_worker, second_operation, observe_target_lock)
                self.assertTrue(second_at_lock.wait(15), "Second transaction never attempted the target User lock.")
                acquired_before_commit = second_has_lock.wait(0.5)
            finally:
                release.set()
            first_result = first.result(timeout=20)
            second_result = second.result(timeout=20)
        self.assertFalse(acquired_before_commit, "Second transaction acquired the User lock before release.")
        self.assertTrue(second_has_lock.is_set())
        return first_result, second_result

    def check_race(self, operation, *, promotion_first):
        employee = None if operation == "create" else self.create_employee(linked=operation == "deactivate")

        def mutate():
            return self.website_mutation(operation, employee)

        if promotion_first:
            changed, response = self.run_in_commit_order(self.promote, mutate)
            self.assertEqual(response, 403 if operation == "deactivate" else 200)
        else:
            response, changed = self.run_in_commit_order(mutate, self.promote)
            self.assertEqual(response, 302)
        self.assertIs(changed, True)
        self.target.refresh_from_db()
        self.assertTrue(self.target.groups.filter(pk=self.admin_group.pk).exists())
        self.assertTrue(AuditLog.objects.filter(
            actor_id=self.promoter.pk, action="accounts.user.groups_changed", entity_id=str(self.target.pk),
        ).exists())

        employees = Employee.objects.filter(user=self.target)
        if operation == "deactivate":
            employee.refresh_from_db()
            self.assertEqual(employee.is_active, promotion_first)
            self.assertEqual(self.target.is_active, promotion_first)
            self.assertEqual(employee.deactivated_at is None, promotion_first)
        else:
            self.assertEqual(employees.count(), 0 if promotion_first else 1)
            self.assertTrue(self.target.is_active)
            if operation == "create":
                new_employees = Employee.objects.filter(employee_code=f"{self.marker}-new")
                self.assertEqual(new_employees.exists(), not promotion_first)
            else:
                employee.refresh_from_db()
                self.assertEqual(employee.user_id, None if promotion_first else self.target.pk)
                self.assertEqual(employee.display_name, "Original profile" if promotion_first else "Linked profile")

        expected_action = {
            "create": "organization.employee.created",
            "link": "organization.employee.updated",
            "deactivate": "organization.employee.deactivated",
        }[operation]
        self.assertEqual(
            list(AuditLog.objects.filter(actor_id=self.actor.pk).values_list("action", flat=True)),
            [] if promotion_first else [expected_action],
        )

    def test_promotion_commits_before_create_rechecks_target(self):
        self.check_race("create", promotion_first=True)

    def test_create_commits_before_promotion(self):
        self.check_race("create", promotion_first=False)

    def test_promotion_commits_before_first_link_rechecks_target(self):
        self.check_race("link", promotion_first=True)

    def test_first_link_commits_before_promotion(self):
        self.check_race("link", promotion_first=False)

    def test_promotion_commits_before_deactivation_rechecks_target(self):
        self.check_race("deactivate", promotion_first=True)

    def test_deactivation_commits_before_promotion(self):
        self.check_race("deactivate", promotion_first=False)

    def check_actor_permission_revocation_race(self, *, revocation_first):
        def revoke():
            return update_system_user_groups(self.promoter, self.actor.pk, [])

        def create():
            return self.website_mutation("create", None)

        if revocation_first:
            changed, response = self.run_in_commit_order(revoke, create, contested_user_id=self.actor.pk)
            self.assertEqual(response, 403)
        else:
            response, changed = self.run_in_commit_order(create, revoke, contested_user_id=self.actor.pk)
            self.assertEqual(response, 302)
        self.assertIs(changed, True)
        self.assertFalse(self.actor.groups.exists())
        self.assertEqual(
            Employee.objects.filter(employee_code=f"{self.marker}-new", user=self.target).count(),
            0 if revocation_first else 1,
        )
        self.assertEqual(list(AuditLog.objects.filter(actor=self.actor).values_list("action", flat=True)),
                         [] if revocation_first else ["organization.employee.created"])
        self.assertTrue(AuditLog.objects.filter(
            action="accounts.user.groups_changed", actor=self.promoter, entity_id=str(self.actor.pk),
        ).exists())

    def test_revocation_committing_first_blocks_employee_creation(self):
        self.check_actor_permission_revocation_race(revocation_first=True)

    def test_employee_creation_holds_actor_authority_until_commit(self):
        self.check_actor_permission_revocation_race(revocation_first=False)
