from importlib import import_module
import os
from pathlib import Path
import runpy
from unittest.mock import patch

from django.contrib import messages
from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.staticfiles import finders
from django.core.exceptions import ImproperlyConfigured
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.test import Client, RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from organization.models import Department, Employee, JobRole
from training.models import Training


class ProductionSettingsTests(SimpleTestCase):
	def load_settings(self, environment):
		with patch.dict(os.environ, environment, clear=True), patch("dotenv.load_dotenv"):
			return runpy.run_path(str(Path(__file__).resolve().parents[1] / "config" / "settings.py"))

	def test_debug_defaults_off_and_production_cookies_cannot_be_disabled(self):
		values = self.load_settings({
			"DJANGO_SECRET_KEY": "test-only-settings-key",
			"SESSION_COOKIE_SECURE": "false", "CSRF_COOKIE_SECURE": "false",
		})
		self.assertFalse(values["DEBUG"])
		self.assertTrue(values["SESSION_COOKIE_SECURE"])
		self.assertTrue(values["CSRF_COOKIE_SECURE"])
		self.assertEqual(values["ALLOWED_HOSTS"], [])

	def test_missing_production_secret_fails_closed(self):
		with self.assertRaises(ImproperlyConfigured):
			self.load_settings({})

	def test_explicit_development_and_https_settings(self):
		values = self.load_settings({"DEBUG": "true"})
		self.assertTrue(values["DEBUG"])
		self.assertTrue(values["SECRET_KEY"])
		self.assertFalse(values["SESSION_COOKIE_SECURE"])
		values = self.load_settings({
			"DJANGO_SECRET_KEY": "test-only-settings-key", "SECURE_SSL_REDIRECT": "true",
			"SECURE_HSTS_SECONDS": "3600", "SECURE_HSTS_INCLUDE_SUBDOMAINS": "true",
			"SECURE_HSTS_PRELOAD": "true", "ALLOWED_HOSTS": "training.example.test",
		})
		self.assertTrue(values["SECURE_SSL_REDIRECT"])
		self.assertEqual(values["SECURE_HSTS_SECONDS"], 3600)
		self.assertTrue(values["SECURE_HSTS_INCLUDE_SUBDOMAINS"])
		self.assertTrue(values["SECURE_HSTS_PRELOAD"])
		self.assertEqual(values["ALLOWED_HOSTS"], ["training.example.test"])


class AuthenticationWorkflowTests(TestCase):
	def setUp(self):
		# These workflow tests run inside Django's rollback transaction.
		# Real admission commits independently in the guarded MySQL tests.
		admission = patch("accounts.login_rate_limit.reserve_login", return_value=0)
		admission.start()
		self.addCleanup(admission.stop)

	def test_login_page_renders_the_accessible_branded_form(self):
		response = Client().get(reverse("accounts:login"))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, "Garden's Need Training Module")
		self.assertContains(response, 'id="login-title"')
		self.assertContains(response, 'for="id_username"')
		self.assertContains(response, 'name="username"')
		self.assertContains(response, 'name="password"')
		self.assertContains(response, 'name="csrfmiddlewaretoken"')
		self.assertContains(response, 'class="login-layout"')

	def test_invalid_credentials_render_the_server_side_error(self):
		response = Client().post(reverse("accounts:login"), {
			"username": "missing-login-user", "password": "incorrect",
		})

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'class="login-form-errors" role="alert"')
		self.assertContains(response, "correct username and password")
		self.assertContains(response, 'name="username" value="missing-login-user"')

	def test_field_validation_errors_are_rendered_with_accessible_alerts(self):
		response = Client().post(reverse("accounts:login"), {"username": "", "password": ""})

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'class="login-field-errors" role="alert"')
		self.assertContains(response, 'id="id_username"')
		self.assertContains(response, 'for="id_password"')

	def test_csrf_protection_remains_required_for_login(self):
		client = Client(enforce_csrf_checks=True)
		response = client.get(reverse("accounts:login"))

		self.assertContains(response, 'name="csrfmiddlewaretoken"')
		self.assertEqual(client.post(reverse("accounts:login"), {
			"username": "someone", "password": "incorrect",
		}).status_code, 403)

	def test_login_preserves_next_and_authenticated_user_redirects(self):
		get_user_model().objects.create_user(username="auth-next", password="test-password")
		client = Client()
		assignment_url = reverse("training:assignment-list")
		response = client.post(reverse("accounts:login"), {
			"username": "auth-next", "password": "test-password", "next": assignment_url,
		})

		self.assertRedirects(response, assignment_url, fetch_redirect_response=False)
		self.assertRedirects(client.get(reverse("accounts:login")), "/", fetch_redirect_response=False)

	def test_inactive_user_is_still_rejected_by_authentication(self):
		get_user_model().objects.create_user(
			username="inactive-login", password="test-password", is_active=False,
		)
		response = Client().post(reverse("accounts:login"), {
			"username": "inactive-login", "password": "test-password",
		})

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, "correct username and password")

	def test_login_and_post_only_logout(self):
		get_user_model().objects.create_user(username="auth-workflow", password="test-password")
		client = Client()
		self.assertEqual(client.post("/accounts/login/", {
			"username": "auth-workflow", "password": "test-password",
		}).status_code, 302)
		self.assertEqual(client.get("/accounts/logout/").status_code, 405)
		self.assertEqual(client.get("/").status_code, 200)
		self.assertEqual(client.post("/accounts/logout/").status_code, 302)
		self.assertEqual(client.get("/").status_code, 302)


class ApplicationShellTests(TestCase):
	@classmethod
	def setUpTestData(cls):
		cls.department = Department.objects.create(code="SHELL", name="Shell department")
		cls.job_role = JobRole.objects.create(code="SHELL", name="Shell role")

	@staticmethod
	def navigation(response):
		return response.content.decode().split('<nav class="primary-nav"', 1)[1].split("</nav>", 1)[0]

	def user_with_role(self, username, role, employee=False):
		user = get_user_model().objects.create_user(username=username)
		Group.objects.get(name=role).user_set.add(user)
		if employee:
			Employee.objects.create(
				employee_code=username.upper(), display_name=username,
				department=self.department, job_role=self.job_role,
				date_joined=timezone.localdate(), user=user,
			)
		return user

	def test_anonymous_login_uses_shell_without_private_navigation(self):
		response = Client().get(reverse("accounts:login"))
		self.assertEqual(response.status_code, 200)
		self.assertContains(response, f'href="{static("accounts/shell.css")}"')
		self.assertNotContains(response, 'aria-label="Primary navigation"')
		self.assertNotContains(response, 'action="/accounts/logout/"')
		self.assertIsNotNone(finders.find("accounts/shell.css"))

	def test_coordinator_navigation_links_to_existing_managed_sections(self):
		client = Client()
		client.force_login(self.user_with_role("shell-coordinator", "Training Coordinator"))
		response = client.get(reverse("reports:dashboard"))
		self.assertEqual(response.status_code, 200)
		navigation = self.navigation(response)
		for name in (
			"reports:dashboard", "organization:employee-list", "organization:department-list",
			"organization:job-role-list", "training:training-list", "training:assignment-list",
			"assessments:question-list", "certifications:certificate-list",
			"reports:assignment-report", "audit:audit-log-list",
		):
			with self.subTest(route=name):
				self.assertIn(f'href="{reverse(name)}"', navigation)
		self.assertContains(response, "Signed in as shell-coordinator")
		self.assertContains(response, 'method="post" action="/accounts/logout/"')

	def test_shell_marks_dashboard_active_and_exposes_mobile_drawer_controls(self):
		client = Client()
		client.force_login(self.user_with_role("shell-active-dashboard", "Training Coordinator"))
		response = client.get(reverse("reports:dashboard"))
		navigation = self.navigation(response)

		self.assertIn(f'href="{reverse("reports:dashboard")}" aria-current="page">', navigation)
		self.assertContains(response, 'id="app-sidebar"')
		self.assertContains(response, 'id="sidebar-toggle"')
		self.assertContains(response, 'aria-controls="app-sidebar"')
		self.assertContains(response, 'aria-expanded="false"')
		self.assertContains(response, f'src="{static("accounts/shell.js")}"')

	def test_nested_training_page_keeps_training_navigation_active(self):
		client = Client()
		user = self.user_with_role("shell-active-training", "Training Coordinator")
		client.force_login(user)
		training = Training.objects.create(
			code="SHELL-ACTIVE", catalog_title="Shell active training", created_by=user,
		)
		response = client.get(reverse("training:training-detail", kwargs={"pk": training.pk}))
		navigation = self.navigation(response)

		self.assertEqual(response.status_code, 200)
		self.assertIn(f'href="{reverse("training:training-list")}" aria-current="page">', navigation)

	def test_employee_and_manager_navigation_respects_role_boundaries(self):
		for role, expected_report in (("Employee", False), ("Manager", True)):
			with self.subTest(role=role):
				client = Client()
				client.force_login(self.user_with_role(f"shell-{role.lower()}", role, employee=True))
				navigation = self.navigation(client.get(reverse("reports:dashboard")))
				for name in ("organization:employee-list", "training:assignment-list", "certifications:certificate-list"):
					self.assertIn(f'href="{reverse(name)}"', navigation)
				for name in ("training:training-list", "assessments:question-list", "audit:audit-log-list"):
					self.assertNotIn(f'href="{reverse(name)}"', navigation)
				report_link = f'href="{reverse("reports:assignment-report")}"'
				self.assertEqual(report_link in navigation, expected_report)

	def test_employee_only_navigation_uses_permission_derived_learning_destinations(self):
		Group.objects.get(name="Employee").permissions.remove(
			Permission.objects.get(content_type__app_label="organization", codename="view_employee"),
		)
		client = Client()
		client.force_login(self.user_with_role("shell-learning-only", "Employee", employee=True))
		response = client.get(reverse("reports:dashboard"))
		navigation = self.navigation(response)
		self.assertContains(response, "My training")
		self.assertContains(response, "Development")
		self.assertContains(response, "Training calendar")
		self.assertContains(response, "Certificates")
		self.assertNotIn(f'href="{reverse("organization:employee-list")}"', navigation)
		self.assertNotIn(f'href="{reverse("training:training-list")}"', navigation)
		self.assertNotIn("Performance and TNI", navigation)

	def test_directory_navigation_honors_direct_group_and_roleless_permissions(self):
		permission = Permission.objects.get(content_type__app_label="organization", codename="view_employee")
		Group.objects.get(name="Employee").permissions.remove(permission)
		for grant in ("none", "direct", "group", "mixed", "roleless"):
			with self.subTest(grant=grant):
				user = self.user_with_role("directory-" + grant, "Employee", employee=True)
				if grant == "roleless":
					user.groups.clear()
				if grant in {"direct", "roleless"}:
					user.user_permissions.add(permission)
				elif grant == "group":
					group = Group.objects.create(name="Directory viewers")
					group.permissions.add(permission)
					user.groups.add(group)
				elif grant == "mixed":
					user.groups.add(Group.objects.get(name="Training Coordinator"))
				client = Client()
				client.force_login(user)
				nav = self.navigation(client.get(reverse("accounts:profile")))
				self.assertEqual(f'href="{reverse("organization:employee-list")}"' in nav, grant != "none")

	def test_mixed_role_permissions_keep_authorized_destinations_visible(self):
		client = Client()
		user = self.user_with_role("shell-mixed-role", "Employee", employee=True)
		user.groups.add(Group.objects.get(name="Training Coordinator"))
		client.force_login(user)
		navigation = self.navigation(client.get(reverse("reports:dashboard")))
		self.assertIn(f'href="{reverse("training:training-list")}"', navigation)
		self.assertIn(f'href="{reverse("organization:employee-list")}"', navigation)
		self.assertIn("Performance and Development", navigation)

	def test_account_without_employee_profile_has_no_assignment_or_certificate_links(self):
		client = Client()
		client.force_login(self.user_with_role("shell-trainer", "Trainer"))
		navigation = self.navigation(client.get(reverse("reports:dashboard")))
		for name in ("training:assignment-list", "certifications:certificate-list", "reports:assignment-report"):
			self.assertNotIn(f'href="{reverse(name)}"', navigation)

	def test_assignment_page_displays_shared_message_once(self):
		request = RequestFactory().get(reverse("training:assignment-list"))
		request.user = self.user_with_role("shell-message", "Training Coordinator")
		request.session = {}
		request._messages = FallbackStorage(request)
		messages.success(request, "Assignment batch finished")
		html = render_to_string("training/assignment_list.html", {"assignments": []}, request=request)
		self.assertEqual(html.count("Assignment batch finished"), 1)
		self.assertIn('role="status"', html)

	def test_appearance_bootstraps_before_css_on_login_and_authenticated_pages(self):
		client = Client()
		for authenticated in (False, True):
			if authenticated:
				client.force_login(self.user_with_role("appearance-user", "Administrator"))
			response = client.get(reverse("reports:dashboard" if authenticated else "accounts:login"))
			html = response.content.decode()
			script = f'<script src="{static("accounts/appearance.js")}"></script>'
			self.assertIn(script, html)
			self.assertLess(html.index(script), html.index(f'href="{static("accounts/shell.css")}"'))
			self.assertEqual(html.count('class="appearance-control"'), 1)
			self.assertIn('name="appearance" value="system" checked', html)
			for choice in ("System Default", "Light Mode", "Dark Mode"):
				self.assertIn(choice, html)
			self.assertNotIn("DESIGN PREVIEW", html)
			self.assertNotIn("Role preview", html)
		self.assertIsNotNone(finders.find("accounts/appearance.js"))

	def test_appearance_controls_do_not_add_fields_to_login_or_logout_forms(self):
		client = Client()
		for authenticated in (False, True):
			if authenticated:
				client.force_login(self.user_with_role("appearance-forms", "Administrator"))
			html = client.get(reverse("reports:dashboard" if authenticated else "accounts:login")).content.decode()
			for fragment in html.split("<form")[1:]:
				self.assertNotIn('name="appearance"', fragment.split("</form>", 1)[0])


class SharedPresentationTests(SimpleTestCase):
	def test_shell_owns_sidebar_heading_and_active_link_styles(self):
		shell = Path(finders.find("accounts/shell.css")).read_text(encoding="utf-8")
		workspace = Path(finders.find("accounts/workspace.css")).read_text(encoding="utf-8")
		self.assertIn(".primary-nav .nav-section-heading { font-size: 0.65rem; letter-spacing: 0.14em; }", shell)
		self.assertRegex(
			shell,
			r"\.primary-nav \.nav-link\.is-active[^{}]*\{[^}]*border-left-color:\s*var\(--color-brand-primary\)",
		)
		self.assertNotIn(".primary-nav .nav-section-heading", workspace)
		self.assertNotIn(".primary-nav .nav-link.is-active", workspace)
		self.assertIn(".primary-nav .nav-link .shell-icon", workspace)

	def test_components_keep_textual_states_and_escape_content(self):
		for status, modifier in (("COMPLETED", "success"), ("DRAFT", "warning"), ("REVOKED", "danger"), ("IN_PROGRESS", "info")):
			html = render_to_string("components/status_badge.html", {"status": status, "label": "<script>unsafe</script>"})
			self.assertIn(f"status-badge--{modifier}", html)
			self.assertIn("&lt;script&gt;unsafe&lt;/script&gt;", html)
		for component in ("page_header", "empty_state"):
			html = render_to_string(f"components/{component}.html", {"title": "<script>unsafe</script>"})
			self.assertIn("&lt;script&gt;unsafe&lt;/script&gt;", html)
			self.assertNotIn("<script>", html)


class RoleBootstrapTests(TestCase):
	def test_initial_groups_have_organization_permissions(self):
		coordinator = Group.objects.get(name="Training Coordinator")
		self.assertTrue(coordinator.permissions.filter(codename="add_employee").exists())
		self.assertTrue(coordinator.permissions.filter(codename="change_department").exists())
		manager = Group.objects.get(name="Manager")
		self.assertTrue(manager.permissions.filter(codename="view_employee").exists())
		self.assertFalse(manager.permissions.filter(codename="change_employee").exists())

	def test_builtin_auth_user_is_used(self):
		self.assertEqual(get_user_model()._meta.label, "auth.User")

	def test_role_migration_preserves_existing_permissions_and_memberships(self):
		migration = import_module("accounts.migrations.0001_application_roles")
		group = Group.objects.get(name="Training Coordinator")
		unrelated = Permission.objects.get(content_type__app_label="auth", codename="view_group")
		member = get_user_model().objects.create_user(username="existing-member")
		group.permissions.add(unrelated)
		group.user_set.add(member)
		migration.create_roles(apps, None)
		migration.create_roles(apps, None)
		group.refresh_from_db()
		self.assertTrue(group.permissions.filter(pk=unrelated.pk).exists())
		self.assertTrue(group.permissions.filter(codename="add_employee").exists())
		self.assertTrue(group.permissions.filter(codename="change_department").exists())
		self.assertTrue(group.user_set.filter(pk=member.pk).exists())
		self.assertEqual(Group.objects.filter(name="Training Coordinator").count(), 1)

	def test_role_migration_reverse_preserves_groups_and_memberships(self):
		migration = import_module("accounts.migrations.0001_application_roles")
		group = Group.objects.get(name="Manager")
		unrelated = Permission.objects.get(content_type__app_label="auth", codename="view_group")
		member = get_user_model().objects.create_user(username="existing-manager")
		group.permissions.add(unrelated)
		group.user_set.add(member)
		migration.Migration.operations[0].reverse_code(apps, None)
		self.assertTrue(Group.objects.filter(pk=group.pk).exists())
		self.assertTrue(group.user_set.filter(pk=member.pk).exists())
		self.assertTrue(group.permissions.filter(pk=unrelated.pk).exists())
		self.assertTrue(group.permissions.filter(codename="view_employee").exists())
