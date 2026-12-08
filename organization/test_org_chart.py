"""Tests for the P04 visual organization chart built from Employee.reporting_manager."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied
from django.db.models import QuerySet
from django.urls import reverse

from config.model_test_utils import CurriculumTestCase
from organization.models import Department, Employee, JobRole
from organization.org_chart import build_organization_chart


class OrganizationChartTests(CurriculumTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        users = get_user_model().objects
        cls.hr_user = users.create_user(username="orgchart-hr")
        cls.hr_user.groups.add(Group.objects.get(name="HR"))

        cls.md_user = users.create_user(username="orgchart-md")
        cls.md_user.groups.add(Group.objects.get(name="MD"))

        cls.director_user = users.create_user(username="orgchart-director")
        cls.director_user.groups.add(Group.objects.get(name="Manager"))
        cls.director = Employee.objects.create(
            employee_code="OC-DIR",
            display_name="Director Superior",
            designation="Director",
            user=cls.director_user,
            department=cls.department,
            job_role=cls.role,
            date_joined=cls.now.date(),
        )

        cls.manager_user = users.create_user(username="orgchart-manager")
        cls.manager_user.groups.add(Group.objects.get(name="Manager"))
        cls.manager = Employee.objects.create(
            employee_code="OC-MGR",
            display_name="Team Manager",
            designation="Supervisor",
            reporting_manager=cls.director,
            user=cls.manager_user,
            department=cls.department,
            job_role=cls.role,
            date_joined=cls.now.date(),
        )

        cls.employee.reporting_manager = cls.manager
        cls.employee.save()

        cls.second_dept = Department.objects.create(code="QA", name="Quality Assurance")
        cls.second_role = JobRole.objects.create(code="INSP", name="Inspector")
        cls.nested_child = Employee.objects.create(
            employee_code="OC-CHILD",
            display_name="Nested Specialist",
            reporting_manager=cls.employee,
            department=cls.second_dept,
            job_role=cls.second_role,
            date_joined=cls.now.date(),
        )
        cls.inactive_child = Employee.objects.create(
            employee_code="OC-INACT",
            display_name="Inactive Specialist",
            reporting_manager=cls.manager,
            department=cls.department,
            job_role=cls.role,
            date_joined=cls.now.date(),
            is_active=False,
            deactivation_reason="Separated",
        )

    def test_hr_views_company_org_chart_and_inactive_toggle(self):
        self.client.force_login(self.hr_user)
        resp = self.client.get(reverse("organization:org-chart"))
        self.assertEqual(resp.status_code, 200)
        chart = resp.context["chart"]
        self.assertEqual(chart["scope"], "company")
        self.assertTrue(chart["can_include_inactive"])
        self.assertEqual(chart["total_nodes"], 4)
        self.assertContains(resp, self.director.display_name)
        self.assertContains(resp, self.nested_child.display_name)
        self.assertNotContains(resp, self.inactive_child.display_name)

        with_inactive = self.client.get(reverse("organization:org-chart"), {"include_inactive": "1"})
        self.assertEqual(with_inactive.status_code, 200)
        self.assertEqual(with_inactive.context["chart"]["total_nodes"], 5)
        self.assertContains(with_inactive, self.inactive_child.display_name)

        dept_filtered = self.client.get(reverse("organization:org-chart"), {"department": self.second_dept.pk})
        self.assertEqual(dept_filtered.status_code, 200)
        self.assertEqual(dept_filtered.context["chart"]["total_nodes"], 1)
        self.assertEqual(dept_filtered.context["chart"]["roots"][0]["id"], self.nested_child.pk)

        invalid = self.client.get(reverse("organization:org-chart"), {"department": "bad"})
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(invalid.context["chart"]["scope"], "company")

    def test_manager_sees_only_subtree_without_out_of_scope_superior_or_inactive_nodes(self):
        self.client.force_login(self.manager_user)
        resp = self.client.get(reverse("organization:org-chart"), {"include_inactive": "1"})
        self.assertEqual(resp.status_code, 200)
        chart = resp.context["chart"]
        self.assertEqual(chart["scope"], "team")
        self.assertFalse(chart["can_include_inactive"])
        self.assertFalse(chart["include_inactive"])
        # Only Manager -> Employee -> Nested Specialist (excludes Director superior and Inactive Specialist).
        self.assertEqual(chart["total_nodes"], 3)
        self.assertEqual(len(chart["roots"]), 1)
        self.assertEqual(chart["roots"][0]["id"], self.manager.pk)
        self.assertEqual(chart["roots"][0]["direct_report_count"], 1)
        self.assertEqual(chart["roots"][0]["descendant_count"], 2)
        self.assertNotContains(resp, self.director.display_name)
        self.assertNotContains(resp, self.inactive_child.display_name)

    def test_md_and_employee_denied_by_default_and_cycle_guard_terminates(self):
        self.client.force_login(self.md_user)
        self.assertEqual(self.client.get(reverse("organization:org-chart")).status_code, 403)

        self.client.force_login(self.employee_user)
        self.assertEqual(self.client.get(reverse("organization:org-chart")).status_code, 403)

        # Company aggregate reporting + org-chart permission alone must NOT grant named employee chart scope.
        chart_perm = Permission.objects.get(
            content_type__app_label="organization",
            codename="view_organization_chart",
        )
        dir_perm = Permission.objects.get(
            content_type__app_label="organization",
            codename="view_company_employee_directory",
        )
        self.md_user.user_permissions.add(chart_perm)
        try:
            md_user = get_user_model().objects.get(pk=self.md_user.pk)
            self.client.force_login(md_user)
            self.assertEqual(self.client.get(reverse("organization:org-chart")).status_code, 403)
            with self.assertRaises(PermissionDenied):
                build_organization_chart(md_user)

            # Separate company directory authorization enables company org chart with profile links still disabled
            # when view_employee is absent.
            md_user.user_permissions.add(dir_perm)
            md_user = get_user_model().objects.get(pk=md_user.pk)
            chart = build_organization_chart(md_user)
            self.assertEqual(chart["scope"], "company")
            self.assertFalse(chart["roots"][0]["can_view_profile"])

            self.client.force_login(md_user)
            resp = self.client.get(reverse("organization:org-chart"))
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.context["chart"]["scope"], "company")
            self.assertFalse(resp.context["chart"]["roots"][0]["can_view_profile"])
        finally:
            self.md_user.user_permissions.remove(chart_perm, dir_perm)
            self.md_user = get_user_model().objects.get(pk=self.md_user.pk)

        # Direct database cycle between Director and Manager terminates cleanly.
        # Inject invalid legacy hierarchy data without weakening Employee.save validation.
        QuerySet.update(
            Employee.objects.filter(pk=self.director.pk),
            reporting_manager_id=self.nested_child.pk,
        )
        try:
            chart = build_organization_chart(self.hr_user)
            self.assertEqual(chart["total_nodes"], 4)
        finally:
            QuerySet.update(
                Employee.objects.filter(pk=self.director.pk),
                reporting_manager_id=None,
            )

    def test_mixed_md_manager_without_company_directory_stays_team_scoped(self):
        # Mixed MD + Manager without separate company directory permission stays team-scoped.
        manager_group = Group.objects.get(name="Manager")
        self.md_user.groups.add(manager_group)
        md_user = get_user_model().objects.get(pk=self.md_user.pk)
        md_emp = Employee.objects.create(
            employee_code="OC-MDMGR",
            display_name="MD Manager",
            reporting_manager=self.director,
            user=md_user,
            department=self.department,
            job_role=self.role,
            date_joined=self.now.date(),
        )
        try:
            mixed_chart = build_organization_chart(md_user)
            self.assertEqual(mixed_chart["scope"], "team")
            self.assertEqual(mixed_chart["total_nodes"], 1)
            self.assertEqual(mixed_chart["roots"][0]["id"], md_emp.pk)

            self.client.force_login(md_user)
            resp = self.client.get(reverse("organization:org-chart"))
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.context["chart"]["scope"], "team")
            self.assertEqual(resp.context["chart"]["total_nodes"], 1)
            self.assertEqual(resp.context["chart"]["roots"][0]["id"], md_emp.pk)
        finally:
            md_user.groups.remove(manager_group)
            self.md_user = get_user_model().objects.get(pk=self.md_user.pk)

    def test_hindi_localization_renders_org_chart_headings(self):
        self.client.force_login(self.hr_user)
        resp = self.client.get(
            reverse("organization:org-chart"),
            HTTP_ACCEPT_LANGUAGE="hi",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers["Content-Language"], "hi")
        self.assertContains(resp, "संगठन चार्ट")
