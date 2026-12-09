"""Opt-in authorization for sensitive employee profile data."""

from accounts.lifecycle_authorization import require_lifecycle_permission


VIEW_PRIVATE_PROFILE = "organization.view_employee_private_profile"
CHANGE_PRIVATE_PROFILE = "organization.change_employee_private_profile"


def can_view_private_profile(user):
    return bool(user and user.is_authenticated and user.is_active and user.has_perm(VIEW_PRIVATE_PROFILE))


def can_edit_private_profile(user):
    return can_view_private_profile(user) and user.has_perm(CHANGE_PRIVATE_PROFILE)


def require_private_profile_write(user, *, using):
    """Keep both private-profile grants stable through the caller's write."""
    require_lifecycle_permission(user, VIEW_PRIVATE_PROFILE, using=using)
    return require_lifecycle_permission(user, CHANGE_PRIVATE_PROFILE, using=using)
