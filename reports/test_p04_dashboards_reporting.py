"""Focused P04 regressions for MD executive / HR operational dashboards, period filters, and scoped exports."""

import csv
from datetime import datetime, timedelta
from importlib import import_module
import io
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied
from django.db import DEFAULT_DB_ALIAS
from django.template import Context
from django.template.loader import get_template
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import resolve, reverse
from django.utils import timezone, translation

from accounts.language_models import LanguagePreference
from api.capabilities import mobile_capabilities
from audit.models import AuditLog
from config.model_test_utils import CurriculumTestCase
from organization.models import Department, Employee, JobRole
from organization.org_chart import can_view_organization_chart, org_chart_scope_kind
from training.models import TrainingAssignment

from .queries import (
    assignment_queryset_for_user,
    can_view_company_aggregate_reports,
    can_view_hr_dashboard,
    can_view_md_dashboard,
    can_view_operational_reports,
    dashboard_mode,
    dashboard_role,
    detailed_assignment_queryset_for_user,
)
from .views import _can_view_employee_directory

grant_p04_migration = import_module("accounts.migrations.0008_p04_roles_and_reporting_permissions")


def csv_rows(response):
    content = b"".join(response.streaming_content).decode("utf-8")
    return list(csv.reader(io.StringIO(content)))


class P04DashboardsAndReportingTests(CurriculumTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        users = get_user_model().objects
        cls.md_user = users.create_user(username="p04-md")
        cls.md_user.groups.add(Group.objects.get(name="MD"))

        cls.hr_user = users.create_user(username="p04-hr")
        cls.hr_user.groups.add(Group.objects.get(name="HR"))

        cls.manager_user = users.create_user(username="p04-mgr")
        cls.manager_user.groups.add(Group.objects.get(name="Manager"))
        cls.manager_emp = Employee.objects.create(
            employee_code="P04-MGR",
            display_name="Manager Root",
            user=cls.manager_user,
            department=cls.department,
            job_role=cls.role,
            date_joined=cls.now.date(),
        )
        cls.employee.reporting_manager = cls.manager_emp
        cls.employee.save()

        cls.other_dept = Department.objects.create(code="SALES", name="=Sales Division")
        cls.other_role = JobRole.objects.create(code="EXEC", name="Executive")
        cls.outsider = Employee.objects.create(
            employee_code="P04-OUT",
            display_name="Outsider Employee",
            department=cls.other_dept,
            job_role=cls.other_role,
            date_joined=cls.now.date(),
        )
        # Keep the cancelled history on a second employee because assignment identity
        # is unique per employee and training version.
        cls.cancelled_employee = Employee.objects.create(
            employee_code="P04-CANCELLED",
            display_name="Former Sales Employee",
            department=cls.other_dept,
            job_role=cls.other_role,
            date_joined=cls.now.date(),
        )
        cls.outsider_completed = TrainingAssignment.objects.create(
            employee=cls.outsider,
            training_version=cls.version,
            status=TrainingAssignment.Status.IN_PROGRESS,
            department_at_assignment=cls.other_dept,
            job_role_at_assignment=cls.other_role,
            assigned_by=cls.user,
            assigned_at=cls.now - timedelta(days=5),
            started_at=cls.now - timedelta(days=5),
        )
        cls.outsider_cancelled = TrainingAssignment.objects.create(
            employee=cls.cancelled_employee,
            training_version=cls.version,
            status=TrainingAssignment.Status.ASSIGNED,
            department_at_assignment=cls.other_dept,
            job_role_at_assignment=cls.other_role,
            assigned_by=cls.user,
            assigned_at=cls.now - timedelta(days=4),
        )
        cls.outsider_cancelled.status = TrainingAssignment.Status.CANCELLED
        cls.outsider_cancelled.cancelled_at = cls.now - timedelta(days=3)
        cls.outsider_cancelled.cancellation_reason = "Role changed"
        cls.outsider_cancelled.save()
        cls.cancelled_employee.is_active = False
        cls.cancelled_employee.deactivation_reason = "Historical assignment fixture"
        cls.cancelled_employee.save()

    def setUp(self):
        super().setUp()
        original_assignment = self.assignment
        self.assignment = self.outsider_completed
        try:
            self.complete_assignment()
        finally:
            self.assignment = original_assignment

    def test_md_receives_aggregate_only_executive_dashboard_and_no_individual_detail(self):
        self.client.force_login(self.md_user)

        self.assertEqual(dashboard_role(self.md_user), "company")
        self.assertEqual(dashboard_mode(self.md_user), "md")

        dashboard_resp = self.client.get(reverse("reports:dashboard"))
        self.assertEqual(dashboard_resp.status_code, 200)
        self.assertTemplateUsed(dashboard_resp, "reports/md_dashboard.html")
        self.assertNotContains(dashboard_resp, self.employee.display_name)
        self.assertNotContains(dashboard_resp, reverse("reports:assignment-report"))
        self.assertNotContains(dashboard_resp, reverse("organization:org-chart"))
        self.assertContains(dashboard_resp, reverse("reports:department-summary"))
        self.assertContains(dashboard_resp, reverse("reports:department-summary-export"))

        md_direct = self.client.get(reverse("reports:md-dashboard"))
        self.assertEqual(md_direct.status_code, 200)
        self.assertNotContains(md_direct, self.employee.display_name)
        self.assertNotContains(md_direct, reverse("reports:hr-dashboard"))

        for denied_url in (
            reverse("reports:hr-dashboard"),
            reverse("reports:assignment-report"),
            reverse("reports:assignment-report-export"),
            reverse("organization:org-chart"),
            reverse("training:assignment-list"),
            reverse("training:assignment-create"),
            reverse("training:assignment-detail", args=[self.assignment.pk]),
        ):
            with self.subTest(url=denied_url):
                self.assertEqual(self.client.get(denied_url).status_code, 403)

        # Website directory/detail routes enforce scope without enumeration or disclosure.
        for list_url in (
            reverse("organization:employee-list"),
            f"{reverse('organization:employee-list')}?q=Employee&department={self.department.pk}",
        ):
            with self.subTest(list_url=list_url):
                emp_list = self.client.get(list_url)
                self.assertEqual(emp_list.status_code, 200)
                self.assertEqual(list(emp_list.context["employees"]), [])
                self.assertEqual(emp_list.context["paginator"].count, 0)
                filter_form = emp_list.context["filter_form"]
                self.assertEqual(filter_form.fields["department"].queryset.count(), 0)
                self.assertEqual(filter_form.fields["job_role"].queryset.count(), 0)
                self.assertContains(emp_list, "No employees match the current search and filters.")
                for hidden_text in (
                    self.employee.display_name,
                    self.employee.employee_code,
                    self.outsider.display_name,
                    self.outsider.employee_code,
                    self.manager_emp.display_name,
                ):
                    self.assertNotContains(emp_list, hidden_text)

        for hidden_url in (
            reverse("organization:employee-detail", args=[self.employee.pk]),
            reverse("organization:employee-detail", args=[999999]),
            reverse("organization:employee-create"),
            reverse("organization:employee-update", args=[self.employee.pk]),
        ):
            with self.subTest(hidden_url=hidden_url):
                hidden_resp = self.client.get(hidden_url)
                self.assertEqual(hidden_resp.status_code, 404)
                self.assertNotContains(hidden_resp, self.employee.display_name, status_code=404)

        self.assertEqual(
            self.client.post(
                reverse("organization:employee-deactivate", args=[self.employee.pk]),
                {"reason": "Attempt"},
            ).status_code,
            403,
        )

    def test_md_departmental_summary_and_export_can_be_revoked_independently(self):
        self.client.force_login(self.md_user)
        summary_resp = self.client.get(reverse("reports:department-summary"))
        self.assertEqual(summary_resp.status_code, 200)
        self.assertTrue(summary_resp.context["is_aggregate_only"])
        self.assertNotContains(summary_resp, reverse("reports:assignment-report"))

        export_resp = self.client.get(reverse("reports:department-summary-export"))
        self.assertEqual(export_resp.status_code, 200)
        self.assertEqual(export_resp["Content-Type"], "text/csv; charset=utf-8")
        rows = csv_rows(export_resp)
        # Sales department name starts with '=' and must be defanged in CSV export.
        sales_row = next(row for row in rows[1:] if row[0] == "SALES")
        self.assertEqual(sales_row[1], "'=Sales Division")
        self.assertEqual(sales_row[2], "Yes")
        self.assertEqual(sales_row[3], "1")
        # 1 completed + 1 cancelled => total=2, cancelled=1, eligible=1, completion=100.0
        self.assertEqual(sales_row[4], "2")
        self.assertEqual(sales_row[7], "1")
        self.assertEqual(sales_row[8], "1")
        self.assertEqual(sales_row[10], "1")
        self.assertEqual(sales_row[11], "100.0")
        self.assertTrue(
            AuditLog.objects.filter(
                actor=self.md_user,
                action="reports.department_summary.exported",
            ).exists()
        )

        # Revoking aggregate export permission blocks CSV download without blocking summary view.
        export_perm = Permission.objects.get(
            content_type__app_label="training",
            codename="export_company_aggregate_reports",
        )
        view_perm = Permission.objects.get(
            content_type__app_label="training",
            codename="view_company_aggregate_reports",
        )
        md_group = Group.objects.get(name="MD")
        md_group.permissions.remove(export_perm)
        try:
            self.md_user = get_user_model().objects.get(pk=self.md_user.pk)
            self.client.force_login(self.md_user)
            self.assertEqual(self.client.get(reverse("reports:department-summary")).status_code, 200)
            self.assertEqual(self.client.get(reverse("reports:department-summary-export")).status_code, 403)

            md_group.permissions.remove(view_perm)
            self.md_user = get_user_model().objects.get(pk=self.md_user.pk)
            self.client.force_login(self.md_user)
            revoked_dash = self.client.get(reverse("reports:dashboard"))
            self.assertEqual(revoked_dash.status_code, 200)
            self.assertEqual(revoked_dash.context["role"], "unavailable")
            for denied in (
                reverse("reports:md-dashboard"),
                reverse("reports:department-summary"),
                reverse("reports:department-summary-export"),
            ):
                with self.subTest(revoked_url=denied):
                    self.assertEqual(self.client.get(denied).status_code, 403)
        finally:
            md_group.permissions.add(view_perm, export_perm)

    def test_hr_receives_operational_dashboard_without_employee_or_assignment_mutations(self):
        self.client.force_login(self.hr_user)
        self.assertEqual(dashboard_role(self.hr_user), "company")
        self.assertEqual(dashboard_mode(self.hr_user), "hr")

        dash = self.client.get(reverse("reports:dashboard"))
        self.assertEqual(dash.status_code, 200)
        self.assertTemplateUsed(dash, "reports/hr_dashboard.html")
        self.assertContains(dash, self.employee.display_name)
        self.assertContains(dash, reverse("reports:assignment-report"))
        self.assertContains(dash, reverse("reports:department-summary"))
        self.assertContains(dash, reverse("organization:org-chart"))
        self.assertNotContains(dash, reverse("reports:md-dashboard"))
        self.assertEqual(self.client.get(reverse("reports:hr-dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("reports:md-dashboard")).status_code, 403)

        # Read-only company directory works without exposing mutation routes or private fields.
        self.outsider.personal_email = "hr-hidden@example.test"
        self.outsider.personal_phone = "9999999999"
        self.outsider.save(update_fields=["personal_email", "personal_phone"])
        try:
            emp_list = self.client.get(reverse("organization:employee-list"))
            self.assertEqual(emp_list.status_code, 200)
            self.assertContains(emp_list, self.outsider.display_name)
            detail = self.client.get(reverse("organization:employee-detail", args=[self.outsider.pk]))
            self.assertEqual(detail.status_code, 200)
            self.assertFalse(detail.context.get("show_private_profile", False))
            self.assertNotContains(detail, "hr-hidden@example.test")
            self.assertNotContains(detail, "9999999999")
            self.assertNotContains(detail, "Edit employee")
            self.assertNotContains(detail, "Deactivate employee")
        finally:
            self.outsider.personal_email = ""
            self.outsider.personal_phone = ""
            self.outsider.save(update_fields=["personal_email", "personal_phone"])

        for hidden_mutation in (
            reverse("organization:employee-create"),
            reverse("organization:employee-update", args=[self.outsider.pk]),
        ):
            with self.subTest(hidden_mutation=hidden_mutation):
                self.assertEqual(self.client.get(hidden_mutation).status_code, 404)
        self.assertEqual(self.client.get(reverse("training:assignment-create")).status_code, 403)
        self.assertEqual(
            self.client.post(
                reverse("organization:employee-deactivate", args=[self.outsider.pk]),
                {"reason": "Attempt"},
            ).status_code,
            403,
        )

    def test_assignment_and_employee_management_alone_never_grant_reporting_or_export(self):
        assign_only = get_user_model().objects.create_user(username="p04-assign-only")
        assign_only.user_permissions.add(
            Permission.objects.get(content_type__app_label="training", codename="add_trainingassignment"),
            Permission.objects.get(content_type__app_label="organization", codename="change_employee"),
        )
        self.assertIsNone(dashboard_role(assign_only))
        self.client.force_login(assign_only)

        dash = self.client.get(reverse("reports:dashboard"))
        self.assertEqual(dash.context["role"], "unavailable")
        for url in (
            reverse("reports:md-dashboard"),
            reverse("reports:hr-dashboard"),
            reverse("reports:department-summary"),
            reverse("reports:department-summary-export"),
            reverse("reports:assignment-report"),
            reverse("reports:assignment-report-export"),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)

    def test_manager_scope_preserved_and_export_permission_revocable(self):
        self.client.force_login(self.manager_user)
        dept_resp = self.client.get(reverse("reports:department-summary"))
        self.assertEqual(dept_resp.status_code, 200)
        summary_depts = {row["department_code"] for row in dept_resp.context["department_summaries"]}
        self.assertEqual(summary_depts, {"PROD"})
        self.assertNotIn("SALES", summary_depts)

        export_resp = self.client.get(reverse("reports:assignment-report-export"))
        self.assertEqual(export_resp.status_code, 200)
        rows = csv_rows(export_resp)
        self.assertEqual({row[0] for row in rows[1:]}, {self.employee.display_name})
        self.assertTrue(
            AuditLog.objects.filter(
                actor=self.manager_user,
                action="reports.assignment_report.exported",
            ).exists()
        )

        # Revoking assignment export stops CSV downloads while report view stays accessible.
        perm = Permission.objects.get(
            content_type__app_label="training",
            codename="export_assignment_reports",
        )
        Group.objects.get(name="Manager").permissions.remove(perm)
        try:
            self.manager_user = get_user_model().objects.get(pk=self.manager_user.pk)
            self.client.force_login(self.manager_user)
            report = self.client.get(reverse("reports:assignment-report"))
            self.assertEqual(report.status_code, 200)
            self.assertFalse(report.context["can_export_report"])
            self.assertNotContains(report, reverse("reports:assignment-report-export"))
            self.assertEqual(self.client.get(reverse("reports:assignment-report-export")).status_code, 403)
            self.assertEqual(self.client.get(reverse("reports:department-summary-export")).status_code, 403)
        finally:
            Group.objects.get(name="Manager").permissions.add(perm)

    def test_admin_coordinator_custom_grants_and_mixed_roles_preserve_scope_and_dashboard_boundaries(self):
        users = get_user_model().objects
        coordinator = users.create_user(username="p04-coordinator")
        coordinator.groups.add(Group.objects.get(name="Training Coordinator"))
        admin = users.create_user(username="p04-admin")
        admin.groups.add(Group.objects.get(name="Administrator"))

        for privileged in (coordinator, admin):
            with self.subTest(role=privileged.username):
                self.assertEqual(dashboard_mode(privileged), "company")
                self.client.force_login(privileged)
                dash = self.client.get(reverse("reports:dashboard"))
                self.assertEqual(dash.status_code, 200)
                self.assertTemplateUsed(dash, "reports/dashboard.html")
                self.assertNotContains(dash, reverse("reports:md-dashboard"))
                self.assertEqual(self.client.get(reverse("reports:md-dashboard")).status_code, 403)
                self.assertEqual(self.client.get(reverse("reports:department-summary")).status_code, 200)
                self.assertEqual(self.client.get(reverse("reports:assignment-report")).status_code, 200)

        # Custom permissions without group membership stay strictly within granted authority.
        view_agg = Permission.objects.get(
            content_type__app_label="training", codename="view_company_aggregate_reports",
        )
        view_ops = Permission.objects.get(
            content_type__app_label="training", codename="view_operational_reports",
        )
        custom_agg = users.create_user(username="p04-custom-agg")
        custom_agg.user_permissions.add(view_agg)
        self.client.force_login(custom_agg)
        self.assertEqual(dashboard_mode(custom_agg), "md")
        self.assertEqual(self.client.get(reverse("reports:md-dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("reports:department-summary")).status_code, 200)
        self.assertEqual(self.client.get(reverse("reports:department-summary-export")).status_code, 403)
        self.assertEqual(self.client.get(reverse("reports:hr-dashboard")).status_code, 403)
        self.assertEqual(self.client.get(reverse("reports:assignment-report")).status_code, 403)

        view_chart = Permission.objects.get(
            content_type__app_label="organization", codename="view_organization_chart",
        )
        view_emp = Permission.objects.get(
            content_type__app_label="organization", codename="view_employee",
        )
        custom_agg_chart = users.create_user(username="p04-custom-agg-chart")
        custom_agg_chart.user_permissions.add(view_agg, view_chart, view_emp)
        self.client.force_login(custom_agg_chart)
        self.assertEqual(self.client.get(reverse("organization:org-chart")).status_code, 403)
        agg_emp_list = self.client.get(reverse("organization:employee-list"))
        self.assertEqual(agg_emp_list.status_code, 200)
        self.assertEqual(agg_emp_list.context["paginator"].count, 0)
        self.assertNotContains(agg_emp_list, self.outsider.display_name)
        self.assertEqual(
            self.client.get(reverse("organization:employee-detail", args=[self.outsider.pk])).status_code,
            404,
        )

        custom_ops = users.create_user(username="p04-custom-ops")
        custom_ops.user_permissions.add(view_ops)
        self.client.force_login(custom_ops)
        self.assertEqual(self.client.get(reverse("reports:hr-dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("reports:assignment-report")).status_code, 200)
        self.assertEqual(self.client.get(reverse("reports:md-dashboard")).status_code, 403)

        # Mixed MD + Manager keeps aggregate company dashboard, but detailed reports and org chart stay team-scoped.
        md_mgr = users.create_user(username="p04-md-mgr")
        md_mgr.groups.add(Group.objects.get(name="MD"), Group.objects.get(name="Manager"))
        Employee.objects.create(
            employee_code="P04-MDMGR",
            display_name="Executive Manager",
            user=md_mgr,
            department=self.department,
            job_role=self.role,
            date_joined=self.now.date(),
        )
        # Re-parent manager_emp under md_mgr temporarily to establish subtree without modifying shared fixtures permanently.
        self.manager_emp.reporting_manager = md_mgr.employee
        self.manager_emp.save(update_fields=["reporting_manager"])
        try:
            self.client.force_login(md_mgr)
            self.assertEqual(dashboard_mode(md_mgr), "md")
            self.assertEqual(self.client.get(reverse("reports:md-dashboard")).status_code, 200)
            self.assertEqual(self.client.get(reverse("reports:hr-dashboard")).status_code, 403)

            report_resp = self.client.get(reverse("reports:assignment-report"))
            self.assertEqual(report_resp.status_code, 200)
            self.assertEqual(report_resp.context["role"], "manager")
            report_ids = {row.pk for row in report_resp.context["assignments"]}
            self.assertEqual(report_ids, {self.assignment.pk})
            self.assertNotIn(self.outsider_completed.pk, report_ids)

            chart_resp = self.client.get(reverse("organization:org-chart"))
            self.assertEqual(chart_resp.status_code, 200)
            self.assertEqual(chart_resp.context["chart"]["scope"], "team")
            self.assertNotContains(chart_resp, self.outsider.display_name)
        finally:
            self.manager_emp.reporting_manager = None
            self.manager_emp.save(update_fields=["reporting_manager"])

        # Mixed MD + HR retains operational detail and both role dashboards without mutation authority,
        # and revoking operational permission from HR blocks HR dashboard and detailed reports.
        md_hr = users.create_user(username="p04-md-hr")
        md_hr.groups.add(Group.objects.get(name="MD"), Group.objects.get(name="HR"))
        self.client.force_login(md_hr)
        self.assertEqual(dashboard_mode(md_hr), "hr")
        self.assertEqual(self.client.get(reverse("reports:hr-dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("reports:md-dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("training:assignment-create")).status_code, 403)

        hr_group = Group.objects.get(name="HR")
        hr_group.permissions.remove(view_ops)
        try:
            self.hr_user = get_user_model().objects.get(pk=self.hr_user.pk)
            self.client.force_login(self.hr_user)
            self.assertEqual(self.client.get(reverse("reports:hr-dashboard")).status_code, 403)
            self.assertEqual(self.client.get(reverse("reports:assignment-report")).status_code, 403)
            self.assertEqual(self.client.get(reverse("reports:assignment-report-export")).status_code, 403)
        finally:
            hr_group.permissions.add(view_ops)

    def test_period_filters_null_handling_boundaries_and_historical_department_snapshot(self):
        # Transfer self.employee from PROD to SALES; historical assignment remains attributed to PROD.
        self.employee.department = self.other_dept
        self.employee.save(update_fields=["department"])
        try:
            self.client.force_login(self.hr_user)
            resp = self.client.get(reverse("reports:department-summary"))
            self.assertEqual(resp.status_code, 200)
            by_code = {row["department_code"]: row for row in resp.context["department_summaries"]}
            # Manager + self.employee + outsider: PROD has 1 current active headcount (manager) & 1 historical assignment;
            # SALES has 2 current active headcounts (employee, outsider) & 2 historical assignments.
            self.assertEqual(by_code["PROD"]["active_employee_count"], 1)
            self.assertEqual(by_code["PROD"]["total"], 1)
            self.assertEqual(by_code["SALES"]["active_employee_count"], 2)
            self.assertEqual(by_code["SALES"]["total"], 2)
        finally:
            self.employee.department = self.department
            self.employee.save(update_fields=["department"])

        # Null handling + exact local timezone day boundaries for due_at and completed_at.
        ist = ZoneInfo("Asia/Kolkata")
        with override_settings(TIME_ZONE="Asia/Kolkata"), timezone.override(ist):
            in_range_employee = Employee.objects.create(
                employee_code="P04-DUE-IN",
                display_name="In Range Employee",
                department=self.other_dept,
                job_role=self.other_role,
                date_joined=self.now.date(),
            )
            after_range_employee = Employee.objects.create(
                employee_code="P04-DUE-AFTER",
                display_name="After Range Employee",
                department=self.other_dept,
                job_role=self.other_role,
                date_joined=self.now.date(),
            )
            in_range_due = TrainingAssignment.objects.create(
                employee=in_range_employee,
                training_version=self.version,
                status=TrainingAssignment.Status.ASSIGNED,
                department_at_assignment=self.other_dept,
                job_role_at_assignment=self.other_role,
                assigned_by=self.user,
                assigned_at=datetime(2026, 3, 1, 10, 0, tzinfo=ist),
                due_at=datetime(2026, 3, 15, 23, 59, tzinfo=ist),
            )
            just_after = TrainingAssignment.objects.create(
                employee=after_range_employee,
                training_version=self.version,
                status=TrainingAssignment.Status.ASSIGNED,
                department_at_assignment=self.other_dept,
                job_role_at_assignment=self.other_role,
                assigned_by=self.user,
                assigned_at=datetime(2026, 3, 1, 10, 0, tzinfo=ist),
                due_at=datetime(2026, 3, 16, 0, 0, tzinfo=ist),
            )
            self.client.force_login(self.hr_user)
            filtered = self.client.get(
                reverse("reports:assignment-report"),
                {"date_basis": "due_at", "period": "custom", "date_from": "2026-03-15", "date_to": "2026-03-15"},
            )
            self.assertEqual(filtered.status_code, 200)
            ids = {row.pk for row in filtered.context["assignments"]}
            self.assertEqual(ids, {in_range_due.pk})
            self.assertNotIn(just_after.pk, ids)
            # Assignment with due_at=None is excluded even though its assigned_at might fall anywhere.
            self.assertNotIn(self.assignment.pk, ids)

            completed_only = self.client.get(
                reverse("reports:assignment-report"),
                {"date_basis": "completed_at", "period": "30d"},
            )
            self.assertEqual(completed_only.status_code, 200)
            completed_ids = {row.pk for row in completed_only.context["assignments"]}
            self.assertIn(self.outsider_completed.pk, completed_ids)
            self.assertNotIn(in_range_due.pk, completed_ids)

            bad_period = self.client.get(
                reverse("reports:department-summary"),
                {"period": "custom", "date_from": "2026-03-20", "date_to": "2026-03-10"},
            )
            self.assertEqual(bad_period.status_code, 400)

    def test_p04_migration_is_idempotent_and_hindi_templates_render_translated(self):
        fake_editor = SimpleNamespace(connection=SimpleNamespace(alias=DEFAULT_DB_ALIAS))
        grant_p04_migration.grant_p04_roles_and_permissions(apps, fake_editor)
        grant_p04_migration.grant_p04_roles_and_permissions(apps, fake_editor)

        self.assertTrue(Group.objects.filter(name="MD").exists())
        self.assertTrue(Group.objects.filter(name="HR").exists())

        self.client.force_login(self.md_user)
        try:
            resp_accept_hi = self.client.get(
                reverse("reports:dashboard"),
                HTTP_ACCEPT_LANGUAGE="hi",
            )
            self.assertEqual(resp_accept_hi.status_code, 200)
            self.assertEqual(resp_accept_hi.headers["Content-Language"], "hi")
            self.assertContains(resp_accept_hi, '<html lang="hi">')
            self.assertContains(resp_accept_hi, "MD कार्यकारी डैशबोर्ड")
            self.assertContains(resp_accept_hi, "विभागवार सारांश")

            # Authenticated preference must take precedence over Accept-Language on subsequent HTML requests.
            pref_hi = self.client.post(
                reverse("accounts:language"),
                {"language": "hi", "next": reverse("reports:dashboard")},
                follow=True,
                HTTP_ACCEPT_LANGUAGE="en",
            )
            self.assertEqual(pref_hi.status_code, 200)
            self.assertEqual(pref_hi.headers["Content-Language"], "hi")
            self.assertContains(pref_hi, '<html lang="hi">')
            self.assertContains(pref_hi, '<option value="hi" selected lang="hi">')
            self.assertContains(pref_hi, "MD कार्यकारी डैशबोर्ड")
            self.assertContains(pref_hi, "विभागवार सारांश")

            summary_hi = self.client.get(
                reverse("reports:department-summary"),
                HTTP_ACCEPT_LANGUAGE="en",
            )
            self.assertEqual(summary_hi.status_code, 200)
            self.assertContains(summary_hi, "विभागवार अनुपालन सारांश")

            pref_en = self.client.post(
                reverse("accounts:language"),
                {"language": "en", "next": reverse("reports:dashboard")},
                follow=True,
                HTTP_ACCEPT_LANGUAGE="hi",
            )
            self.assertEqual(pref_en.status_code, 200)
            self.assertContains(pref_en, '<html lang="en">')
            self.assertContains(pref_en, '<option value="en" selected lang="en">')
            self.assertContains(pref_en, "MD executive dashboard")
        finally:
            LanguagePreference.objects.filter(user=self.md_user).delete()

        hr_client = self.client_class()
        hr_client.force_login(self.hr_user)
        hr_hi = hr_client.get(reverse("reports:hr-dashboard"), HTTP_ACCEPT_LANGUAGE="hi")
        self.assertEqual(hr_hi.status_code, 200)
        self.assertEqual(hr_hi.headers["Content-Language"], "hi")
        self.assertContains(hr_hi, '<html lang="hi">')
        self.assertContains(hr_hi, "HR परिचालन डैशबोर्ड")


class P04PermissionContractUnitTests(SimpleTestCase):
    """Database-free unit checks for P04 dashboard separation, mixed-role scope, and capabilities."""

    def fake_user(self, *, perms=(), groups=(), is_superuser=False, employee=None):
        perm_set = set(perms)
        group_set = set(groups)
        groups_manager = Mock()
        groups_manager.filter.side_effect = lambda **kw: SimpleNamespace(
            exists=lambda: kw.get("name") in group_set or bool(set(kw.get("name__in", ())) & group_set)
        )
        user = SimpleNamespace(
            pk=42,
            id=42,
            is_authenticated=True,
            is_active=True,
            employee=employee or SimpleNamespace(is_active=True, employee_code="P04"),
            groups=groups_manager,
            has_perm=lambda perm, obj=None: perm in perm_set,
            get_full_name=lambda: "Unit Test User",
            get_username=lambda: "unit-user",
        )
        if is_superuser:
            user.is_superuser = True
        return user

    def test_role_dashboard_access_does_not_conflate_aggregate_report_permission(self):
        md = self.fake_user(
            perms={"training.view_company_aggregate_reports"},
            groups={"MD"},
        )
        hr = self.fake_user(
            perms={"training.view_company_aggregate_reports", "training.view_operational_reports"},
            groups={"HR"},
        )
        admin = self.fake_user(
            perms={
                "training.view_company_aggregate_reports",
                "training.view_operational_reports",
                "training.add_trainingassignment",
            },
            groups={"Administrator"},
        )
        custom_agg = self.fake_user(perms={"training.view_company_aggregate_reports"})
        mixed_md_hr = self.fake_user(
            perms={"training.view_company_aggregate_reports", "training.view_operational_reports"},
            groups={"MD", "HR"},
        )
        revoked_md_label = self.fake_user(
            perms={"training.view_operational_reports"},
            groups={"MD", "HR"},
        )

        self.assertTrue(can_view_md_dashboard(md))
        self.assertFalse(can_view_hr_dashboard(md))

        self.assertTrue(can_view_company_aggregate_reports(hr))
        self.assertFalse(can_view_md_dashboard(hr))
        self.assertTrue(can_view_hr_dashboard(hr))
        self.assertEqual(dashboard_mode(hr), "hr")

        self.assertFalse(can_view_md_dashboard(admin))
        self.assertEqual(dashboard_mode(admin), "company")

        self.assertTrue(can_view_md_dashboard(custom_agg))
        self.assertFalse(can_view_hr_dashboard(custom_agg))

        self.assertTrue(can_view_md_dashboard(mixed_md_hr))
        self.assertTrue(can_view_hr_dashboard(mixed_md_hr))

        self.assertFalse(can_view_md_dashboard(revoked_md_label))

    def test_detailed_assignment_scope_and_org_chart_prevent_aggregate_escalation_for_mixed_md_manager(self):
        md_mgr = self.fake_user(
            perms={
                "training.view_company_aggregate_reports",
                "organization.view_organization_chart",
                "organization.view_employee",
            },
            groups={"MD", "Manager"},
        )
        scoped_emp_qs = object()
        all_qs = object()
        active_emp = Mock()
        active_emp.filter.return_value.exists.return_value = True

        with (
            patch("reports.queries.Employee.objects", active_emp),
            patch("reports.queries.employee_scope", return_value="TEAM_EMP_SCOPE") as emp_scope_mock,
            patch("reports.queries.TrainingAssignment.objects") as ta_mgr,
            patch("organization.org_chart.Employee.objects", active_emp),
        ):
            ta_mgr.all.return_value = all_qs
            ta_mgr.filter.return_value = scoped_emp_qs
            self.assertIs(assignment_queryset_for_user(md_mgr), all_qs)
            self.assertIs(detailed_assignment_queryset_for_user(md_mgr), scoped_emp_qs)
            emp_scope_mock.assert_called_once_with(md_mgr)
            self.assertEqual(org_chart_scope_kind(md_mgr), "team")

        custom_agg_chart = self.fake_user(
            perms={
                "training.view_company_aggregate_reports",
                "organization.view_organization_chart",
                "organization.view_employee",
            },
        )
        with patch("organization.org_chart.Employee.objects") as agg_emp:
            agg_emp.filter.return_value.exists.return_value = False
            with self.assertRaises(PermissionDenied):
                org_chart_scope_kind(custom_agg_chart)
            self.assertFalse(can_view_organization_chart(custom_agg_chart))

    def test_mobile_capabilities_and_directory_helper_require_effective_permissions(self):
        hr = self.fake_user(
            perms={
                "training.view_company_aggregate_reports",
                "training.export_company_aggregate_reports",
                "training.view_operational_reports",
                "training.export_assignment_reports",
                "organization.view_organization_chart",
                "organization.view_company_employee_directory",
                "organization.view_employee",
            },
            groups={"HR"},
        )
        md = self.fake_user(
            perms={
                "training.view_company_aggregate_reports",
                "training.export_company_aggregate_reports",
            },
            groups={"MD"},
        )
        custom_agg_chart = self.fake_user(
            perms={
                "training.view_company_aggregate_reports",
                "organization.view_organization_chart",
                "organization.view_employee",
            },
        )
        with patch("organization.org_chart.Employee.objects") as oc_emp, patch(
            "reports.queries.Employee.objects"
        ) as rep_emp:
            oc_emp.filter.return_value.exists.return_value = False
            rep_emp.filter.return_value.exists.return_value = False
            hr_caps = set(mobile_capabilities(hr))
            md_caps = set(mobile_capabilities(md))
            custom_agg_caps = set(mobile_capabilities(custom_agg_chart))

        self.assertIn("hr_operational_dashboard", hr_caps)
        self.assertIn("departmental_summary", hr_caps)
        self.assertNotIn("company_aggregate_dashboard", hr_caps)
        self.assertIn("company_aggregate_dashboard", md_caps)
        self.assertNotIn("hr_operational_dashboard", md_caps)
        self.assertIn("company_aggregate_dashboard", custom_agg_caps)
        self.assertNotIn("org_chart", custom_agg_caps)
        self.assertNotIn("employee_directory", custom_agg_caps)

        dir_without_view = self.fake_user(perms={"organization.view_company_employee_directory"})
        self.assertFalse(_can_view_employee_directory(dir_without_view))

    def test_shell_sidebar_separates_md_and_hr_dashboard_links(self):
        request = RequestFactory().get(reverse("reports:dashboard"))
        request.resolver_match = resolve(request.path)
        request.user = self.fake_user(is_superuser=False)
        with patch("notifications.templatetags.notification_tags.recipient_for_user", return_value=None):
            hr_html = get_template("base.html").template.render(Context({
                "request": request,
                "user": request.user,
                "perms": {},
                "csrf_token": "tok",
                "shell_role": "company",
                "shell_dashboard_mode": "hr",
                "shell_can_view_md_dashboard": False,
                "shell_can_view_hr_dashboard": True,
                "shell_can_view_departmental_summary": True,
                "shell_can_view_assignment_report": True,
            }))
        self.assertNotIn(reverse("reports:md-dashboard"), hr_html)
        self.assertIn(reverse("reports:hr-dashboard"), hr_html)

    def test_shell_assignment_viewing_does_not_require_assignment_creation(self):
        from config.context_processors import shell_navigation
        from training.permissions import can_assign_company_training, can_assign_team_training

        for groups, perms, expected in (
            ({"Manager"}, (), True),
            ({"Manager"}, {"training.view_company_aggregate_reports"}, True),
            ({"Employee"}, (), False),
        ):
            actor = self.fake_user(groups=groups, perms=perms)
            req = RequestFactory().get("/")
            req.user = actor
            with patch("organization.models.Employee.objects.filter") as employees:
                employees.return_value.exists.return_value = True
                nav = shell_navigation(req)
                self.assertEqual(nav["shell_can_view_assignments"], expected)
                self.assertFalse(can_assign_company_training(actor))
                self.assertFalse(can_assign_team_training(actor))

    def test_unsaved_orm_actors_fail_closed_across_reporting_org_chart_permissions_and_shell(self):
        from config.context_processors import _can_view_certificates, shell_navigation
        from organization.org_chart import can_view_inactive_chart_nodes
        from training.permissions import assignable_employees, can_assign_company_training, can_assign_team_training
        from .queries import (
            can_export_assignment_reports,
            can_export_company_aggregate_reports,
            can_export_departmental_summary,
            can_view_departmental_summary,
            can_view_detailed_assignment_reports,
            can_view_operational_reports,
            is_eligible_actor,
            is_manager_reporter,
            report_employee_scope,
        )

        User = get_user_model()
        unsaved_plain = User(pk=901, username="unsaved-plain", is_active=True, is_superuser=True)
        unsaved_plain.has_perm = Mock(return_value=True)
        unsaved_cached_emp = User(pk=902, username="unsaved-cached-emp", is_active=True, is_superuser=True)
        unsaved_cached_emp.has_perm = Mock(return_value=True)
        unsaved_cached_emp._meta.get_field("employee").set_cached_value(
            unsaved_cached_emp, SimpleNamespace(is_active=True),
        )

        for actor in (unsaved_plain, unsaved_cached_emp):
            with self.subTest(actor=actor.username):
                self.assertFalse(is_eligible_actor(actor))
                self.assertFalse(can_view_company_aggregate_reports(actor))
                self.assertFalse(can_view_operational_reports(actor))
                self.assertFalse(can_view_md_dashboard(actor))
                self.assertFalse(can_view_hr_dashboard(actor))
                self.assertFalse(can_export_company_aggregate_reports(actor))
                self.assertFalse(is_manager_reporter(actor))
                self.assertFalse(can_view_detailed_assignment_reports(actor))
                self.assertFalse(can_export_assignment_reports(actor))
                self.assertFalse(can_view_departmental_summary(actor))
                self.assertFalse(can_export_departmental_summary(actor))
                self.assertIsNone(dashboard_role(actor))
                self.assertIsNone(dashboard_mode(actor))
                self.assertEqual(list(report_employee_scope(actor)), [])
                self.assertEqual(list(assignment_queryset_for_user(actor)), [])
                self.assertEqual(list(detailed_assignment_queryset_for_user(actor)), [])

                self.assertFalse(can_view_organization_chart(actor))
                self.assertFalse(can_view_inactive_chart_nodes(actor))
                with self.assertRaises(PermissionDenied):
                    org_chart_scope_kind(actor)

                self.assertFalse(can_assign_company_training(actor))
                self.assertFalse(can_assign_team_training(actor))
                self.assertEqual(list(assignable_employees(actor)), [])

                self.assertFalse(_can_view_certificates(actor))
                req = RequestFactory().get("/")
                req.user = actor
                with patch("django.db.backends.base.base.BaseDatabaseWrapper.cursor") as cursor:
                    nav = shell_navigation(req)
                cursor.assert_not_called()
                self.assertIsNone(nav["shell_role"])
                self.assertIsNone(nav["shell_dashboard_mode"])
                for key, value in nav.items():
                    if key.startswith("shell_can_"):
                        self.assertFalse(value, key)

    def test_persisted_orm_actor_still_enforces_inactive_employee_eligibility(self):
        from .queries import is_eligible_actor

        User = get_user_model()
        persisted = User(pk=903, username="persisted-split-actor", is_active=True, is_superuser=True)
        persisted._state.adding = False
        persisted._state.db = "default"
        persisted._meta.get_field("employee").set_cached_value(persisted, None)
        persisted.has_perm = Mock(return_value=True)

        with patch("organization.models.Employee.objects.filter") as emp_filter:
            emp_filter.return_value.exists.return_value = True
            self.assertFalse(is_eligible_actor(persisted))
            self.assertFalse(can_view_company_aggregate_reports(persisted))
            self.assertFalse(can_view_organization_chart(persisted))
            self.assertEqual(emp_filter.call_count, 3)
            for call_args, call_kwargs in emp_filter.call_args_list:
                self.assertEqual((call_args, call_kwargs), ((), {"user_id": 903, "is_active": False}))

        with patch("organization.models.Employee.objects.filter") as emp_filter:
            emp_filter.return_value.exists.return_value = False
            self.assertTrue(can_view_operational_reports(persisted))
            self.assertTrue(can_view_organization_chart(persisted))
            self.assertEqual(emp_filter.call_count, 2)
            for call_args, call_kwargs in emp_filter.call_args_list:
                self.assertEqual((call_args, call_kwargs), ((), {"user_id": 903, "is_active": False}))
