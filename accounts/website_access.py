"""Keep portal authentication separate from technical account recovery."""

from django.core.exceptions import PermissionDenied
from django.http import Http404

from organization.models import Employee


def website_account_is_eligible(user):
    if user is None or not user.is_authenticated or not user.is_active:
        return False
    return not Employee.objects.filter(user_id=user.pk, is_active=False).exists()


class WebsiteEligibilityMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        route = request.resolver_match
        # API authentication and technical admin recovery retain their own
        # permission checks. Preserve the portal's CSRF-protected logout too.
        if (
            (route.app_names and route.app_names[0] in {"api", "admin"})
            or route.view_name in {"accounts:logout", "health-live", "health-ready"}
        ):
            return None
        if request.user.is_authenticated and not website_account_is_eligible(request.user):
            # Assignment detail also serves lesson pages. Keep both hidden
            # for an ineligible account without looking up the assignment.
            if route.view_name == "training:assignment-detail":
                raise Http404
            raise PermissionDenied
        return None
