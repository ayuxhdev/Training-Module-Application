"""Scope and commit-time authorization for employee development workflows."""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import connections

from accounts.lifecycle_authorization import require_lifecycle_permission, share_locked_first
from accounts.website_access import website_account_is_eligible

from .models import Employee
from .scopes import employee_scope


def scoped_employees(actor, company_permission, *, own=True):
    active = Employee.objects.filter(is_active=True)
    if not website_account_is_eligible(actor):
        return active.none()
    if company_permission and actor.has_perm(company_permission):
        result = active
    else:
        result = active.filter(pk__in=employee_scope(actor).values("pk"))
    return result if own else result.exclude(user_id=actor.pk)


def lock_reporting_hierarchy(*, using):
    if not connections[using].in_atomic_block or connections[using].vendor != "mysql":
        raise PermissionDenied
    list(Employee.objects.using(using).order_by("pk").select_for_update().values_list("pk", flat=True))


def lock_employee_scope(actor, employee_id, permission, company_permission, *, own=False):
    """Hold the employee hierarchy and effective authorization until commit."""
    using = Employee.objects.db
    lock_reporting_hierarchy(using=using)
    employee = Employee.objects.using(using).filter(pk=employee_id, is_active=True).first()
    if employee is None or not actor.is_authenticated:
        raise PermissionDenied
    if permission:
        current = require_lifecycle_permission(actor, permission, using=using)
    else:
        current = share_locked_first(get_user_model().objects.using(using).filter(pk=actor.pk, is_active=True))
    if not website_account_is_eligible(current):
        raise PermissionDenied

    if employee.user_id == current.pk:
        if own:
            return current, employee
        raise PermissionDenied
    if not permission:
        raise PermissionDenied
    if company_permission and current.has_perm(company_permission):
        require_lifecycle_permission(current, company_permission, using=using)
        return current, employee
    group = share_locked_first(current.groups.using(using).filter(name="Manager"))
    membership = get_user_model().groups.through.objects.using(using)
    if (
        group is None
        or share_locked_first(membership.filter(user_id=current.pk, group_id=group.pk)) is None
        or not employee_scope(current).filter(pk=employee.pk).exists()
    ):
        raise PermissionDenied
    return current, employee
