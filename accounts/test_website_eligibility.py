from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.conf import settings
from django.contrib.auth import SESSION_KEY, get_user_model
from django.contrib.auth.models import AnonymousUser, Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.test import Client, RequestFactory, SimpleTestCase, TestCase
from django.urls import resolve, reverse

from organization.models import Department, Employee, JobRole

from .views import WebsiteAuthenticationForm
from .website_access import WebsiteEligibilityMiddleware, website_account_is_eligible


class WebsiteEligibilityContractTests(SimpleTestCase):
    def test_anonymous_and_inactive_users_are_ineligible_without_a_profile_query(self):
        inactive = SimpleNamespace(is_authenticated=True, is_active=False)
        with patch("accounts.website_access.Employee.objects.filter") as employee_filter:
            self.assertFalse(website_account_is_eligible(None))
            self.assertFalse(website_account_is_eligible(AnonymousUser()))
            self.assertFalse(website_account_is_eligible(inactive))
        employee_filter.assert_not_called()

    def test_query_blocks_only_an_inactive_linked_employee(self):
        user = SimpleNamespace(pk=42, is_active=True, is_authenticated=True)
        with patch("accounts.website_access.Employee.objects.filter") as employee_filter:
            employee_filter.return_value.exists.side_effect = [False, True]
            self.assertTrue(website_account_is_eligible(user))
            self.assertFalse(website_account_is_eligible(user))
        employee_filter.assert_called_with(user_id=user.pk, is_active=False)

    def test_website_login_uses_the_normal_credentials_error_for_ineligible_profiles(self):
        user = SimpleNamespace(is_active=True)
        form = WebsiteAuthenticationForm()
        with patch("accounts.views.website_account_is_eligible", return_value=False):
            with self.assertRaises(ValidationError) as raised:
                form.confirm_login_allowed(user)
        self.assertEqual(raised.exception.code, "invalid_login")

    def middleware_result(self, route, *args):
        path = reverse(route, args=args)
        request = RequestFactory().get(path)
        request.resolver_match = resolve(path)
        request.user = SimpleNamespace(is_authenticated=True)
        return WebsiteEligibilityMiddleware(Mock()).process_view(request, Mock(), (), {})

    def test_ineligible_session_is_denied_even_at_the_portal_sign_in_route(self):
        with patch("accounts.website_access.website_account_is_eligible", return_value=False):
            for route in ("accounts:login", "accounts:profile", "organization:employee-list"):
                with self.subTest(route=route), self.assertRaises(PermissionDenied):
                    self.middleware_result(route)

    def test_ineligible_session_cannot_resolve_an_assignment_detail(self):
        with (
            patch("accounts.website_access.website_account_is_eligible", return_value=False),
            self.assertRaises(Http404),
        ):
            self.middleware_result("training:assignment-detail", 1)

    def test_recovery_logout_health_and_api_keep_their_own_authorization(self):
        with patch("accounts.website_access.website_account_is_eligible") as portal_check:
            for route in ("accounts:logout", "admin:login", "admin:password_change",
                          "health-live", "health-ready", "api:v1:dashboard"):
                with self.subTest(route=route):
                    self.assertIsNone(self.middleware_result(route))
        portal_check.assert_not_called()


class WebsiteEligibilityTests(TestCase):
    password = "website-eligibility-password"

    @classmethod
    def setUpTestData(cls):
        cls.department = Department.objects.create(code="WEB-ELIG", name="Website eligibility")
        cls.role = JobRole.objects.create(code="WEB-ELIG", name="Website eligibility role")
        cls.user = get_user_model().objects.create_user(username="linked-web-user", password=cls.password)
        cls.coordinator_group = Group.objects.get(name="Training Coordinator")
        cls.user.groups.add(cls.coordinator_group)
        cls.employee = cls.link_employee(cls.user, "WEB-ELIG-01")

    @classmethod
    def link_employee(cls, user, code):
        return Employee.objects.create(
            employee_code=code, display_name="Private profile display name", user=user,
            department=cls.department, job_role=cls.role, date_joined=date(2026, 1, 1),
        )

    def setUp(self):
        admission = patch("accounts.login_rate_limit.reserve_login", return_value=0)
        admission.start()
        self.addCleanup(admission.stop)

    def make_split_state(self, employee):
        employee.is_active = False
        employee.deactivation_reason = "Website eligibility regression"
        employee.save()
        # Simulate a separate technical account activation after deactivation.
        get_user_model().objects.filter(pk=employee.user_id).update(is_active=True)

    def test_valid_credentials_do_not_create_a_portal_session_for_an_inactive_employee(self):
        self.make_split_state(self.employee)
        response = self.client.post(reverse("accounts:login"), {
            "username": self.user.username, "password": self.password,
        })
        self.assertContains(response, "correct username and password")
        self.assertNotIn(SESSION_KEY, response.wsgi_request.session)

    def test_existing_session_cannot_render_protected_portal_pages_or_loop_through_login(self):
        self.client.force_login(self.user)
        profile_url = reverse("accounts:profile")
        self.assertContains(self.client.get(profile_url), "Private profile display name")
        self.make_split_state(self.employee)

        for url in (profile_url, reverse("organization:employee-list"), reverse("accounts:login")):
            with self.subTest(url=url):
                self.assertNotContains(self.client.get(url), "Private profile display name", status_code=403)
        self.assertEqual(self.client.post(reverse("organization:employee-create")).status_code, 403)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)

    def test_existing_session_can_post_logout_with_csrf_after_eligibility_is_lost(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        self.assertEqual(client.get(reverse("accounts:profile")).status_code, 200)
        self.make_split_state(self.employee)
        logout_url = reverse("accounts:logout")

        self.assertEqual(client.get(logout_url).status_code, 405)
        self.assertEqual(client.post(logout_url).status_code, 403)
        response = client.post(logout_url, HTTP_X_CSRFTOKEN=client.cookies[settings.CSRF_COOKIE_NAME].value)
        self.assertRedirects(response, reverse("accounts:login"))
        self.assertNotIn(SESSION_KEY, client.session)

    def test_unlinked_management_account_can_sign_in_and_use_existing_permissions(self):
        user = get_user_model().objects.create_user(username="unlinked-manager", password=self.password)
        user.groups.add(self.coordinator_group)
        destination = reverse("organization:employee-list")
        response = self.client.post(reverse("accounts:login"), {
            "username": user.username, "password": self.password, "next": destination,
        })
        self.assertRedirects(response, destination)
        self.assertEqual(self.client.get(reverse("accounts:password-change")).status_code, 200)

    def test_authorized_technical_admin_can_use_recovery_without_gaining_portal_access(self):
        administrator = get_user_model().objects.create_superuser(
            username="technical-recovery", password=self.password,
        )
        self.make_split_state(self.link_employee(administrator, "WEB-ELIG-02"))
        destination = reverse("admin:auth_user_change", args=[administrator.pk])
        response = self.client.post(reverse("admin:login"), {
            "username": administrator.username, "password": self.password, "next": destination,
        })
        self.assertRedirects(response, destination)
        self.assertEqual(self.client.get(reverse("accounts:profile")).status_code, 403)
        self.assertEqual(self.client.get(destination).status_code, 200)

    def test_existing_session_still_receives_the_api_eligibility_response(self):
        self.client.force_login(self.user)
        self.make_split_state(self.employee)
        response = self.client.get(reverse("api:v1:dashboard"), HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.headers["Content-Type"], "application/json")
