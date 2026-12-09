from types import SimpleNamespace
from unittest.mock import patch

from django.template import Context
from django.template.loader import get_template
from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve, reverse
from django.utils.translation import override


class WorkspacePresentationTests(SimpleTestCase):
    def render_shell(self, *, signed_in=False, permissions=None, language="en"):
        route = "reports:dashboard" if signed_in else "accounts:login"
        request = RequestFactory().get(reverse(route))
        request.resolver_match = resolve(request.path)
        request.user = SimpleNamespace(
            is_authenticated=signed_in,
            is_active=signed_in,
            is_superuser=False,
            get_full_name=lambda: "Example Employee",
        )
        context = Context(
            {
                "request": request,
                "user": request.user,
                "perms": permissions or {},
                "csrf_token": "test-csrf-token",
            }
        )
        with override(language), patch(
            "notifications.templatetags.notification_tags.recipient_for_user", return_value=None
        ):
            return get_template("base.html").template.render(context)

    def test_guest_language_form_sets_document_language(self):
        html = self.render_shell(language="hi")

        self.assertIn('<html lang="hi">', html)
        self.assertIn(f'method="post" action="{reverse("accounts:language")}"', html)
        self.assertIn('id="public-language"', html)
        self.assertIn('name="csrfmiddlewaretoken" value="test-csrf-token"', html)
        self.assertNotIn('id="account-language"', html)

    def test_signed_in_language_form_and_restricted_navigation(self):
        html = self.render_shell(signed_in=True)

        self.assertIn('id="account-language"', html)
        self.assertNotIn('id="public-language"', html)
        self.assertNotIn(reverse("organization:performance-evaluations"), html)
        self.assertNotIn(reverse("certifications:certificate-signatories"), html)

    def test_relevant_permissions_select_navigation_destinations(self):
        for permission, destination in (
            ("view_performanceevaluation", "performance-evaluations"),
            ("configure_performance", "performance-configuration"),
        ):
            with self.subTest(permission=permission):
                html = self.render_shell(
                    signed_in=True,
                    permissions={
                        "organization": {permission: True},
                        "certifications": {"manage_certificate_signatories": True},
                    },
                )

                self.assertIn(f'href="{reverse(f"organization:{destination}")}"', html)
                self.assertIn(f'href="{reverse("certifications:certificate-signatories")}"', html)
