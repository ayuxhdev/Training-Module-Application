from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from certifications.services import issue_completed_assignment_certificate
from config.model_test_utils import CurriculumTestCase
from organization.models import Department, Employee, JobRole
from training.models import Training, TrainingAssignment

from .queries import assignment_metrics, overdue_assignments


class EmptyDashboardTests(TestCase):
	def test_skip_target_and_assignment_table_are_keyboard_accessible(self):
		user = get_user_model().objects.create_user(username="accessible-report")
		Group.objects.get(name="Training Coordinator").user_set.add(user)
		client = Client()
		client.force_login(user)

		dashboard = client.get("/")
		self.assertContains(dashboard, '<main id="main-content" class="page-content" tabindex="-1">', html=False)

		report = client.get("/reports/assignments/")
		self.assertRegex(
			report.content.decode(),
			r'<form(?=[^>]*\bmethod="get")(?=[^>]*\bclass="[^"]*\bform-stack\b)[^>]*>',
		)
		self.assertContains(report, "Clear filters")
		self.assertRegex(
			report.content.decode(),
			r'<div(?=[^>]*\bclass="[^"]*\btable-scroll\b)(?=[^>]*\brole="region")'
			r'(?=[^>]*\baria-label="Assignment report results")(?=[^>]*\btabindex="0")[^>]*>',
		)
		self.assertRegex(report.content.decode(), r'<table\b[^>]*>')

	def test_company_dashboard_and_report_with_no_assignments(self):
		user = get_user_model().objects.create_user(username="empty-dashboard")
		Group.objects.get(name="Training Coordinator").user_set.add(user)
		client = Client()
		client.force_login(user)
		response = client.get("/")
		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.context["metrics"]["total"], 0)
		self.assertEqual(response.context["metrics"]["completion_percent"], 0)
		self.assertContains(response, "Recent assessment failures")
		self.assertContains(response, "There are no recent assessment failures to review.")
		response = client.get("/reports/assignments/?status=COMPLETED")
		self.assertEqual(response.status_code, 200)
		self.assertEqual(len(response.context["assignments"]), 0)
		self.assertEqual(response.context["paginator"].count, 0)
		self.assertEqual(response.context["page_obj"].number, 1)
		self.assertNotContains(response, 'aria-label="Assignment report pages"')


class ReportingTests(CurriculumTestCase):
	def client_for(self, user):
		client = Client()
		client.force_login(user)
		return client

	def group_user(self, username, group_name):
		user = get_user_model().objects.create_user(username=username)
		Group.objects.get(name=group_name).user_set.add(user)
		return user

	def make_employee(self, code, name, user=None, manager=None, department=None, job_role=None):
		return Employee.objects.create(
			employee_code=code,
			display_name=name,
			user=user,
			department=department or self.department,
			job_role=job_role or self.role,
			reporting_manager=manager,
			date_joined=timezone.localdate(),
		)

	def make_assignment(self, employee, status=TrainingAssignment.Status.ASSIGNED, due_at=None):
		assigned_at = timezone.now() - timedelta(days=2)
		values = {
			"employee": employee,
			"training_version": self.version,
			"status": status,
			"department_at_assignment": employee.department,
			"job_role_at_assignment": employee.job_role,
			"assigned_by": self.user,
			"assigned_at": assigned_at,
			"due_at": due_at,
		}
		if status == TrainingAssignment.Status.IN_PROGRESS:
			values["started_at"] = assigned_at
		if status == TrainingAssignment.Status.CANCELLED:
			values.update(cancelled_at=timezone.now(), cancellation_reason="Cancelled")
		return TrainingAssignment.objects.create(**values)

	def test_assignment_report_renders_a_single_page_result_count(self):
		client = self.client_for(self.group_user("report-one-page", "Training Coordinator"))
		response = client.get("/reports/assignments/")

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.context["paginator"].count, 1)
		self.assertEqual(response.context["page_obj"].number, 1)
		self.assertEqual(len(response.context["assignments"]), 1)
		self.assertContains(response, "Showing 1-1 of 1 assignments.")
		self.assertNotContains(response, 'aria-label="Assignment report pages"')

	def test_assignment_report_paginates_all_rows_and_preserves_filters_and_order(self):
		client = self.client_for(self.group_user("report-many-pages", "Training Coordinator"))
		assignment_ids = []
		for number in range(201):
			employee = self.make_employee(f"PAGE-{number:03}", f"Page employee {number}")
			assignment = self.make_assignment(
				employee,
				due_at=timezone.now() - timedelta(days=1),
			)
			assignment_ids.append(assignment.pk)

		filter_query = f"training={self.training.pk}&overdue_only=on"
		url = f"/reports/assignments/?{filter_query}&page=1"
		first_page = client.get(url)
		self.assertEqual(first_page.status_code, 200)
		self.assertEqual(first_page.context["paginator"].count, 201)
		self.assertEqual(first_page.context["paginator"].per_page, 50)
		self.assertEqual(first_page.context["page_obj"].number, 1)
		self.assertEqual(len(first_page.context["assignments"]), 50)
		self.assertEqual(first_page.context["page_query"], filter_query)
		self.assertContains(first_page, "Showing 1-50 of 201 assignments.")
		self.assertContains(
			first_page,
			f'href="?training={self.training.pk}&amp;overdue_only=on&amp;page=2"',
		)

		displayed_ids = []
		last_page = None
		for number in range(1, first_page.context["paginator"].num_pages + 1):
			response = client.get(f"/reports/assignments/?{filter_query}&page={number}")
			self.assertEqual(response.status_code, 200)
			displayed_ids.extend(row.pk for row in response.context["assignments"])
			last_page = response
		self.assertEqual(len(displayed_ids), 201)
		self.assertEqual(len(set(displayed_ids)), 201)
		expected_ids = list(
			TrainingAssignment.objects.filter(pk__in=assignment_ids)
			.order_by("-assigned_at", "pk")
			.values_list("pk", flat=True)
		)
		self.assertEqual(displayed_ids, expected_ids)
		self.assertEqual(last_page.context["page_obj"].number, 5)
		self.assertEqual(len(last_page.context["assignments"]), 1)
		self.assertContains(last_page, "Showing 201-201 of 201 assignments.")
		self.assertNotContains(last_page, 'rel="next" aria-label="Next page"')

		for page, expected_number in (("not-a-page", 1), ("-1", 5), ("999", 5)):
			with self.subTest(page=page):
				response = client.get(f"/reports/assignments/?{filter_query}&page={page}")
				self.assertEqual(response.status_code, 200)
				self.assertEqual(response.context["page_obj"].number, expected_number)

	def test_administrator_and_coordinator_see_company_metrics(self):
		self.finish_attempt(self.quiz, correct=False)
		self.assignment.due_at = self.now + timedelta(minutes=1)
		self.assignment.save()
		self.complete_assignment()
		certificate = issue_completed_assignment_certificate(self.assignment.pk)

		assigned_employee = self.make_employee("GN-101", "Assigned employee")
		self.make_assignment(assigned_employee, due_at=timezone.now() - timedelta(days=1))
		cancelled_employee = self.make_employee("GN-102", "Cancelled employee")
		self.make_assignment(
			cancelled_employee,
			status=TrainingAssignment.Status.CANCELLED,
			due_at=timezone.now() - timedelta(days=1),
		)

		for group_name in ("Administrator", "Training Coordinator"):
			with self.subTest(group=group_name):
				response = self.client_for(self.group_user(f"dashboard-{group_name}", group_name)).get("/")
				self.assertEqual(response.status_code, 200)
				self.assertEqual(response.context["role"], "company")
				self.assertContains(response, "Company dashboard")
				self.assertContains(response, "Employees")
				self.assertContains(response, "Departments")
				self.assertContains(response, f'href="{reverse("training:training-list")}"')
				self.assertContains(response, "Assignment report")
				self.assertContains(response, "Audit log")
				self.assertContains(response, "Total assignments")
				self.assertContains(response, "Certificates issued")
				self.assertEqual(response.context["active_employee_count"], 3)
				self.assertEqual(response.context["department_count"], 1)
				self.assertEqual(response.context["published_training_count"], 1)
				self.assertEqual(response.context["certificates_issued"], 1)
				metrics = response.context["metrics"]
				self.assertEqual((metrics["total"], metrics["assigned"], metrics["completed"], metrics["cancelled"]), (3, 1, 1, 1))
				self.assertEqual(metrics["eligible"], 2)
				self.assertEqual(metrics["overdue"], 1)
				self.assertEqual(metrics["completion_percent"], 50.0)
				self.assertTrue(response.context["recent_attempts"])

		coordinator = self.group_user("report-certificate-coordinator", "Training Coordinator")
		coordinator_client = self.client_for(coordinator)
		self.assertContains(coordinator_client.get("/reports/assignments/"), "Issued")
		self.assertEqual(coordinator_client.post(
			f"/certificates/{certificate.pk}/revoke/", {"reason": "Issued in error"},
		).status_code, 302)
		self.assertContains(coordinator_client.get("/reports/assignments/"), "Revoked")

	def test_dashboard_preserves_role_navigation_and_selected_state(self):
		for group_name, role in (("Administrator", "company"), ("Training Coordinator", "company"), ("Manager", "manager"), ("Employee", "employee")):
			with self.subTest(role=group_name):
				user = self.group_user(f"dashboard-navigation-{group_name}", group_name)
				if role != "company":
					self.make_employee(f"NAV-{role}", f"Navigation {role}", user=user)
				response = self.client_for(user).get("/")
				html = response.content.decode()
				navigation = html.split('id="primary-navigation"', 1)[1].split("</nav>", 1)[0]
				main = html.split('<main id="main-content"', 1)[1].split("</main>", 1)[0]
				self.assertEqual(response.context["role"], role)
				self.assertEqual('aria-label="Management quick actions"' in main, role != "employee")
				self.assertEqual(navigation.count('aria-current="page"'), 1)
				self.assertIn(f'href="{reverse("reports:dashboard")}" aria-current="page"', navigation)
				for route in ("training:assignment-list", "certifications:certificate-list"):
					self.assertEqual(navigation.count(f'href="{reverse(route)}"'), 1)
					in_quick_actions = route == "training:assignment-list" and role != "employee"
					self.assertEqual(f'href="{reverse(route)}"' in main, in_quick_actions)
				management_routes = {
					"organization:employee-list": "organization.view_employee",
					"organization:department-list": "organization.view_department",
					"organization:job-role-list": "organization.view_jobrole",
					"training:training-list": "training.view_training",
					"assessments:question-list": "assessments.view_question",
					"audit:audit-log-list": "audit.view_auditlog",
				}
				for route, permission in management_routes.items():
					self.assertEqual(f'href="{reverse(route)}"' in navigation, user.has_perm(permission))
				self.assertEqual(f'href="{reverse("reports:assignment-report")}"' in navigation, role != "employee")

	def test_dashboard_groups_authoritative_metrics_and_compacts_failure_details(self):
		self.finish_attempt(self.quiz, correct=False)
		response = self.client_for(self.group_user("dashboard-panels", "Administrator")).get("/")
		self.assertContains(response, 'class="dashboard-panels"', count=1)
		self.assertContains(response, 'class="dashboard-summary"', count=1)
		self.assertContains(response, 'class="dashboard-failures"', count=1)
		self.assertNotContains(response, "dashboard-record-card")
		metrics = response.context["metrics"]
		dot_class = {"assigned": "", "in_progress": " dashboard-state-dot--info", "completed": " dashboard-state-dot--success", "overdue": " dashboard-state-dot--warning"}
		for label, key in (("Total assignments", "total"), ("Assigned", "assigned"), ("In progress", "in_progress"), ("Completed", "completed"), ("Overdue", "overdue")):
			dot = f'<span class="dashboard-state-dot{dot_class[key]}" aria-hidden="true"></span>' if key in dot_class else ""
			self.assertContains(response, f'<dt>{dot}{label}</dt><dd>{metrics[key]}</dd>', html=True)
		self.assertContains(response, f'{metrics["completion_percent"]}<span aria-hidden="true">%</span>')
		self.assertContains(response, "cancelled assignments are excluded")
		self.assertContains(response, "Overdue assignments are also counted")
		for attempt in response.context["recent_attempts"]:
			self.assertContains(response, attempt.assessment.title)
			self.assertContains(response, attempt.assignment.employee.display_name)
			self.assertContains(response, f'{attempt.score_points} / {attempt.maximum_points}')
			self.assertContains(response, attempt.submitted_at.strftime("%Y-%m-%d"))
		self.assertContains(response, "Not passed")

	def test_manager_scope_is_recursive_and_filters_never_expand_it(self):
		manager_user = self.group_user("report-manager", "Manager")
		manager = self.make_employee("GN-201", "Manager", user=manager_user)
		child = self.make_employee("GN-202", "Direct report", manager=manager)
		grandchild = self.make_employee("GN-203", "Second-level report", manager=child)
		self.make_assignment(child, due_at=timezone.now() - timedelta(days=1))
		grandchild_assignment = self.make_assignment(
			grandchild,
			status=TrainingAssignment.Status.IN_PROGRESS,
			due_at=timezone.now() + timedelta(days=1),
		)
		outsider_department = Department.objects.create(code="OUT", name="Outside department")
		outsider_role = JobRole.objects.create(code="OUT", name="Outside role")
		outsider = self.make_employee(
			"GN-204", "Outside employee", department=outsider_department, job_role=outsider_role,
		)
		self.make_assignment(outsider, due_at=timezone.now() + timedelta(days=1))
		outsider_training = Training.objects.create(code="OUTSIDE", catalog_title="Outside training", created_by=self.user)
		outsider_version = self.new_version()

		current_assignment = self.assignment
		self.assignment = grandchild_assignment
		try:
			self.finish_attempt(self.quiz, correct=False)
			self.complete_assignment()
		finally:
			self.assignment = current_assignment
		self.finish_attempt(self.quiz, correct=False)

		client = self.client_for(manager_user)
		response = client.get("/")
		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.context["role"], "manager")
		self.assertContains(response, "Team dashboard")
		self.assertContains(response, f'href="{reverse("organization:employee-list")}"')
		self.assertContains(response, 'href="/assignments/"')
		self.assertContains(response, "Assignment report")
		self.assertContains(response, "Active employees in scope")
		self.assertContains(response, "Certificates issued")
		self.assertNotContains(response, "Audit history")
		self.assertNotContains(response, "Question bank")
		self.assertEqual(response.context["employees_in_scope"], 3)
		self.assertEqual(response.context["metrics"]["total"], 2)
		self.assertEqual(response.context["metrics"]["assigned"], 1)
		self.assertEqual(response.context["metrics"]["completed"], 1)
		self.assertEqual(response.context["metrics"]["overdue"], 1)
		self.assertEqual(response.context["metrics"]["completion_percent"], 50.0)
		self.assertEqual(
			{employee.display_name for employee in response.context["incomplete_employees"]},
			{child.display_name},
		)
		self.assertTrue(all(
			attempt.assignment_id != current_assignment.pk
			for attempt in response.context["recent_attempts"]
		))
		self.assertNotContains(response, outsider.display_name)

		report = client.get(f"/reports/assignments/?training={self.training.pk}&page=1")
		self.assertEqual(report.status_code, 200)
		self.assertEqual(report.context["page_obj"].paginator.count, 2)
		self.assertContains(report, child.display_name)
		self.assertContains(report, grandchild.display_name)
		self.assertNotContains(report, outsider.display_name)
		self.assertEqual(len(report.context["assignments"]), 2)
		version_report = client.get(f"/reports/assignments/?training_version={self.version.pk}")
		self.assertEqual(version_report.status_code, 200)
		self.assertEqual(len(version_report.context["assignments"]), 2)
		overdue_report = client.get("/reports/assignments/?overdue_only=on")
		self.assertEqual(overdue_report.status_code, 200)
		self.assertEqual(len(overdue_report.context["assignments"]), 1)
		self.assertEqual(overdue_report.context["assignments"][0].employee_id, child.pk)
		for parameter, value in (
			("department", outsider_department.pk),
			("job_role", outsider_role.pk),
			("training", outsider_training.pk),
			("training_version", outsider_version.pk),
			("status", "NOT_A_STATUS"),
		):
			with self.subTest(parameter=parameter):
				filtered = client.get(f"/reports/assignments/?{parameter}={value}")
				self.assertEqual(filtered.status_code, 400)
				self.assertNotIn(outsider.display_name, filtered.content.decode())

	def test_employee_dashboard_and_assessment_results_are_self_only(self):
		Group.objects.get(name="Employee").user_set.add(self.employee_user)
		self.finish_attempt(self.quiz, correct=False)
		outsider_user = get_user_model().objects.create_user(username="other-report-user")
		outsider = self.make_employee("GN-301", "Other employee", user=outsider_user)
		outsider_assignment = self.make_assignment(outsider, status=TrainingAssignment.Status.IN_PROGRESS)
		current_assignment = self.assignment
		self.assignment = outsider_assignment
		try:
			self.finish_attempt(self.quiz, correct=False)
		finally:
			self.assignment = current_assignment
		self.complete_assignment()
		certificate = issue_completed_assignment_certificate(self.assignment.pk)

		client = self.client_for(self.employee_user)
		response = client.get("/")
		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.context["role"], "employee")
		self.assertContains(response, "My training")
		self.assertContains(response, 'href="/assignments/"')
		self.assertContains(response, 'href="/certificates/"')
		self.assertContains(response, "Action Required")
		self.assertContains(response, "Recent Certificates")
		self.assertContains(response, certificate.training_title_snapshot)
		self.assertContains(response, certificate.certificate_number)
		self.assertContains(response, "Version")
		self.assertContains(response, "Issue date")
		self.assertContains(
			response,
			reverse("certifications:certificate-detail", kwargs={"pk": certificate.pk}),
		)
		self.assertNotContains(response, "Assignment report")
		self.assertNotContains(response, "Audit history")
		self.assertEqual(response.context["metrics"]["completed"], 1)
		self.assertEqual(response.context["certificates"].count(), 1)
		self.assertTrue(response.context["recent_attempts"])
		self.assertTrue(all(
			attempt.assignment_id == self.assignment.pk
			for attempt in response.context["recent_attempts"]
		))
		self.assertNotContains(response, outsider.display_name)
		self.assertEqual(client.get("/reports/assignments/?page=-1").status_code, 403)

	def test_employee_dashboard_marks_overdue_actions_without_duplicate_rows(self):
		Group.objects.get(name="Employee").user_set.add(self.employee_user)
		self.assignment.status = TrainingAssignment.Status.ASSIGNED
		self.assignment.started_at = None
		self.assignment.due_at = self.now + timedelta(minutes=1)
		self.assignment.save()
		client = self.client_for(self.employee_user)

		assigned_response = client.get("/")
		assigned = assigned_response.context["assigned_training"][0]
		self.assertEqual(assigned.pk, self.assignment.pk)
		self.assertEqual(assigned.training_version_id, self.version.pk)
		self.assertTrue(assigned.is_overdue)
		self.assertContains(assigned_response, "Overdue")
		self.assertContains(assigned_response, "Start training")
		self.assertNotContains(assigned_response, "<dt>Version</dt>", html=True)
		self.assertContains(assigned_response, "Due date")
		self.assertContains(
			assigned_response,
			reverse("training:assignment-detail", kwargs={"pk": self.assignment.pk}),
		)
		self.assertEqual(assigned_response.content.decode().count(self.version.title), 1)

		self.assignment.status = TrainingAssignment.Status.IN_PROGRESS
		self.assignment.started_at = self.now + timedelta(minutes=2)
		self.assignment.save()
		in_progress_response = client.get("/")
		in_progress = in_progress_response.context["in_progress_training"][0]
		self.assertEqual(in_progress.pk, self.assignment.pk)
		self.assertEqual(in_progress.training_version_id, self.version.pk)
		self.assertTrue(in_progress.is_overdue)
		self.assertContains(in_progress_response, "In progress")
		self.assertContains(in_progress_response, "Continue training")
		self.assertContains(in_progress_response, "Due date")
		self.assertNotContains(in_progress_response, "<dt>Version</dt>", html=True)
		self.assertContains(
			in_progress_response,
			reverse("training:assignment-detail", kwargs={"pk": self.assignment.pk}),
		)
		self.assertEqual(in_progress_response.content.decode().count(self.version.title), 1)

	def test_employee_dashboard_shows_action_and_certificate_empty_states(self):
		user = self.group_user("empty-employee-dashboard", "Employee")
		self.make_employee("GN-302", "Unassigned learner", user=user)
		response = self.client_for(user).get("/")

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, "There is no assigned or in-progress training that needs your attention.")
		self.assertContains(response, "Certificates you earn will be available here.")

	def test_overdue_definition_excludes_completed_and_cancelled_and_zero_is_safe(self):
		self.assignment.due_at = self.now + timedelta(minutes=1)
		self.assignment.save()
		self.complete_assignment()
		assigned_employee = self.make_employee("GN-401", "Overdue employee")
		overdue_assignment = self.make_assignment(
			assigned_employee,
			due_at=timezone.now() - timedelta(days=1),
		)
		cancelled_employee = self.make_employee("GN-402", "Cancelled employee")
		cancelled_assignment = self.make_assignment(
			cancelled_employee,
			status=TrainingAssignment.Status.CANCELLED,
			due_at=timezone.now() - timedelta(days=1),
		)
		queryset = TrainingAssignment.objects.filter(
			pk__in=(self.assignment.pk, overdue_assignment.pk, cancelled_assignment.pk),
		)
		self.assertEqual(list(overdue_assignments(queryset).values_list("pk", flat=True)), [overdue_assignment.pk])
		metrics = assignment_metrics(queryset)
		self.assertEqual(metrics["overdue"], 1)
		self.assertEqual(metrics["eligible"], 2)
		self.assertEqual(metrics["completion_percent"], 50.0)
		zero_metrics = assignment_metrics(TrainingAssignment.objects.none())
		self.assertEqual(zero_metrics["eligible"], 0)
		self.assertEqual(zero_metrics["completion_percent"], 0)

	def test_root_redirects_anonymous_users_and_unlinked_roles_get_safe_landing(self):
		self.assertEqual(self.client_for(self.user).get("/").status_code, 200)
		self.assertEqual(settings.LOGIN_REDIRECT_URL, "/")
		anonymous = Client().get("/")
		self.assertEqual(anonymous.status_code, 302)
		self.assertIn("/accounts/login/", anonymous.url)

		unlinked_employee = self.group_user("unlinked-employee", "Employee")
		response = self.client_for(unlinked_employee).get("/")
		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.context["role"], "unavailable")
		self.assertEqual(self.client_for(unlinked_employee).get("/reports/assignments/").status_code, 403)
		for group_name in ("Trainer", "Supervisor"):
			other_role_user = self.group_user(f"unsupported-{group_name}", group_name)
			other_role_response = self.client_for(other_role_user).get("/")
			self.assertEqual(other_role_response.context["role"], "unavailable")

		inactive_user = self.group_user("inactive-employee", "Employee")
		inactive_employee = self.make_employee("GN-501", "Inactive employee", user=inactive_user)
		inactive_employee.is_active = False
		inactive_employee.deactivation_reason = "Left"
		inactive_employee.save()
		inactive_response = self.client_for(inactive_user).get("/")
		self.assertEqual(inactive_response.status_code, 302)
