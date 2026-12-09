from datetime import datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from assessments.models import AssessmentAttempt
from audit.services import record_event
from config.model_utils import is_unsaved_model
from organization.models import Department, Employee
from organization.scopes import employee_scope
from training.models import TrainingAssignment, TrainingVersion
from training.views import has_active_learner_identity


OPEN_STATUSES = (TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS)
ELIGIBLE_STATUSES = (*OPEN_STATUSES, TrainingAssignment.Status.COMPLETED)

VIEW_COMPANY_AGGREGATE_PERMISSION = "training.view_company_aggregate_reports"
EXPORT_COMPANY_AGGREGATE_PERMISSION = "training.export_company_aggregate_reports"
VIEW_OPERATIONAL_REPORTS_PERMISSION = "training.view_operational_reports"
EXPORT_ASSIGNMENT_REPORTS_PERMISSION = "training.export_assignment_reports"

PERIOD_CHOICES = (
    ("", _("All dates")),
    ("7d", _("Last 7 days")),
    ("30d", _("Last 30 days")),
    ("90d", _("Last 90 days")),
    ("ytd", _("Year to date")),
    ("custom", _("Custom range")),
)
VALID_PERIODS = {choice for choice, _label in PERIOD_CHOICES}

DATE_BASIS_CHOICES = (
    ("assigned_at", _("Assigned date")),
    ("due_at", _("Deadline")),
    ("completed_at", _("Completed date")),
)
VALID_DATE_BASES = {choice for choice, _label in DATE_BASIS_CHOICES}


def _active_authenticated_user(user):
    return bool(user and user.is_authenticated and user.is_active)


def _has_inactive_employee(user):
    emp = getattr(user, "employee", None)
    if emp is not None:
        return not bool(emp.is_active)
    pk = getattr(user, "pk", None)
    if isinstance(pk, int) and hasattr(user, "_meta"):
        return Employee.objects.filter(user_id=pk, is_active=False).exists()
    return False


def _eligible_actor(user):
    if is_unsaved_model(user):
        return False
    return _active_authenticated_user(user) and not _has_inactive_employee(user)


is_eligible_actor = _eligible_actor


def can_view_company_aggregate_reports(user):
    return bool(
        _eligible_actor(user)
        and (
            user.has_perm(VIEW_COMPANY_AGGREGATE_PERMISSION)
            or user.has_perm(VIEW_OPERATIONAL_REPORTS_PERMISSION)
        )
    )


def can_view_operational_reports(user):
    return bool(
        _eligible_actor(user)
        and user.has_perm(VIEW_OPERATIONAL_REPORTS_PERMISSION)
    )


def can_view_md_dashboard(user):
    if not can_view_company_aggregate_reports(user):
        return False
    return bool(
        not can_view_operational_reports(user)
        or (
            user.groups.filter(name="MD").exists()
            and user.has_perm(VIEW_COMPANY_AGGREGATE_PERMISSION)
        )
    )


def can_view_hr_dashboard(user):
    return can_view_operational_reports(user)


def can_export_company_aggregate_reports(user):
    return bool(
        _eligible_actor(user)
        and user.has_perm(EXPORT_COMPANY_AGGREGATE_PERMISSION)
        and can_view_company_aggregate_reports(user)
    )


def is_manager_reporter(user):
    if not _eligible_actor(user):
        return False
    if not user.groups.filter(name="Manager").exists():
        return False
    return Employee.objects.filter(user=user, is_active=True).exists()


def can_view_detailed_assignment_reports(user):
    return can_view_operational_reports(user) or is_manager_reporter(user)


def can_export_assignment_reports(user):
    return bool(
        _eligible_actor(user)
        and user.has_perm(EXPORT_ASSIGNMENT_REPORTS_PERMISSION)
        and can_view_detailed_assignment_reports(user)
    )


def can_view_departmental_summary(user):
    return can_view_company_aggregate_reports(user) or is_manager_reporter(user)


def can_export_departmental_summary(user):
    if not _eligible_actor(user):
        return False
    if can_view_company_aggregate_reports(user):
        return user.has_perm(EXPORT_COMPANY_AGGREGATE_PERMISSION)
    if is_manager_reporter(user):
        return user.has_perm(EXPORT_ASSIGNMENT_REPORTS_PERMISSION)
    return False


def dashboard_role(user):
    if not _eligible_actor(user):
        return None
    if can_view_company_aggregate_reports(user):
        return "company"
    if user.groups.filter(name="Manager").exists():
        return "manager" if Employee.objects.filter(user=user, is_active=True).exists() else None
    if user.groups.filter(name__in=["Employee", "Trainer", "Supervisor"]).exists():
        return "employee" if has_active_learner_identity(user) else None
    return None


def dashboard_mode(user):
    role = dashboard_role(user)
    if role != "company":
        return role
    if not can_view_operational_reports(user):
        return "md"
    if (
        user.groups.filter(name="HR").exists()
        and not getattr(user, "is_superuser", False)
        and not user.has_perm("training.add_trainingassignment")
    ):
        return "hr"
    return "company"


def report_employee_scope(user):
    if can_view_company_aggregate_reports(user):
        return Employee.objects.all()
    if is_manager_reporter(user):
        return employee_scope(user)
    if _eligible_actor(user):
        return Employee.objects.filter(user=user)
    return Employee.objects.none()


def assignment_queryset_for_user(user):
    if not _eligible_actor(user):
        return TrainingAssignment.objects.none()
    if can_view_company_aggregate_reports(user):
        return TrainingAssignment.objects.all()
    return TrainingAssignment.objects.filter(employee__in=report_employee_scope(user))


def detailed_assignment_queryset_for_user(user):
    """Restrict employee-level assignment lists to operational or manager scopes."""
    if not _eligible_actor(user):
        return TrainingAssignment.objects.none()
    if can_view_operational_reports(user):
        return TrainingAssignment.objects.all()
    if is_manager_reporter(user):
        return TrainingAssignment.objects.filter(employee__in=employee_scope(user))
    return TrainingAssignment.objects.none()


def resolve_period_bounds(*, period="", date_from=None, date_to=None, date_basis="assigned_at", as_of=None):
    basis = date_basis or "assigned_at"
    if basis not in VALID_DATE_BASES:
        raise ValidationError({"date_basis": _("Select a valid date basis.")})
    period_key = period or ""
    if period_key not in VALID_PERIODS:
        raise ValidationError({"period": _("Select a valid reporting period.")})

    now = as_of or timezone.now()
    tz = timezone.get_current_timezone()
    local_today = timezone.localdate(now)

    if period_key in {"7d", "30d", "90d"}:
        days = int(period_key[:-1])
        resolved_from = local_today - timedelta(days=days - 1)
        resolved_to = local_today
    elif period_key == "ytd":
        resolved_from = local_today.replace(month=1, day=1)
        resolved_to = local_today
    else:
        resolved_from = date_from
        resolved_to = date_to
        if resolved_from is not None and resolved_to is not None and resolved_from > resolved_to:
            raise ValidationError({"date_to": _("End date cannot precede start date.")})

    start_dt = (
        timezone.make_aware(datetime.combine(resolved_from, time.min), tz)
        if resolved_from is not None
        else None
    )
    end_exclusive_dt = (
        timezone.make_aware(datetime.combine(resolved_to + timedelta(days=1), time.min), tz)
        if resolved_to is not None
        else None
    )
    return {
        "date_basis": basis,
        "period": period_key,
        "date_from": resolved_from,
        "date_to": resolved_to,
        "start_dt": start_dt,
        "end_exclusive_dt": end_exclusive_dt,
    }


def apply_period_filter(queryset, *, period="", date_from=None, date_to=None, date_basis="assigned_at", as_of=None):
    bounds = resolve_period_bounds(
        period=period, date_from=date_from, date_to=date_to, date_basis=date_basis, as_of=as_of,
    )
    start_dt = bounds["start_dt"]
    end_exclusive_dt = bounds["end_exclusive_dt"]
    basis = bounds["date_basis"]
    if start_dt is None and end_exclusive_dt is None:
        return queryset, bounds
    # Null deadlines/completions cannot belong to an explicit date range.
    if basis in {"due_at", "completed_at"}:
        queryset = queryset.filter(**{f"{basis}__isnull": False})
    if start_dt is not None:
        queryset = queryset.filter(**{f"{basis}__gte": start_dt})
    if end_exclusive_dt is not None:
        queryset = queryset.filter(**{f"{basis}__lt": end_exclusive_dt})
    return queryset, bounds


def overdue_condition(as_of=None, prefix=""):
    return Q(**{
        f"{prefix}status__in": OPEN_STATUSES,
        f"{prefix}due_at__lt": as_of or timezone.now(),
    })


def overdue_assignments(queryset, as_of=None):
    return queryset.filter(overdue_condition(as_of))


def assignment_metrics(queryset, as_of=None):
    metrics = queryset.aggregate(
        total=Count("pk"),
        assigned=Count("pk", filter=Q(status=TrainingAssignment.Status.ASSIGNED)),
        in_progress=Count("pk", filter=Q(status=TrainingAssignment.Status.IN_PROGRESS)),
        completed=Count("pk", filter=Q(status=TrainingAssignment.Status.COMPLETED)),
        cancelled=Count("pk", filter=Q(status=TrainingAssignment.Status.CANCELLED)),
        overdue=Count("pk", filter=overdue_condition(as_of)),
        eligible=Count("pk", filter=Q(status__in=ELIGIBLE_STATUSES)),
    )
    metrics["completion_percent"] = round(
        metrics["completed"] * 100 / metrics["eligible"], 1
    ) if metrics["eligible"] else 0
    return metrics


def departmental_summary_rows(assignments, *, scoped_employees=None, include_all_departments=False, as_of=None):
    """Aggregate assignments by historical department snapshot and separate current active headcount."""
    now = as_of or timezone.now()
    assignment_stats = {
        row["department_at_assignment_id"]: row
        for row in assignments.order_by()
        .values("department_at_assignment_id")
        .annotate(
            total=Count("pk"),
            assigned=Count("pk", filter=Q(status=TrainingAssignment.Status.ASSIGNED)),
            in_progress=Count("pk", filter=Q(status=TrainingAssignment.Status.IN_PROGRESS)),
            completed=Count("pk", filter=Q(status=TrainingAssignment.Status.COMPLETED)),
            cancelled=Count("pk", filter=Q(status=TrainingAssignment.Status.CANCELLED)),
            overdue=Count("pk", filter=overdue_condition(now)),
            eligible=Count("pk", filter=Q(status__in=ELIGIBLE_STATUSES)),
        )
    }
    employee_qs = (
        scoped_employees
        if scoped_employees is not None
        else (Employee.objects.all() if include_all_departments else Employee.objects.none())
    )
    headcounts = {
        row["department_id"]: row["active_employee_count"]
        for row in employee_qs.filter(is_active=True)
        .order_by()
        .values("department_id")
        .annotate(active_employee_count=Count("pk"))
    }
    if include_all_departments:
        dept_qs = Department.objects.filter(
            Q(is_active=True) | Q(pk__in=assignment_stats.keys()) | Q(pk__in=headcounts.keys())
        )
    else:
        dept_qs = Department.objects.filter(
            Q(pk__in=assignment_stats.keys()) | Q(pk__in=headcounts.keys())
        )

    rows = []
    for dept in dept_qs.order_by("name", "pk"):
        stats = assignment_stats.get(dept.pk, {})
        total = stats.get("total", 0)
        assigned = stats.get("assigned", 0)
        in_progress = stats.get("in_progress", 0)
        completed = stats.get("completed", 0)
        cancelled = stats.get("cancelled", 0)
        overdue = stats.get("overdue", 0)
        eligible = stats.get("eligible", 0)
        completion_percent = round(completed * 100 / eligible, 1) if eligible else 0.0
        rows.append({
            "department_id": dept.pk,
            "department_code": dept.code,
            "department_name": dept.name,
            "is_active": dept.is_active,
            "active_employee_count": headcounts.get(dept.pk, 0),
            "total": total,
            "assigned": assigned,
            "in_progress": in_progress,
            "completed": completed,
            "cancelled": cancelled,
            "overdue": overdue,
            "eligible": eligible,
            "completion_percent": completion_percent,
        })
    return rows


def incomplete_employee_rows(employees, as_of=None):
    return Employee.objects.filter(pk__in=employees.values("pk"), is_active=True).annotate(
        incomplete_assignment_count=Count(
            "training_assignments", filter=Q(training_assignments__status__in=OPEN_STATUSES),
        ),
        overdue_assignment_count=Count(
            "training_assignments", filter=overdue_condition(as_of, "training_assignments__"),
        ),
    ).filter(incomplete_assignment_count__gt=0).order_by(
        "-overdue_assignment_count", "display_name", "pk",
    )[:25]


def published_training_count():
    return TrainingVersion.objects.filter(
        status=TrainingVersion.Status.PUBLISHED,
    ).values("training_id").distinct().count()


def recent_attempts(assignments, failures_only=False, limit=10, *, include_pending_review=False):
    statuses = (AssessmentAttempt.Status.SUBMITTED, AssessmentAttempt.Status.EXPIRED)
    if include_pending_review and not failures_only:
        statuses += (AssessmentAttempt.Status.PENDING_REVIEW,)
    attempts = AssessmentAttempt.objects.filter(
        assignment__in=assignments,
        status__in=statuses,
        submitted_at__isnull=False,
    )
    if failures_only:
        attempts = attempts.filter(passed=False)
    return attempts.select_related("assessment", "assignment__employee").order_by(
        "-submitted_at", "-pk",
    )[:limit]


def record_report_export(
    actor,
    *,
    action,
    scope,
    row_count,
    department_id=None,
    job_role_id=None,
    training_id=None,
    training_version_id=None,
    status_filter="",
    overdue_only=False,
    period="",
    date_basis="",
    date_from=None,
    date_to=None,
):
    if not (
        getattr(actor, "is_authenticated", False)
        and isinstance(getattr(actor, "pk", None), int)
        and hasattr(actor, "_meta")
        and getattr(actor, "_state", None) is not None
        and actor._state.db
    ):
        return
    metadata = {
        "scope": scope,
        "exported_count": int(row_count),
        "overdue_only": bool(overdue_only),
    }
    if department_id is not None:
        metadata["department_id"] = int(department_id)
    if job_role_id is not None:
        metadata["job_role_id"] = int(job_role_id)
    if training_id is not None:
        metadata["training_id"] = int(training_id)
    if training_version_id is not None:
        metadata["training_version_id"] = int(training_version_id)
    if status_filter:
        metadata["status"] = status_filter
    if period:
        metadata["period"] = period
    if date_basis:
        metadata["date_basis"] = date_basis
    if date_from is not None:
        metadata["date_from"] = date_from.isoformat()
    if date_to is not None:
        metadata["date_to"] = date_to.isoformat()
    with transaction.atomic(using=actor._state.db):
        locked_actor = get_user_model()._default_manager.using(actor._state.db).get(pk=actor.pk)
        record_event(locked_actor, action, locked_actor, after=metadata)
