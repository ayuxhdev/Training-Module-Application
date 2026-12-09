"""Focused API regression tests for P04 MD/HR/Manager dashboards, dept summary, period filters, and org chart."""

import csv
from datetime import timedelta
import io

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from audit.models import AuditLog
from config.model_test_utils import CurriculumTestCase
from organization.models import Department, Employee
from training.models import TrainingAssignment


def jwt_client(user):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer " + str(RefreshToken.for_user(user).access_token))
    return client


def csv_rows(response):
    content = b"".join(response.streaming_content).decode("utf-8")
    return list(csv.reader(io.StringIO(content)))


class P04ReportingApiTests(CurriculumTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        users = get_user_model().objects
        cls.md = users.create_user(username="api-p04-md")
        cls.md.groups.add(Group.objects.get(name="MD"))

        cls.hr = users.create_user(username="api-p04-hr")
        cls.hr.groups.add(Group.objects.get(name="HR"))

        cls.manager = users.create_user(username="api-p04-mgr")
        cls.manager.groups.add(Group.objects.get(name="Manager"))
        cls.manager_emp = Employee.objects.create(
            employee_code="APIP04-MGR",
            display_name="API Manager",
            user=cls.manager,
            department=cls.department,
            job_role=cls.role,
            date_joined=cls.now.date(),
        )
        cls.employee.reporting_manager = cls.manager_emp
        cls.employee.save()

        cls.other_dept = Department.objects.create(code="FIN", name="Finance")
        cls.outsider = Employee.objects.create(
            employee_code="APIP04-OUT",
            display_name="API Outsider",
            department=cls.other_dept,
            job_role=cls.role,
            date_joined=cls.now.date(),
            personal_email="private@example.com",
        )
        cls.outsider_assignment = TrainingAssignment.objects.create(
            employee=cls.outsider,
            training_version=cls.version,
            status=TrainingAssignment.Status.IN_PROGRESS,
            department_at_assignment=cls.other_dept,
            job_role_at_assignment=cls.role,
            assigned_by=cls.user,
            assigned_at=cls.now - timedelta(days=3),
            started_at=cls.now - timedelta(days=3),
        )

    def setUp(self):
        super().setUp()
        original_assignment = self.assignment
        self.assignment = self.outsider_assignment
        try:
            self.complete_assignment()
        finally:
            self.assignment = original_assignment

    def test_capabilities_match_p04_role_separation(self):
        md_caps = set(jwt_client(self.md).get("/api/v1/auth/me/").data["capabilities"])
        self.assertTrue({"management_workspace", "company_aggregate_dashboard", "departmental_summary", "department_summary_export"} <= md_caps)
        self.assertTrue({"company_dashboard", "hr_operational_dashboard", "assignment_report", "assignment_report_export", "organization_chart", "organization.view_employee"}.isdisjoint(md_caps))

        hr_caps = set(jwt_client(self.hr).get("/api/v1/auth/me/").data["capabilities"])
        self.assertTrue({"management_workspace", "hr_operational_dashboard", "company_dashboard", "departmental_summary", "department_summary_export", "assignment_report", "assignment_report_export", "organization_chart", "organization.view_company_employee_directory", "organization.view_employee"} <= hr_caps)
        self.assertNotIn("company_aggregate_dashboard", hr_caps)
        self.assertTrue({"organization.add_employee", "organization.change_employee", "training.add_trainingassignment"}.isdisjoint(hr_caps))

        assign_only = get_user_model().objects.create_user(username="api-p04-assign-only")
        assign_only.user_permissions.add(
            Permission.objects.get(content_type__app_label="training", codename="add_trainingassignment"),
        )
        assign_caps = set(jwt_client(assign_only).get("/api/v1/auth/me/").data["capabilities"])
        self.assertTrue({"company_aggregate_dashboard", "hr_operational_dashboard", "assignment_report", "departmental_summary"}.isdisjoint(assign_caps))

    def test_md_executive_api_is_aggregate_only_and_denies_detailed_and_org_chart_endpoints(self):
        client = jwt_client(self.md)
        dash = client.get("/api/v1/management/dashboard/")
        self.assertEqual(dash.status_code, 200)
        self.assertEqual(dash.data["scope"], "company")
        self.assertEqual(dash.data["dashboard_mode"], "executive")
        self.assertFalse(dash.data["can_view_detailed_reports"])
        self.assertEqual(dash.data["recent_failures"], [])
        self.assertEqual(dash.data["incomplete_employees"], [])
        self.assertGreaterEqual(len(dash.data["department_summaries"]), 2)

        dept_summary = client.get("/api/v1/management/reports/departments/?date_basis=completed_at&period=7d")
        self.assertEqual(dept_summary.status_code, 200)
        self.assertTrue(dept_summary.data["is_aggregate_only"])
        self.assertEqual(dept_summary.data["metrics"]["completed"], 1)

        csv_resp = client.get("/api/v1/management/reports/departments/export/")
        self.assertEqual(csv_resp.status_code, 200)
        self.assertEqual(csv_resp["Content-Type"], "text/csv; charset=utf-8")
        rows = csv_rows(csv_resp)
        self.assertEqual(rows[0][0], "Department code")
        self.assertTrue(
            AuditLog.objects.filter(actor=self.md, action="reports.department_summary.exported").exists()
        )

        self.assertEqual(
            client.get("/api/v1/management/dashboard/?period=custom&date_from=2026-05-10&date_to=2026-05-01").status_code,
            400,
        )

        for denied in (
            "/api/v1/management/reports/assignments/",
            "/api/v1/management/reports/assignments/export/",
            "/api/v1/management/org-chart/",
            "/api/v1/management/employees/",
            f"/api/v1/management/employees/{self.outsider.pk}/",
            f"/api/v1/management/employees/{self.employee.pk}/assignments/",
            f"/api/v1/management/employees/{self.outsider.pk}/assignments/",
        ):
            with self.subTest(path=denied):
                self.assertEqual(client.get(denied).status_code, 403)

    def test_employee_assignments_endpoint_enforces_p04_monitoring_boundaries(self):
        # Aggregate-only MD and custom aggregate grants cannot monitor employee assignments.
        for actor in (self.md,):
            actor_client = jwt_client(actor)
            for target in (self.employee, self.outsider):
                with self.subTest(actor=actor.username, target=target.pk):
                    self.assertEqual(
                        actor_client.get(f"/api/v1/management/employees/{target.pk}/assignments/").status_code,
                        403,
                    )

        custom_agg = get_user_model().objects.create_user(username="api-p04-custom-agg-emp-assign")
        custom_agg.user_permissions.add(
            Permission.objects.get(content_type__app_label="training", codename="view_company_aggregate_reports"),
            Permission.objects.get(content_type__app_label="organization", codename="view_organization_chart"),
            Permission.objects.get(content_type__app_label="organization", codename="view_employee"),
        )
        self.assertEqual(
            jwt_client(custom_agg).get(f"/api/v1/management/employees/{self.employee.pk}/assignments/").status_code,
            403,
        )

        # HR retains operational monitoring across departments.
        hr_client = jwt_client(self.hr)
        hr_emp = hr_client.get(f"/api/v1/management/employees/{self.employee.pk}/assignments/")
        self.assertEqual(hr_emp.status_code, 200)
        self.assertEqual([row["id"] for row in hr_emp.data["results"]], [self.assignment.pk])
        hr_out = hr_client.get(f"/api/v1/management/employees/{self.outsider.pk}/assignments/")
        self.assertEqual(hr_out.status_code, 200)
        self.assertEqual([row["id"] for row in hr_out.data["results"]], [self.outsider_assignment.pk])

        # Explicit global assignment-management authority grants company monitoring while active,
        # and stays blocked on split-state inactive linked Employees.
        global_actor = get_user_model().objects.create_user(username="api-p04-global-assign")
        global_actor.user_permissions.add(
            Permission.objects.get(content_type__app_label="training", codename="add_trainingassignment"),
        )
        global_client = jwt_client(global_actor)
        self.assertEqual(
            global_client.get(f"/api/v1/management/employees/{self.outsider.pk}/assignments/").status_code,
            200,
        )
        Employee.objects.create(
            employee_code="APIP04-INACT-GLOBAL",
            display_name="Inactive Global Actor",
            user=global_actor,
            department=self.department,
            job_role=self.role,
            date_joined=self.now.date(),
            is_active=False,
            deactivation_reason="Split-state actor fixture",
        )
        get_user_model().objects.filter(pk=global_actor.pk).update(is_active=True)
        self.assertEqual(
            global_client.get(f"/api/v1/management/employees/{self.outsider.pk}/assignments/").status_code,
            403,
        )

        # Mixed MD + Manager keeps recursive team scope (direct + indirect reports) while
        # excluding self, inactive subordinates, and unrelated employees.
        md_mgr = get_user_model().objects.create_user(username="api-p04-md-mgr-assign")
        md_mgr.groups.add(Group.objects.get(name="MD"), Group.objects.get(name="Manager"))
        md_mgr_emp = Employee.objects.create(
            employee_code="APIP04-MDMGR-EMP",
            display_name="API Executive Manager Assign",
            user=md_mgr,
            department=self.department,
            job_role=self.role,
            date_joined=self.now.date(),
        )
        TrainingAssignment.objects.create(
            employee=md_mgr_emp,
            training_version=self.version,
            status=TrainingAssignment.Status.ASSIGNED,
            department_at_assignment=self.department,
            job_role_at_assignment=self.role,
            assigned_by=self.user,
            assigned_at=self.now - timedelta(days=2),
        )
        mgr_assignment = TrainingAssignment.objects.create(
            employee=self.manager_emp,
            training_version=self.version,
            status=TrainingAssignment.Status.ASSIGNED,
            department_at_assignment=self.department,
            job_role_at_assignment=self.role,
            assigned_by=self.user,
            assigned_at=self.now - timedelta(days=2),
        )
        inactive_sub = Employee.objects.create(
            employee_code="APIP04-INACT-SUB",
            display_name="Inactive Subordinate",
            reporting_manager=self.manager_emp,
            department=self.department,
            job_role=self.role,
            date_joined=self.now.date(),
        )
        TrainingAssignment.objects.create(
            employee=inactive_sub,
            training_version=self.version,
            status=TrainingAssignment.Status.ASSIGNED,
            department_at_assignment=self.department,
            job_role_at_assignment=self.role,
            assigned_by=self.user,
            assigned_at=self.now - timedelta(days=2),
        )
        inactive_sub.is_active = False
        inactive_sub.deactivation_reason = "Inactive report fixture"
        inactive_sub.save()

        self.manager_emp.reporting_manager = md_mgr_emp
        self.manager_emp.save(update_fields=["reporting_manager"])
        try:
            mixed = jwt_client(md_mgr)
            direct_resp = mixed.get(f"/api/v1/management/employees/{self.manager_emp.pk}/assignments/")
            self.assertEqual(direct_resp.status_code, 200)
            self.assertEqual([row["id"] for row in direct_resp.data["results"]], [mgr_assignment.pk])

            indirect_resp = mixed.get(f"/api/v1/management/employees/{self.employee.pk}/assignments/")
            self.assertEqual(indirect_resp.status_code, 200)
            self.assertEqual([row["id"] for row in indirect_resp.data["results"]], [self.assignment.pk])

            for excluded in (md_mgr_emp, inactive_sub, self.outsider):
                with self.subTest(excluded=excluded.employee_code):
                    self.assertEqual(
                        mixed.get(f"/api/v1/management/employees/{excluded.pk}/assignments/").status_code,
                        404,
                    )
        finally:
            self.manager_emp.reporting_manager = None
            self.manager_emp.save(update_fields=["reporting_manager"])

    def test_hr_api_grants_operational_reporting_chart_and_non_private_read_only_directory(self):
        client = jwt_client(self.hr)
        dash = client.get("/api/v1/management/dashboard/")
        self.assertEqual(dash.status_code, 200)
        self.assertEqual(dash.data["dashboard_mode"], "operational")
        self.assertTrue(dash.data["can_view_detailed_reports"])
        self.assertTrue(dash.data["can_view_org_chart"])

        chart = client.get("/api/v1/management/org-chart/")
        self.assertEqual(chart.status_code, 200)
        self.assertEqual(chart.data["scope"], "company")
        self.assertTrue(chart.data["can_include_inactive"])

        detail = client.get(f"/api/v1/management/employees/{self.outsider.pk}/")
        self.assertEqual(detail.status_code, 200)
        self.assertNotIn("personal_email", detail.data)
        self.assertEqual(client.post("/api/v1/management/employees/", {}).status_code, 403)
        self.assertEqual(client.patch(f"/api/v1/management/employees/{self.outsider.pk}/", {}).status_code, 403)

    def test_manager_api_scope_and_assignment_report_period_filter(self):
        client = jwt_client(self.manager)
        dept_summary = client.get("/api/v1/management/reports/departments/")
        self.assertEqual(dept_summary.status_code, 200)
        self.assertEqual(dept_summary.data["scope"], "team")
        self.assertEqual({row["department_code"] for row in dept_summary.data["results"]}, {"PROD"})

        chart = client.get("/api/v1/management/org-chart/?include_inactive=true")
        self.assertEqual(chart.status_code, 200)
        self.assertEqual(chart.data["scope"], "team")
        self.assertFalse(chart.data["include_inactive"])
        self.assertEqual(chart.data["total_nodes"], 2)

        completed_only = client.get("/api/v1/management/reports/assignments/?date_basis=completed_at&period=30d")
        self.assertEqual(completed_only.status_code, 200)
        self.assertEqual(completed_only.data["count"], 0)

        # Mixed MD + Manager keeps aggregate company dashboard, while detailed report, org chart, and directory remain team-scoped.
        md_mgr = get_user_model().objects.create_user(username="api-p04-md-mgr")
        md_mgr.groups.add(Group.objects.get(name="MD"), Group.objects.get(name="Manager"))
        md_mgr_emp = Employee.objects.create(
            employee_code="APIP04-MDMGR",
            display_name="API Executive Manager",
            user=md_mgr,
            department=self.department,
            job_role=self.role,
            date_joined=self.now.date(),
        )
        self.manager_emp.reporting_manager = md_mgr_emp
        self.manager_emp.save(update_fields=["reporting_manager"])
        try:
            mixed = jwt_client(md_mgr)
            mixed_dash = mixed.get("/api/v1/management/dashboard/")
            self.assertEqual(mixed_dash.status_code, 200)
            self.assertEqual(mixed_dash.data["dashboard_mode"], "executive")

            mixed_report = mixed.get("/api/v1/management/reports/assignments/")
            self.assertEqual(mixed_report.status_code, 200)
            self.assertEqual({row["id"] for row in mixed_report.data["results"]}, {self.assignment.pk})

            mixed_chart = mixed.get("/api/v1/management/org-chart/")
            self.assertEqual(mixed_chart.status_code, 200)
            self.assertEqual(mixed_chart.data["scope"], "team")
            self.assertEqual(mixed_chart.data["total_nodes"], 3)

            mixed_dir = mixed.get("/api/v1/management/employees/")
            self.assertEqual(mixed_dir.status_code, 200)
            self.assertNotIn(self.outsider.pk, {row["id"] for row in mixed_dir.data["results"]})
            self.assertEqual(mixed.get(f"/api/v1/management/employees/{self.outsider.pk}/").status_code, 404)
        finally:
            self.manager_emp.reporting_manager = None
            self.manager_emp.save(update_fields=["reporting_manager"])

        # Custom grants: aggregate reporting permission never expands org-chart or employee directory API scope.
        view_agg = Permission.objects.get(
            content_type__app_label="training", codename="view_company_aggregate_reports",
        )
        view_chart = Permission.objects.get(
            content_type__app_label="organization", codename="view_organization_chart",
        )
        view_emp = Permission.objects.get(
            content_type__app_label="organization", codename="view_employee",
        )
        view_dir = Permission.objects.get(
            content_type__app_label="organization", codename="view_company_employee_directory",
        )
        view_ops = Permission.objects.get(
            content_type__app_label="training", codename="view_operational_reports",
        )

        custom_chart = get_user_model().objects.create_user(username="api-p04-custom-agg-chart")
        custom_chart.user_permissions.add(view_agg, view_chart)
        custom_chart_client = jwt_client(custom_chart)
        self.assertEqual(custom_chart_client.get("/api/v1/management/dashboard/").status_code, 200)
        self.assertEqual(custom_chart_client.get("/api/v1/management/org-chart/").status_code, 403)
        self.assertEqual(custom_chart_client.get("/api/v1/management/employees/").status_code, 403)
        self.assertEqual(custom_chart_client.get("/api/v1/management/reports/assignments/").status_code, 403)

        custom_dir = get_user_model().objects.create_user(username="api-p04-custom-agg-emp")
        custom_dir.user_permissions.add(view_agg, view_emp)
        custom_dir_client = jwt_client(custom_dir)
        self.assertEqual(custom_dir_client.get("/api/v1/management/employees/").data["count"], 0)
        self.assertEqual(custom_dir_client.get(f"/api/v1/management/employees/{self.outsider.pk}/").status_code, 404)

        # Opt-in directory chart without view_employee opens company chart API but still denies employee directory API.
        custom_chart.user_permissions.add(view_dir)
        self.assertEqual(custom_chart_client.get("/api/v1/management/org-chart/").status_code, 200)
        self.assertEqual(custom_chart_client.get("/api/v1/management/employees/").status_code, 403)
        self.assertEqual(custom_chart_client.get(f"/api/v1/management/employees/{self.outsider.pk}/").status_code, 403)

        # Mixed MD + HR keeps operational API access without mutation permissions; revoking directory/operational
        # permissions drops HR back to aggregate-only even while retaining MD/HR groups.
        md_hr = get_user_model().objects.create_user(username="api-p04-md-hr")
        md_hr.groups.add(Group.objects.get(name="MD"), Group.objects.get(name="HR"))
        md_hr_client = jwt_client(md_hr)
        self.assertEqual(md_hr_client.get("/api/v1/management/dashboard/").data["dashboard_mode"], "operational")
        self.assertEqual(md_hr_client.get("/api/v1/management/org-chart/").status_code, 200)
        self.assertEqual(md_hr_client.get(f"/api/v1/management/employees/{self.outsider.pk}/").status_code, 200)
        self.assertEqual(md_hr_client.post("/api/v1/management/employees/", {}).status_code, 403)

        hr_group = Group.objects.get(name="HR")
        hr_group.permissions.remove(view_dir, view_ops)
        try:
            refreshed_hr = get_user_model().objects.get(pk=self.hr.pk)
            revoked_client = jwt_client(refreshed_hr)
            self.assertEqual(revoked_client.get("/api/v1/management/reports/departments/").status_code, 200)
            self.assertEqual(revoked_client.get("/api/v1/management/org-chart/").status_code, 403)
            self.assertEqual(revoked_client.get("/api/v1/management/reports/assignments/").status_code, 403)
            self.assertEqual(revoked_client.get("/api/v1/management/employees/").data["count"], 0)
            self.assertEqual(revoked_client.get(f"/api/v1/management/employees/{self.outsider.pk}/").status_code, 404)
        finally:
            hr_group.permissions.add(view_dir, view_ops)
