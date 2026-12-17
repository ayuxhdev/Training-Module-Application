"""Batch 5 presentation checks. No database setup, writes, or bootstrap required."""

from datetime import date, datetime, timezone as datetime_timezone
from html.parser import HTMLParser
from types import SimpleNamespace

from django.contrib.auth.models import AnonymousUser
from django.core.paginator import Paginator
from django.forms.utils import ErrorDict
from django.template import Context
from django.template.loader import get_template, render_to_string
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from organization.forms import EmployeeDeactivateForm, EmployeeForm
from training.forms import TrainingVersionForm
from training.models import Training, TrainingAssignment, TrainingVersion

from .forms import AssignmentReportFilterForm
from .views import _period_filter_form


class Controls(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.fields = []
        self.in_form = False
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form":
            self.in_form = "language-control" not in attrs.get("class", "").split()
        if self.in_form and tag in {"input", "select", "textarea"} and attrs.get("name"):
            if attrs["name"] != "csrfmiddlewaretoken":
                self.fields.append(attrs)

    def handle_endtag(self, tag):
        if tag == "form":
            self.in_form = False


class ManagementPresentationTests(SimpleTestCase):
    databases = set()

    def setUp(self):
        self.request = RequestFactory().get("/")
        self.request.user = AnonymousUser()
        self.permissions = {
            "organization": {
                "add_employee": True, "change_employee": True,
                "add_department": True, "change_department": True,
                "add_jobrole": True, "change_jobrole": True,
            },
        }

    def test_assignment_navigation_uses_view_capability_for_section_and_link(self):
        link = 'href="' + reverse("training:assignment-list") + '"'
        for can_view in (False, True):
            with self.subTest(can_view=can_view):
                html = get_template("base.html").template.render(Context({
                    "user": SimpleNamespace(is_authenticated=True), "perms": {},
                    "shell_role": "manager", "shell_can_view_assignments": can_view,
                }))
                self.assertEqual(link in html, can_view)
                self.assertEqual('id="nav-curriculum-heading"' in html, can_view)

    def test_directory_navigation_uses_effective_permission_without_role_gate(self):
        link = 'href="' + reverse("organization:employee-list") + '"'
        for role in ("employee", "company", None):
            for permitted in (False, True):
                with self.subTest(role=role, permitted=permitted):
                    html = get_template("base.html").template.render(Context({
                        "user": SimpleNamespace(is_authenticated=True), "shell_role": role,
                        "perms": {"organization": {"view_employee": permitted}},
                    }))
                    self.assertEqual(link in html, permitted)

    def test_empty_period_query_is_valid_without_weakening_invalid_filters(self):
        empty_form = _period_filter_form(self.request)
        self.assertTrue(empty_form.is_bound)
        self.assertTrue(empty_form.is_valid(), empty_form.errors)
        self.assertEqual(empty_form.cleaned_data["date_basis"], "assigned_at")
        self.assertEqual(empty_form.cleaned_data["period"], "")

        invalid_request = RequestFactory().get("/", {"period": "not-a-period"})
        invalid_form = _period_filter_form(invalid_request)
        self.assertFalse(invalid_form.is_valid())
        self.assertIn("period", invalid_form.errors)

    def render(self, name, **context):
        return render_to_string(name, {"perms": self.permissions, **context}, request=self.request)

    def employee_form(self, *, edit=False):
        form = EmployeeForm(data={
            "employee_code": "QA-TEST", "display_name": "Garden Learner",
            "user": "7", "department": "1", "job_role": "1",
            "reporting_manager": "9", "date_joined": "2020-01-02",
        })
        # Render the real ModelForm without invoking database validation. Choice
        # labels stand in for server-provided querysets; business tests stay separate.
        for name in ("user", "department", "job_role", "reporting_manager"):
            field = form.fields[name]
            field.queryset = field.queryset.none()
            value = form.data[name]
            field.widget.choices = [("", "---------"), (value, "Selected " + name)]
        form._errors = ErrorDict()
        form.cleaned_data = {}
        if edit:
            form.instance.pk = 42
        return form

    def test_employee_create_and_edit_keep_field_order_values_csrf_and_sections(self):
        for edit in (False, True):
            with self.subTest(edit=edit):
                form = self.employee_form(edit=edit)
                html = self.render("organization/employee_form.html", form=form)
                self.assertEqual([field["name"] for field in Controls(html).fields], list(form.fields))
                for title in ("Identity and account", "Organization and reporting", "Employment details"):
                    self.assertIn(f"<legend>{title}</legend>", html)
                self.assertIn('name="csrfmiddlewaretoken"', html)
                self.assertIn('method="post"', html)
                self.assertIn('value="Garden Learner"', html)
                self.assertIn('value="2020-01-02"', html)
                self.assertIn('<option value="9" selected>', html)
                self.assertIn('for="id_display_name"', html)
                self.assertIn('<span class="visually-hidden"> (Required)</span>', html)
                self.assertNotIn('name="is_active"', html)
                self.assertNotIn('name="deactivation_reason"', html)

    def test_field_and_summary_errors_remain_visible_and_associated(self):
        form = self.employee_form()
        form.fields["display_name"].help_text = "Use the employee's display name."
        form.add_error("display_name", "Enter the employee name.")
        form.add_error(None, "Please review the profile.")
        html = self.render("organization/employee_form.html", form=form)
        self.assertIn('role="alert"', html)
        self.assertIn("Enter the employee name.", html)
        self.assertIn("Please review the profile.", html)
        self.assertIn('aria-invalid="true"', html)
        self.assertIn('id="id_display_name_helptext"', html)
        control = next(field for field in Controls(html).fields if field["name"] == "display_name")
        self.assertEqual(set(control["aria-describedby"].split()),
                         {"id_display_name_helptext", "id_display_name_error"})
        self.assertIn('value="Garden Learner"', html)

    def test_version_editor_keeps_original_fields_in_order_and_draft_actions(self):
        version = TrainingVersion(
            pk=3, training=Training(pk=1, catalog_title="Safety"), version_number=2,
        )
        form = TrainingVersionForm(instance=version, data={
            "version_number": "2", "title": "Safety draft",
            "description": "Introduction", "learning_objectives": "Work safely",
            "change_summary": "Updated introduction",
        })
        form._errors = ErrorDict()
        html = self.render("training/version_form.html", form=form)
        self.assertEqual([field["name"] for field in Controls(html).fields], list(form.fields))
        for title in ("Version identity", "Learning content", "Revision notes"):
            self.assertIn(f"<legend>{title}</legend>", html)
        self.assertIn("Save draft", html)
        self.assertIn('name="csrfmiddlewaretoken"', html)
        self.assertNotIn('name="status"', html)
        self.assertNotIn('name="published_at"', html)

    def test_version_detail_keeps_published_and_retired_content_read_only(self):
        self.permissions["training"] = {"change_trainingversion": True, "add_module": True}
        for status in ("DRAFT", "PUBLISHED", "RETIRED"):
            with self.subTest(status=status):
                version = SimpleNamespace(
                    pk=3, training_id=1, training=SimpleNamespace(catalog_title="Safety"),
                    title="Safety", version_number=2, status=status, get_status_display=status,
                    modules=SimpleNamespace(all=lambda: []),
                )
                revision = "a" * 64 if status == "DRAFT" else None
                html = self.render("training/version_detail.html", version=version, publication_revision=revision)
                if status == "DRAFT":
                    self.assertIn("Edit draft", html)
                    self.assertIn("Publish training", html)
                    self.assertIn(f'name="publication_revision" value="{revision}"', html)
                    self.assertIn("Add module", html)
                else:
                    self.assertNotIn("Edit draft", html)
                    self.assertNotIn("Publish training", html)
                    self.assertNotIn("Add module", html)
                    self.assertIn("Published and retired content cannot be edited.", html)

    def test_company_team_identity_and_overdue_counts_use_only_supplied_scope(self):
        metrics = dict(total=4, assigned=1, in_progress=1, completed=1, cancelled=1,
                       overdue=1, completion_percent=33.3)
        for role in ("company", "manager"):
            with self.subTest(role=role):
                html = self.render("reports/dashboard.html", role=role, metrics=metrics,
                                   active_employee_count=987654, department_count=2,
                                   published_training_count=3, certificates_issued=1,
                                   employees_in_scope=4, incomplete_employees=[], recent_attempts=[])
                self.assertIn(f"management-dashboard--{role}", html)
                self.assertIn("1 overdue assignment</span>", html)
                self.assertIn("33.3", html)
                if role == "manager":
                    self.assertIn("Team dashboard", html)
                    self.assertNotIn("Company dashboard", html)
                    self.assertNotIn("987654", html)
                else:
                    self.assertIn("Company dashboard", html)
                    self.assertIn("987654", html)
        metrics["overdue"] = 0
        html = self.render("reports/dashboard.html", role="manager", metrics=metrics)
        self.assertIn("0 overdue assignments</span>", html)
        self.assertNotIn('management-overdue-count is-overdue', html)

    def test_tables_keep_accessible_scroll_regions_columns_actions_and_escaping(self):
        employee = SimpleNamespace(pk=1, display_name="<unsafe>", employee_code="QA-1",
                                   department=SimpleNamespace(name="Operations"),
                                   job_role=SimpleNamespace(name="Operator"), reporting_manager=None,
                                   is_active=True)
        html = self.render("organization/employee_list.html", employees=[employee])
        self.assertIn('aria-describedby="employee-table-help"', html)
        self.assertIn('tabindex="0"', html)
        self.assertRegex(
            html,
            r'<div(?=[^>]*\bclass="[^"]*\borg-table-scroll\b)(?=[^>]*\brole="region")'
            r'(?=[^>]*\baria-label="Employees")(?=[^>]*\baria-describedby="employee-table-help")'
            r'(?=[^>]*\btabindex="0")[^>]*>',
        )
        self.assertIn("&lt;unsafe&gt;", html)
        self.assertEqual(html.count('scope="col"'), 7)
        self.assertIn('<th scope="col">Actions</th>', html)
        view_url = reverse("organization:employee-detail", args=[employee.pk])
        edit_url = reverse("organization:employee-update", args=[employee.pk])
        self.assertIn(
            f'href="{view_url}" aria-label="View employee: &lt;unsafe&gt; (QA-1)">View</a>',
            html,
        )
        self.assertIn(
            f'href="{edit_url}" aria-label="Edit employee: &lt;unsafe&gt; (QA-1)">Edit</a>',
            html,
        )
        item = SimpleNamespace(pk=1, code="OPS", name="Operations", description="Team", is_active=True)
        for title in ("Departments", "Job roles"):
            html = self.render("organization/reference_list.html", title=title, items=[item],
                               create_url="organization:department-create")
            self.assertIn('aria-describedby="reference-table-help"', html)
            self.assertIn('aria-label="Edit ', html)
            self.assertIn("management-table-region", html)
        self.permissions = {"organization": {}}
        employee_html = self.render("organization/employee_list.html", employees=[employee])
        self.assertIn(f'href="{view_url}"', employee_html)
        self.assertNotIn(f'href="{edit_url}"', employee_html)
        html = self.render("organization/reference_list.html", title="Departments", items=[item])
        self.assertNotIn('aria-label="Edit department:', html)

    def test_report_keeps_all_columns_filters_and_scroll_description(self):
        form = AssignmentReportFilterForm(assignment_queryset=TrainingAssignment.objects.none())
        paginator = Paginator([], 50)
        page_obj = paginator.get_page(None)
        html = self.render(
            "reports/assignment_report.html", role="manager", assignments=[],
            filter_form=form, paginator=paginator, page_obj=page_obj, page_query="",
        )
        self.assertEqual(html.count('scope="col"'), 11)
        self.assertIn('method="get"', html)
        self.assertIn("Apply filters", html)
        self.assertIn("Clear filters", html)
        self.assertIn("Showing 0 assignments.", html)
        self.assertIn('aria-describedby="report-table-help"', html)
        self.assertNotIn('id="report-table-help" aria-hidden="true"', html)
        self.assertEqual([field["name"] for field in Controls(html).fields], list(form.fields))
        self.assertRegex(
            html,
            r'<label class="report-checkbox-control" for="id_overdue_only">\s*'
            r'<input[^>]*\btype="checkbox"[^>]*\bid="id_overdue_only"[^>]*>\s*'
            r'<span>Overdue only</span>\s*</label>',
        )

    def test_assignment_report_pagination_links_preserve_filters_and_are_accessible(self):
        form = AssignmentReportFilterForm(assignment_queryset=TrainingAssignment.objects.none())
        rows = [
            SimpleNamespace(
                employee=SimpleNamespace(display_name=f"Employee {number}"),
                department_at_assignment=SimpleNamespace(name="Operations"),
                job_role_at_assignment=SimpleNamespace(name="Operator"),
                training_version=SimpleNamespace(
                    training=SimpleNamespace(catalog_title="Safety"),
                    title="Safety", version_number=1,
                ),
                assigned_at=datetime(2026, 1, 1, tzinfo=datetime_timezone.utc),
                due_at=None,
                status="ASSIGNED",
                get_status_display=lambda: "Assigned",
                is_overdue=False,
                completed_at=None,
                certificate=None,
            )
            for number in range(51)
        ]
        paginator = Paginator(rows, 50)
        def render_page(page_number):
            page_obj = paginator.get_page(page_number)
            return self.render(
                "reports/assignment_report.html", role="manager",
                assignments=page_obj.object_list, filter_form=form, paginator=paginator,
                page_obj=page_obj, page_query="status=ASSIGNED&department=3",
            )

        html = render_page("2")
        self.assertIn("Showing 51-51 of 51 assignments.", html)
        self.assertIn("Page 2 of 2", html)
        self.assertIn(
            'href="?status=ASSIGNED&amp;department=3&amp;page=1"',
            html,
        )
        self.assertIn('rel="prev" aria-label="Previous page"', html)
        self.assertIn('aria-disabled="true">Next</span>', html)

        first_page_html = render_page("1")
        self.assertIn('rel="next" aria-label="Next page"', first_page_html)
        self.assertIn('aria-disabled="true">Previous</span>', first_page_html)

    def test_deactivation_reason_validation_and_presentation_are_preserved(self):
        for reason in ("", " " * 3, "x" * 1001):
            self.assertFalse(EmployeeDeactivateForm({"reason": reason}).is_valid())
        valid = EmployeeDeactivateForm({"reason": "  Employment ended  "})
        self.assertTrue(valid.is_valid())
        self.assertEqual(valid.cleaned_data["reason"], "Employment ended")
        employee = SimpleNamespace(pk=1, user_id=2, display_name="Learner", employee_code="QA-1",
                                   department=SimpleNamespace(name="Operations"),
                                   job_role=SimpleNamespace(name="Operator"), reporting_manager=None,
                                   date_joined=date(2020, 1, 2), is_active=True, user=None)
        html = self.render("organization/employee_detail.html", employee=employee,
                           user=SimpleNamespace(id=3, is_authenticated=False))
        self.assertIn('name="reason"', html)
        self.assertIn('maxlength="1000"', html)
        self.assertIn("Deactivate employee", html)
        self.permissions = {"organization": {}}
        html = self.render("organization/employee_detail.html", employee=employee)
        self.assertNotIn('name="reason"', html)
