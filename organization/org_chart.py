"""Visual organization chart built exclusively from Employee.reporting_manager."""

from django.core.exceptions import PermissionDenied
from django.utils.translation import gettext_lazy as _

from config.model_utils import is_unsaved_model

from .models import Department, Employee
from .scopes import employee_scope


VIEW_ORG_CHART_PERMISSION = "organization.view_organization_chart"
VIEW_COMPANY_DIRECTORY_PERMISSION = "organization.view_company_employee_directory"


def _active_actor(user):
    if not user or not user.is_authenticated or not user.is_active or is_unsaved_model(user):
        return False
    emp = getattr(user, "employee", None)
    if emp is not None:
        return bool(emp.is_active)
    pk = getattr(user, "pk", None)
    if isinstance(pk, int) and hasattr(user, "_meta"):
        return not Employee.objects.filter(user_id=pk, is_active=False).exists()
    return True


def _has_company_chart_scope(user):
    return bool(
        user.has_perm(VIEW_COMPANY_DIRECTORY_PERMISSION)
        or user.has_perm("organization.change_employee")
        or user.has_perm("training.view_operational_reports")
    )


def _is_active_manager(user):
    if is_unsaved_model(user):
        return False
    return bool(
        user.groups.filter(name="Manager").exists()
        and Employee.objects.filter(user_id=getattr(user, "pk", None), is_active=True).exists()
    )


def can_view_organization_chart(user):
    if not _active_actor(user):
        return False
    if not user.has_perm(VIEW_ORG_CHART_PERMISSION):
        return False
    return _has_company_chart_scope(user) or _is_active_manager(user)


def can_view_inactive_chart_nodes(user):
    return bool(
        _active_actor(user)
        and (
            user.has_perm(VIEW_COMPANY_DIRECTORY_PERMISSION)
            or user.has_perm("organization.change_employee")
        )
    )


def org_chart_scope_kind(user):
    if not can_view_organization_chart(user):
        raise PermissionDenied
    if _has_company_chart_scope(user):
        return "company"
    return "team"


def org_chart_base_queryset(user):
    scope_kind = org_chart_scope_kind(user)
    qs = Employee.objects.select_related("department", "job_role").only(
        "id",
        "employee_code",
        "display_name",
        "designation",
        "is_active",
        "reporting_manager_id",
        "department_id",
        "department__code",
        "department__name",
        "job_role_id",
        "job_role__code",
        "job_role__name",
    )
    if scope_kind == "team":
        qs = qs.filter(pk__in=employee_scope(user).values("pk"))
    return qs


def org_chart_department_options(user):
    qs = org_chart_base_queryset(user)
    return Department.objects.filter(pk__in=qs.values("department_id")).order_by("name", "pk")


def _can_link_employee_profile(user):
    if not _active_actor(user):
        return False
    if not user.has_perm("organization.view_employee"):
        return False
    return (
        user.has_perm(VIEW_COMPANY_DIRECTORY_PERMISSION)
        or user.has_perm("organization.change_employee")
        or _is_active_manager(user)
    )


def build_organization_chart(user, *, department_id=None, include_inactive=False):
    scope_kind = org_chart_scope_kind(user)
    allow_inactive = bool(include_inactive and can_view_inactive_chart_nodes(user))
    qs = org_chart_base_queryset(user)
    if not allow_inactive:
        qs = qs.filter(is_active=True)
    if department_id is not None:
        qs = qs.filter(department_id=department_id)

    employees = list(qs.order_by("display_name", "employee_code", "pk"))
    by_id = {emp.pk: emp for emp in employees}
    children_map = {emp.pk: [] for emp in employees}
    roots = []

    for emp in employees:
        parent_id = emp.reporting_manager_id
        if parent_id in by_id and parent_id != emp.pk:
            children_map[parent_id].append(emp)
        else:
            roots.append(emp)

    sort_key = lambda item: (item.display_name.casefold(), item.employee_code, item.pk)
    roots.sort(key=sort_key)
    for children in children_map.values():
        children.sort(key=sort_key)

    can_link_profile = _can_link_employee_profile(user)
    visited = set()

    def build_node(emp, ancestry):
        if emp.pk in visited or emp.pk in ancestry:
            return None
        visited.add(emp.pk)
        next_ancestry = ancestry | {emp.pk}
        child_nodes = []
        descendant_total = 0
        for child in children_map.get(emp.pk, ()):
            child_node = build_node(child, next_ancestry)
            if child_node is not None:
                child_nodes.append(child_node)
                descendant_total += 1 + child_node["descendant_count"]
        return {
            "id": emp.pk,
            "employee_code": emp.employee_code,
            "display_name": emp.display_name,
            "designation": emp.designation or "",
            "department": {
                "id": emp.department_id,
                "code": emp.department.code,
                "name": emp.department.name,
            },
            "job_role": {
                "id": emp.job_role_id,
                "code": emp.job_role.code,
                "name": emp.job_role.name,
            },
            "is_active": emp.is_active,
            "direct_report_count": len(child_nodes),
            "descendant_count": descendant_total,
            "can_view_profile": can_link_profile,
            "children": child_nodes,
        }

    tree_roots = []
    for root in roots:
        node = build_node(root, set())
        if node is not None:
            tree_roots.append(node)

    # Break any isolated cycle among remaining unvisited nodes deterministically.
    for emp in employees:
        if emp.pk not in visited:
            node = build_node(emp, set())
            if node is not None:
                tree_roots.append(node)

    return {
        "scope": scope_kind,
        "include_inactive": allow_inactive,
        "can_include_inactive": can_view_inactive_chart_nodes(user),
        "total_nodes": len(visited),
        "roots": tree_roots,
        "scope_label": _("Company-wide organization hierarchy")
        if scope_kind == "company"
        else _("Your reporting hierarchy"),
    }
