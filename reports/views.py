import csv
import unicodedata

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import BooleanField, Case, Count, Q, Value, When
from django.http import StreamingHttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET

from certifications.models import Certificate
from organization.models import Department, Employee
from organization.org_chart import can_view_organization_chart
from training.models import TrainingAssignment
from training.permissions import can_assign_company_training, can_assign_team_training
from training.views import assignment_scope

from .forms import AssignmentReportFilterForm, PeriodFilterForm
from .queries import (
    apply_period_filter,
    assignment_metrics,
    assignment_queryset_for_user,
    can_export_assignment_reports,
    can_export_departmental_summary,
    can_view_company_aggregate_reports,
    can_view_departmental_summary,
    can_view_detailed_assignment_reports,
    can_view_hr_dashboard,
    can_view_md_dashboard,
    can_view_operational_reports,
    dashboard_mode,
    dashboard_role,
    departmental_summary_rows,
    detailed_assignment_queryset_for_user,
    incomplete_employee_rows,
    overdue_assignments,
    overdue_condition,
    published_training_count,
    recent_attempts,
    record_report_export,
    report_employee_scope,
)

ASSIGNMENT_REPORT_PAGE_SIZE = 50
ASSIGNMENT_REPORT_EXPORT_CHUNK_SIZE = 1000
ASSIGNMENT_REPORT_EXPORT_MAX_ROWS = 10000
ASSIGNMENT_REPORT_CSV_HEADERS = (
    "Employee",
    "Department",
    "Job role",
    "Training",
    "Version",
    "Assigned",
    "Deadline",
    "Status",
    "Overdue",
    "Completed",
    "Certificate",
)
DEPARTMENT_SUMMARY_CSV_HEADERS = (
    "Department code",
    "Department name",
    "Department active",
    "Current active headcount",
    "Total assignments (historical dept)",
    "Assigned",
    "In progress",
    "Completed",
    "Cancelled",
    "Overdue",
    "Eligible assignments",
    "Completion percent",
)


def _assignment_rows(queryset, as_of=None):
    rows = queryset.select_related(
        "employee",
        "department_at_assignment",
        "job_role_at_assignment",
        "training_version__training",
        "certificate",
    )
    if as_of is None:
        return rows
    return rows.annotate(
        is_overdue=Case(
            When(overdue_condition(as_of), then=Value(True)),
            default=Value(False),
            output_field=BooleanField(),
        ),
    )


def _safe_csv_cell(value):
    text = "" if value is None else str(value)
    first_value = 0
    while first_value < len(text) and (
        text[first_value].isspace()
        or unicodedata.category(text[first_value]).startswith("C")
    ):
        first_value += 1
    if first_value < len(text) and text[first_value] in "=+-@":
        return f"'{text}"
    return text


class _CsvEcho:
    def write(self, value):
        return value


def _assignment_report_csv_stream(assignments):
    writer = csv.writer(_CsvEcho(), lineterminator="\r\n")
    yield writer.writerow(ASSIGNMENT_REPORT_CSV_HEADERS)
    for assignment in assignments.iterator(chunk_size=ASSIGNMENT_REPORT_EXPORT_CHUNK_SIZE):
        try:
            certificate = assignment.certificate
        except Certificate.DoesNotExist:
            certificate = None
        certificate_status = (
            "Revoked" if certificate.revoked_at else "Issued"
        ) if certificate else "Not issued"
        yield writer.writerow([
            _safe_csv_cell(assignment.employee.display_name),
            _safe_csv_cell(assignment.department_at_assignment.name),
            _safe_csv_cell(assignment.job_role_at_assignment.name),
            _safe_csv_cell(assignment.training_version.training.catalog_title),
            _safe_csv_cell(
                f"{assignment.training_version.title} · Version "
                f"{assignment.training_version.version_number}"
            ),
            assignment.assigned_at.isoformat(),
            assignment.due_at.isoformat() if assignment.due_at else "",
            _safe_csv_cell(assignment.get_status_display()),
            "Yes" if assignment.is_overdue else "No",
            assignment.completed_at.isoformat() if assignment.completed_at else "",
            certificate_status,
        ])


def _department_summary_csv_stream(rows):
    writer = csv.writer(_CsvEcho(), lineterminator="\r\n")
    yield writer.writerow(DEPARTMENT_SUMMARY_CSV_HEADERS)
    for row in rows:
        yield writer.writerow([
            _safe_csv_cell(row["department_code"]),
            _safe_csv_cell(row["department_name"]),
            "Yes" if row["is_active"] else "No",
            row["active_employee_count"],
            row["total"],
            row["assigned"],
            row["in_progress"],
            row["completed"],
            row["cancelled"],
            row["overdue"],
            row["eligible"],
            row["completion_percent"],
        ])


def _period_query_string(request):
    query = request.GET.copy()
    query.pop("page", None)
    return query.urlencode()


def _can_view_employee_directory(user):
    return bool(
        dashboard_role(user) is not None
        and user.has_perm("organization.view_employee")
        and (
            user.has_perm("organization.change_employee")
            or user.has_perm("organization.view_company_employee_directory")
            or dashboard_role(user) == "manager"
        )
    )


def _dashboard_action_flags(user):
    return {
        "can_view_report": can_view_detailed_assignment_reports(user),
        "can_export_report": can_export_assignment_reports(user),
        "can_view_departmental_summary": can_view_departmental_summary(user),
        "can_export_summary": can_export_departmental_summary(user),
        "can_view_org_chart": can_view_organization_chart(user),
        "can_view_assignments": can_assign_company_training(user) or can_assign_team_training(user),
        "can_view_employee_directory": _can_view_employee_directory(user),
    }


def _personal_learning_summary(user):
    employee = Employee.objects.filter(user_id=user.pk, is_active=True).only("pk").first()
    if employee is None:
        return None

    now = timezone.now()
    assignments = TrainingAssignment.objects.filter(employee_id=employee.pk)
    counts = assignments.aggregate(
        total=Count("pk"),
        completed=Count("pk", filter=Q(status=TrainingAssignment.Status.COMPLETED)),
        in_progress=Count("pk", filter=Q(status=TrainingAssignment.Status.IN_PROGRESS)),
    )
    next_due = assignments.filter(
        status__in=(TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS),
        due_at__gte=now,
    ).order_by("due_at", "pk").values_list("due_at", flat=True).first()
    return {**counts, "next_due": next_due}


def _period_filter_form(request):
    return PeriodFilterForm(request.GET)


def _apply_form_period(assignments, period_form, as_of):
    if period_form.is_valid():
        filters = period_form.cleaned_data
        filtered, bounds = apply_period_filter(
            assignments,
            period=filters["period"],
            date_from=filters["date_from"],
            date_to=filters["date_to"],
            date_basis=filters["date_basis"],
            as_of=as_of,
        )
        return filtered, bounds, True
    return assignments.none(), {"date_basis": "assigned_at", "period": "", "date_from": None, "date_to": None}, False


def _filtered_assignment_report(request, *, for_export=False):
    if not can_view_detailed_assignment_reports(request.user):
        raise PermissionDenied
    if for_export and not can_export_assignment_reports(request.user):
        raise PermissionDenied

    role = "company" if can_view_operational_reports(request.user) else "manager"
    base_queryset = detailed_assignment_queryset_for_user(request.user)
    now = timezone.now()
    filter_form = AssignmentReportFilterForm(
        request.GET,
        assignment_queryset=base_queryset,
    )
    assignments = base_queryset
    valid = filter_form.is_valid()
    if valid:
        filters = filter_form.cleaned_data
        if filters["status"]:
            assignments = assignments.filter(status=filters["status"])
        if filters["department"]:
            assignments = assignments.filter(department_at_assignment=filters["department"])
        if filters["job_role"]:
            assignments = assignments.filter(job_role_at_assignment=filters["job_role"])
        if filters["training"]:
            assignments = assignments.filter(training_version__training=filters["training"])
        if filters["training_version"]:
            assignments = assignments.filter(training_version=filters["training_version"])
        if filters["overdue_only"]:
            assignments = overdue_assignments(assignments, now)
        assignments, _bounds = apply_period_filter(
            assignments,
            period=filters["period"],
            date_from=filters["date_from"],
            date_to=filters["date_to"],
            date_basis=filters["date_basis"],
            as_of=now,
        )
    else:
        assignments = assignments.none()

    assignments = _assignment_rows(assignments).annotate(
        is_overdue=Case(
            When(overdue_condition(now), then=Value(True)),
            default=Value(False),
            output_field=BooleanField(),
        ),
    ).order_by("-assigned_at", "pk")
    return role, filter_form, assignments, valid


def _assignment_report_context(request, role, filter_form, assignments):
    paginator = Paginator(assignments, ASSIGNMENT_REPORT_PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get("page"))
    page_query = _period_query_string(request)
    user = request.user
    return {
        "filter_form": filter_form,
        "assignments": page_obj.object_list,
        "page_obj": page_obj,
        "paginator": paginator,
        "page_query": page_query,
        "role": role,
        "can_export_report": can_export_assignment_reports(user),
        "can_view_assignments": can_assign_company_training(user) or can_assign_team_training(user),
        "can_view_departmental_summary": can_view_departmental_summary(user),
        "can_view_org_chart": can_view_organization_chart(user),
    }


def _bounded_assignment_export(assignments):
    # Fix the authorized selection before the response defers row iteration.
    assignment_ids = list(assignments.values_list("pk", flat=True)[
        :ASSIGNMENT_REPORT_EXPORT_MAX_ROWS + 1
    ])
    if len(assignment_ids) > ASSIGNMENT_REPORT_EXPORT_MAX_ROWS:
        return None
    return assignments.filter(pk__in=assignment_ids)


def _due_followups(user, now):
    from organization.competency_models import DevelopmentFollowUp
    from organization.competency_services import visible_followups

    return visible_followups(user).filter(
        status=DevelopmentFollowUp.Status.PENDING, scheduled_for__lte=timezone.localdate(now),
    ).order_by("scheduled_for", "pk")[:5]


def _render_md_dashboard(request):
    now = timezone.now()
    base_assignments = TrainingAssignment.objects.all()
    period_form = _period_filter_form(request)
    assignments, _bounds, valid = _apply_form_period(base_assignments, period_form, now)
    department_summaries = departmental_summary_rows(
        assignments,
        scoped_employees=Employee.objects.all(),
        include_all_departments=True,
        as_of=now,
    ) if valid else []
    return render(request, "reports/md_dashboard.html", {
        "role": "company",
        "dashboard_mode": "md",
        "period_form": period_form,
        "period_query": _period_query_string(request) if valid else "",
        "metrics": assignment_metrics(assignments, now),
        "active_employee_count": Employee.objects.filter(is_active=True).count(),
        "department_count": Department.objects.filter(is_active=True).count(),
        "published_training_count": published_training_count(),
        "certificates_issued": Certificate.objects.count(),
        "department_summaries": department_summaries,
        "due_development_followups": _due_followups(request.user, now),
        "personal_learning_summary": _personal_learning_summary(request.user),
        **_dashboard_action_flags(request.user),
    }, status=200 if valid else 400)


def _render_hr_dashboard(request):
    now = timezone.now()
    base_assignments = TrainingAssignment.objects.all()
    period_form = _period_filter_form(request)
    assignments, _bounds, valid = _apply_form_period(base_assignments, period_form, now)
    department_summaries = departmental_summary_rows(
        assignments,
        scoped_employees=Employee.objects.all(),
        include_all_departments=True,
        as_of=now,
    ) if valid else []
    return render(request, "reports/hr_dashboard.html", {
        "role": "company",
        "dashboard_mode": "hr",
        "period_form": period_form,
        "period_query": _period_query_string(request) if valid else "",
        "metrics": assignment_metrics(assignments, now),
        "active_employee_count": Employee.objects.filter(is_active=True).count(),
        "department_count": Department.objects.filter(is_active=True).count(),
        "published_training_count": published_training_count(),
        "certificates_issued": Certificate.objects.count(),
        "department_summaries": department_summaries,
        "incomplete_employees": incomplete_employee_rows(Employee.objects.all(), now),
        "recent_attempts": recent_attempts(assignments, failures_only=True),
        "due_development_followups": _due_followups(request.user, now),
        "personal_learning_summary": _personal_learning_summary(request.user),
        **_dashboard_action_flags(request.user),
    }, status=200 if valid else 400)


@login_required
def dashboard(request):
    role = dashboard_role(request.user)
    if role is None:
        return render(request, "reports/dashboard.html", {"role": "unavailable"})

    mode = dashboard_mode(request.user)
    if mode == "md":
        return _render_md_dashboard(request)
    if mode == "hr":
        return _render_hr_dashboard(request)

    now = timezone.now()
    base_assignments = assignment_queryset_for_user(request.user)
    period_form = (
        _period_filter_form(request)
        if role in ("company", "manager")
        else PeriodFilterForm()
    )
    valid = True
    assignments = base_assignments
    if role in ("company", "manager") and request.GET:
        assignments, _bounds, valid = _apply_form_period(base_assignments, period_form, now)

    context = {
        "role": role,
        "dashboard_mode": mode,
        "period_form": period_form,
        "period_query": _period_query_string(request) if valid else "",
        "metrics": assignment_metrics(assignments, now),
        "due_development_followups": _due_followups(request.user, now),
        **_dashboard_action_flags(request.user),
    }
    if role in ("company", "manager"):
        context["personal_learning_summary"] = _personal_learning_summary(request.user)

    if role == "company":
        context.update({
            "active_employee_count": Employee.objects.filter(is_active=True).count(),
            "department_count": Department.objects.count(),
            "published_training_count": published_training_count(),
            "certificates_issued": Certificate.objects.count(),
            "recent_attempts": recent_attempts(assignments, failures_only=True),
            "department_summaries": departmental_summary_rows(
                assignments,
                scoped_employees=Employee.objects.all(),
                include_all_departments=True,
                as_of=now,
            ) if valid else [],
        })
    elif role == "manager":
        employees = report_employee_scope(request.user)
        context.update({
            "employees_in_scope": employees.filter(is_active=True).count(),
            "incomplete_employees": incomplete_employee_rows(employees, now),
            "certificates_issued": Certificate.objects.filter(assignment__in=assignments).count(),
            "recent_attempts": recent_attempts(assignments, failures_only=True),
            "department_summaries": departmental_summary_rows(
                assignments,
                scoped_employees=employees,
                include_all_departments=False,
                as_of=now,
            ) if valid else [],
        })
    else:
        context.update({
            "assigned_training": _assignment_rows(
                assignments.filter(status=TrainingAssignment.Status.ASSIGNED).order_by("due_at", "pk")[:10], now,
            ),
            "in_progress_training": _assignment_rows(
                assignments.filter(status=TrainingAssignment.Status.IN_PROGRESS).order_by("due_at", "pk")[:10], now,
            ),
            "completed_training": _assignment_rows(
                assignments.filter(status=TrainingAssignment.Status.COMPLETED).order_by("-completed_at", "-pk")[:10],
            ),
            "overdue_assignments": _assignment_rows(
                overdue_assignments(assignments, now).order_by("due_at", "pk")[:10],
            ),
            "certificates": Certificate.objects.filter(assignment__in=assignments)
                .select_related("training_version").order_by("-issued_at", "-pk")[:10],
            "recent_attempts": recent_attempts(assignments),
        })

    return render(request, "reports/dashboard.html", context, status=200 if valid else 400)


@login_required
def md_dashboard(request):
    if not can_view_md_dashboard(request.user):
        raise PermissionDenied
    return _render_md_dashboard(request)


@login_required
def hr_dashboard(request):
    if not can_view_hr_dashboard(request.user):
        raise PermissionDenied
    return _render_hr_dashboard(request)


@login_required
def department_summary(request):
    if not can_view_departmental_summary(request.user):
        raise PermissionDenied
    now = timezone.now()
    is_company = can_view_company_aggregate_reports(request.user)
    base_assignments = assignment_queryset_for_user(request.user)
    scoped_employees = report_employee_scope(request.user)
    period_form = _period_filter_form(request)
    assignments, _bounds, valid = _apply_form_period(base_assignments, period_form, now)
    rows = departmental_summary_rows(
        assignments,
        scoped_employees=scoped_employees,
        include_all_departments=is_company,
        as_of=now,
    ) if valid else []
    return render(request, "reports/department_summary.html", {
        "role": "company" if is_company else "manager",
        "is_aggregate_only": not can_view_detailed_assignment_reports(request.user),
        "period_form": period_form,
        "page_query": _period_query_string(request) if valid else "",
        "department_summaries": rows,
        "metrics": assignment_metrics(assignments, now),
        "can_export_summary": can_export_departmental_summary(request.user),
        "can_view_org_chart": can_view_organization_chart(request.user),
        "can_view_report": can_view_detailed_assignment_reports(request.user),
    }, status=200 if valid else 400)


@login_required
@require_GET
def department_summary_export(request):
    if not can_export_departmental_summary(request.user):
        raise PermissionDenied
    now = timezone.now()
    is_company = can_view_company_aggregate_reports(request.user)
    base_assignments = assignment_queryset_for_user(request.user)
    scoped_employees = report_employee_scope(request.user)
    period_form = _period_filter_form(request)
    assignments, bounds, valid = _apply_form_period(base_assignments, period_form, now)
    if not valid:
        return render(request, "reports/department_summary.html", {
            "role": "company" if is_company else "manager",
            "is_aggregate_only": not can_view_detailed_assignment_reports(request.user),
            "period_form": period_form,
            "page_query": "",
            "department_summaries": [],
            "metrics": assignment_metrics(base_assignments.none(), now),
            "can_export_summary": True,
            "can_view_org_chart": can_view_organization_chart(request.user),
            "can_view_report": can_view_detailed_assignment_reports(request.user),
        }, status=400)

    rows = departmental_summary_rows(
        assignments,
        scoped_employees=scoped_employees,
        include_all_departments=is_company,
        as_of=now,
    )
    record_report_export(
        request.user,
        action="reports.department_summary.exported",
        scope="company" if is_company else "team",
        row_count=len(rows),
        period=bounds.get("period", ""),
        date_basis=bounds.get("date_basis", ""),
        date_from=bounds.get("date_from"),
        date_to=bounds.get("date_to"),
    )
    response = StreamingHttpResponse(
        _department_summary_csv_stream(rows),
        content_type="text/csv; charset=utf-8",
    )
    response["Content-Disposition"] = (
        f'attachment; filename="department-summary-{timezone.localdate().isoformat()}.csv"'
    )
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
def assignment_report(request):
    role, filter_form, assignments, valid = _filtered_assignment_report(request)
    return render(request, "reports/assignment_report.html", {
        **_assignment_report_context(request, role, filter_form, assignments),
    }, status=200 if valid else 400)


@login_required
@require_GET
def assignment_report_export(request):
    role, filter_form, assignments, valid = _filtered_assignment_report(request, for_export=True)
    if not valid:
        return render(
            request,
            "reports/assignment_report.html",
            _assignment_report_context(request, role, filter_form, assignments),
            status=400,
        )

    export_assignments = _bounded_assignment_export(assignments)
    if export_assignments is None:
        context = _assignment_report_context(request, role, filter_form, assignments)
        context["export_limit_exceeded"] = True
        context["export_max_rows"] = ASSIGNMENT_REPORT_EXPORT_MAX_ROWS
        return render(
            request,
            "reports/assignment_report.html",
            context,
            status=413,
        )

    if isinstance(getattr(request.user, "pk", None), int) and hasattr(request.user, "_meta"):
        filters = getattr(filter_form, "cleaned_data", {})
        record_report_export(
            request.user,
            action="reports.assignment_report.exported",
            scope=role,
            row_count=export_assignments.count(),
            department_id=filters["department"].pk if filters.get("department") else None,
            job_role_id=filters["job_role"].pk if filters.get("job_role") else None,
            training_id=filters["training"].pk if filters.get("training") else None,
            training_version_id=filters["training_version"].pk if filters.get("training_version") else None,
            status_filter=filters.get("status", ""),
            overdue_only=bool(filters.get("overdue_only")),
            period=filters.get("period", ""),
            date_basis=filters.get("date_basis", ""),
            date_from=filters.get("date_from"),
            date_to=filters.get("date_to"),
        )

    response = StreamingHttpResponse(
        _assignment_report_csv_stream(export_assignments),
        content_type="text/csv; charset=utf-8",
    )
    response["Content-Disposition"] = (
        f'attachment; filename="assignment-report-{timezone.localdate().isoformat()}.csv"'
    )
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response
