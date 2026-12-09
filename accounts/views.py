from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.views import LoginView, LogoutView
from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import TemplateView

from organization.models import Employee

from .website_access import website_account_is_eligible


class WebsiteAuthenticationForm(AuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not website_account_is_eligible(user):
            raise self.get_invalid_login_error()


class SignInView(LoginView):
	template_name = "registration/login.html"
	redirect_authenticated_user = True
	authentication_form = WebsiteAuthenticationForm


class SignOutView(LogoutView):
	next_page = "/accounts/login/"


class ProfileView(LoginRequiredMixin, TemplateView):
    template_name = "accounts/profile.html"
    http_method_names = ["get", "head", "options"]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["profile_employee"] = (
            Employee.objects.filter(user=self.request.user)
            .select_related("department", "job_role")
            .first()
        )
        return context
