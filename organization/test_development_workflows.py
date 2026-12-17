"""Focused proposed P02 regressions for the guarded disposable MySQL profiles."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch
from contextlib import ExitStack
from types import SimpleNamespace
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import close_old_connections, connection, models, transaction
from django.test import SimpleTestCase, RequestFactory
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditLog
from audit.services import AuditWriteError, record_event
from config.model_test_utils import CurriculumTestCase
from config.role_requirement_test_config import ENGINE
from config.role_requirement_test_runner import require_authorized_connection
from notifications.models import Notification
from training.models import RoleTrainingRequirement, Training, TrainingAssignment, TrainingVersion
from training.prerequisites import configure_prerequisite, would_create_cycle

from .development_models import DevelopmentMilestone, DevelopmentPlan, LearningPathStep, TrainingRequest
from .development_services import (
    create_plan, enroll_path, path_progress, review_request, save_milestone, save_path,
    save_path_step, submit_request, transition_path, transition_plan, update_milestone_progress,
    visible_enrollments, visible_plans, visible_requests,
)
from .models import Department, Employee, JobRole


def physical_training(code, actor):
    training = Training.objects.create(code=code, catalog_title=code, created_by=actor)
    version = TrainingVersion.objects.create(
        training=training, version_number=1, title=code, created_by=actor,
        delivery_type=TrainingVersion.DeliveryType.PHYSICAL,
        physical_delivery_notes="Bring protective equipment.", attendance_required=True,
    )
    version.status = TrainingVersion.Status.PUBLISHED
    version.published_at = timezone.now()
    version.published_by = actor
    version.save()
    return training, version


class PrerequisiteGraphTests(SimpleTestCase):
    def test_indirect_and_self_cycles(self):
        edges = [(1, 2), (2, 3), (2, 4)]
        self.assertTrue(would_create_cycle(edges, 3, 1))
        self.assertTrue(would_create_cycle(edges, 1, 1))
        self.assertFalse(would_create_cycle(edges, 3, 4))
        self.assertFalse(would_create_cycle(edges, 5, 1))


class DevelopmentEntryTests(SimpleTestCase):
    def test_read_only_and_competency_capabilities_reach_their_workspace(self):
        from .development_views import index
        cases = (
            ({"organization.review_development_plans"}, "development:plan-list"),
            ({"organization.view_company_development"}, "development:plan-list"),
            ({"organization.review_training_requests"}, "development:request-list"),
            ({"organization.enroll_learning_paths"}, "development:path-list"),
            ({"organization.configure_learning_paths"}, "development:path-list"),
            ({"organization.view_competency_development"}, "competency:matrix"),
            ({"organization.review_development_followups"}, "competency:followups"),
        )
        for permissions, destination in cases:
            with self.subTest(permissions=permissions), ExitStack() as stack:
                for method in ("visible_plans", "request_subjects", "visible_requests", "visible_paths"):
                    query = stack.enter_context(patch("organization.development_views.services." + method))
                    query.return_value.exists.return_value = False
                request = RequestFactory().get(reverse("development:index"))
                request.user = SimpleNamespace(is_authenticated=True,
                    has_perm=lambda name: name in permissions,
                    has_perms=lambda names: all(name in permissions for name in names))
                response = index(request)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response.url, reverse(destination))


class DevelopmentWorkflowTests(CurriculumTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        users = get_user_model().objects
        cls.owner = users.create_user(username="p02-owner", is_superuser=True)
        cls.reviewer = users.create_user(username="p02-reviewer", is_superuser=True)
        cls.outside = users.create_user(username="p02-outside")
        cls.target, cls.target_version = physical_training("P02-TARGET", cls.owner)

    def test_development_index_and_navigation_are_permission_aware(self):
        self.client.force_login(self.employee_user)
        response = self.client.get(reverse("development:index"))
        self.assertRedirects(response, reverse("development:request-list"))

        self.client.force_login(self.outside)
        response = self.client.get(reverse("development:index"))
        self.assertEqual(response.status_code, 403)

    def test_competency_only_users_reach_their_authorized_workspace(self):
        user = get_user_model().objects.create_user(username="p02-competency")
        permission = Permission.objects.get(
            content_type__app_label="organization", codename="view_competency_development",
        )
        user.user_permissions.add(permission)
        self.client.force_login(user)
        response = self.client.get(reverse("development:index"))
        self.assertRedirects(response, reverse("competency:matrix"))

    def test_plan_detail_explains_missing_milestone_prerequisite(self):
        plan = create_plan(
            self.owner, employee_id=self.employee.pk, reviewer_id=self.reviewer.pk,
            title="Connected development", objectives="Improve practical capability.",
            period_start=date(2026, 1, 1), period_end=date(2027, 1, 1),
        )
        self.client.force_login(self.owner)
        response = self.client.get(reverse("development:plan-detail", args=[plan.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Add at least one milestone before sending")

    def test_request_detail_explains_waiting_without_assignment(self):
        item = submit_request(
            self.employee_user, employee_id=self.employee.pk,
            requested_title="Future course", justification="Required for a future assignment.",
        )
        held = review_request(self.reviewer, item.pk, approve=True, reason="Find a suitable course.")
        self.client.force_login(self.reviewer)
        response = self.client.get(reverse("development:request-detail", args=[held.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "waiting for an available training course")
        self.assertContains(response, "No assignment has been created")

    def test_learner_requests_are_private_and_retried_without_duplicate_rows(self):
        arguments = {
            "employee_id": self.employee.pk,
            "requested_title": "  Pump repair ",
            "justification": "Prepare for a maintenance assignment.",
        }
        item = submit_request(self.employee_user, **arguments)
        self.assertEqual(item.pk, submit_request(self.employee_user, **(arguments | {"requested_title": "pump   repair"})).pk)
        self.assertEqual(TrainingRequest.objects.filter(employee=self.employee).count(), 1)
        self.assertFalse(visible_requests(self.outside).filter(pk=item.pk).exists())
        self.client.force_login(self.outside)
        self.assertEqual(self.client.get(reverse("development:request-detail", args=[item.pk])).status_code, 404)
        with self.assertRaises(PermissionDenied):
            submit_request(self.outside, **arguments)
        with self.assertRaises(ValidationError):
            submit_request(self.employee_user, **(arguments | {"justification": "Another submission."}))

    def test_request_catalog_excludes_courses_without_a_published_version(self):
        draft = Training.objects.create(code="P02-UNPUBLISHED", catalog_title="Unpublished course", created_by=self.owner)
        self.client.force_login(self.employee_user)
        page = self.client.get(reverse("development:request-create"))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, draft.catalog_title)
        with self.assertRaises(ValidationError):
            submit_request(
                self.employee_user, employee_id=self.employee.pk, training_id=draft.pk, justification="Ineligible course.",
            )

    def test_request_approval_is_atomic_and_reuses_the_pinned_assignment_on_retry(self):
        item = submit_request(
            self.employee_user, employee_id=self.employee.pk, training_id=self.target.pk, justification="Need this course.",
        )

        def fail_review(actor, action, target, **details):
            if action == "organization.trainingrequest.reviewed":
                raise AuditWriteError("Synthetic audit failure")
            return record_event(actor, action, target, **details)

        with patch("organization.development_services.record_event", side_effect=fail_review):
            with self.assertRaises(AuditWriteError):
                review_request(self.reviewer, item.pk, approve=True, reason="Aligned with the plan.")
        item.refresh_from_db()
        self.assertEqual(item.status, TrainingRequest.Status.PENDING)
        self.assertFalse(TrainingAssignment.objects.filter(training_version=self.target_version).exists())
        first = review_request(self.reviewer, item.pk, approve=True, reason="Aligned with the plan.")
        again = review_request(self.reviewer, item.pk, approve=True, reason="Aligned with the plan.")
        self.assertEqual(first.assignment_id, again.assignment_id)
        self.assertEqual(first.assignment.training_version_id, self.target_version.pk)
        self.assertEqual(TrainingAssignment.objects.filter(training_version=self.target_version).count(), 1)
        self.assertEqual(Notification.objects.filter(assignment_id=first.assignment_id).count(), 1)

    def test_nomination_cannot_be_approved_by_its_author_and_unavailable_course_can_wait(self):
        item = submit_request(
            self.owner, employee_id=self.employee.pk, requested_title="New training", justification="Required in the future.",
        )
        with self.assertRaises(PermissionDenied):
            review_request(self.owner, item.pk, approve=True, reason="Self decision")
        held = review_request(self.reviewer, item.pk, approve=True, reason="Find suitable training.")
        self.assertEqual(held.status, TrainingRequest.Status.WAITING)
        self.assertIsNone(held.assignment_id)
        approved = review_request(
            self.reviewer, item.pk, approve=True, training_id=self.target.pk, reason="Course now available.",
        )
        self.assertEqual(approved.status, TrainingRequest.Status.APPROVED)
        self.assertEqual(approved.assignment.training_version_id, self.target_version.pk)

    def test_plan_draft_visibility_transition_authority_and_assignment_evidence(self):
        plan = create_plan(
            self.owner, employee_id=self.employee.pk, reviewer_id=self.reviewer.pk,
            title="Practical development", objectives="Improve equipment handling.",
            period_start=date(2026, 1, 1), period_end=date(2027, 1, 1),
        )
        self.assertFalse(visible_plans(self.employee_user).filter(pk=plan.pk).exists())
        with self.assertRaises(ValidationError):
            transition_plan(self.owner, plan.pk, "submit")
        milestone = save_milestone(
            self.owner, plan.pk, title="Safety fundamentals", activity="Complete the safety training.",
            target_date=date(2026, 12, 1), training_id=self.training.pk,
        )
        transition_plan(self.owner, plan.pk, "submit")
        with self.assertRaises(PermissionDenied):
            transition_plan(self.owner, plan.pk, "approve")
        transition_plan(self.reviewer, plan.pk, "approve")
        transition_plan(self.owner, plan.pk, "activate")
        self.assertTrue(visible_plans(self.employee_user).filter(pk=plan.pk).exists())
        with self.assertRaises(ValidationError):
            update_milestone_progress(
                self.owner, plan.pk, milestone.pk, status=DevelopmentMilestone.Status.COMPLETED,
                assignment_id=self.assignment.pk,
            )
        self.complete_assignment()
        update_milestone_progress(
            self.owner, plan.pk, milestone.pk, status=DevelopmentMilestone.Status.COMPLETED,
            assignment_id=self.assignment.pk,
        )
        self.assertEqual(transition_plan(self.owner, plan.pk, "complete").status, DevelopmentPlan.Status.COMPLETED)
        with self.assertRaises(ValidationError):
            save_milestone(
                self.owner, plan.pk, milestone_id=milestone.pk, title="Rewrite", activity="Rewrite",
                target_date=date(2026, 12, 1),
            )

    def test_learning_path_history_remains_pinned_and_progress_uses_assignment(self):
        path = save_path(self.owner, title="Safety learning", title_hi="सुरक्षा प्रशिक्षण", eligible_role_id=self.role.pk)
        step = save_path_step(self.owner, path.pk, training_version_id=self.version.pk, position=1, is_required=True)
        transition_path(self.owner, path.pk, publish=True)
        enrollment = enroll_path(self.owner, path.pk, self.employee.pk)
        self.assertEqual(enrollment.pk, enroll_path(self.owner, path.pk, self.employee.pk).pk)
        self.assertFalse(visible_enrollments(self.outside).filter(pk=enrollment.pk).exists())
        self.assertEqual(path_progress(enrollment, "hi")["title"], "सुरक्षा प्रशिक्षण")
        self.assertEqual(path_progress(enrollment)["completed_count"], 0)
        self.complete_assignment()
        progress = path_progress(enrollment)
        self.assertEqual(progress["completed_count"], 1)
        self.assertEqual(progress["steps"][0]["assignment_id"], self.assignment.pk)
        with self.assertRaises(ValidationError):
            save_path_step(
                self.owner, path.pk, step_id=step.pk, training_version_id=self.target_version.pk,
                position=1, is_required=True,
            )
        transition_path(self.owner, path.pk, publish=False)
        save_path(self.owner, title="New safety path", previous_revision_id=path.pk)
        self.assertEqual(LearningPathStep.objects.get(pk=step.pk).training_version_id, self.version.pk)
        self.assertEqual(path_progress(enrollment)["completed_count"], 1)

    def test_prerequisites_gate_new_assignments_and_preserve_role_mandatory_contract(self):
        configure_prerequisite(self.owner, self.target.pk, self.training.pk)
        with self.assertRaises(ValidationError):
            configure_prerequisite(self.owner, self.training.pk, self.target.pk)
        with self.assertRaises(ValidationError):
            RoleTrainingRequirement.objects.create(job_role=self.role, training_version=self.target_version, created_by=self.owner)
        assignment_values = {
            "employee": self.employee, "training_version": self.target_version,
            "department_at_assignment": self.department, "job_role_at_assignment": self.role, "assigned_by": self.owner,
        }
        with self.assertRaises(ValidationError):
            TrainingAssignment.objects.create(**assignment_values)
        self.complete_assignment()
        assigned = TrainingAssignment.objects.create(**assignment_values)
        self.assertEqual(assigned.training_version_id, self.target_version.pk)
        self.assertEqual(self.assignment.training_version_id, self.version.pk)

    def test_active_mandatory_training_blocks_new_prerequisite_rules(self):
        requirement = RoleTrainingRequirement.objects.create(
            job_role=self.role, training_version=self.target_version, created_by=self.owner,
        )
        with self.assertRaises(ValidationError):
            configure_prerequisite(self.owner, self.target.pk, self.training.pk)
        self.assertTrue(RoleTrainingRequirement.objects.get(pk=requirement.pk).is_active)


GUARDED_MYSQL = (
    settings.DATABASES.get("default", {}).get("ENGINE") == ENGINE
    and hasattr(settings, "INTEGRATION_TEST_CONFIG")
)


@skipUnless(GUARDED_MYSQL, "Requires the approved guarded MySQL integration profile.")
class DevelopmentApprovalConcurrencyTests(SimpleTestCase):
    databases = {"default"} if GUARDED_MYSQL else set()

    def setUp(self):
        require_authorized_connection(connection)
        self.assertTrue(connection.get_autocommit())
        token = f"p02-{uuid4().hex[:12]}"
        self.user_ids = []
        self.department_id = self.role_id = self.employee_id = self.training_id = self.version_id = None
        self.addCleanup(self.cleanup_owned_rows)
        self.reviewer = get_user_model().objects.create_user(username=f"{token}-reviewer", is_superuser=True)
        self.user_ids.append(self.reviewer.pk)
        learner = get_user_model().objects.create_user(username=f"{token}-learner")
        self.user_ids.append(learner.pk)
        self.department_id = Department.objects.create(code=token, name=token).pk
        self.role_id = JobRole.objects.create(code=token, name=token).pk
        self.employee_id = Employee.objects.create(
            employee_code=token, display_name=token, user=learner, job_role_id=self.role_id,
            department_id=self.department_id, date_joined=timezone.localdate(),
        ).pk
        training, version = physical_training(token, self.reviewer)
        self.training_id, self.version_id = training.pk, version.pk
        self.request = submit_request(
            learner, employee_id=self.employee_id, training_id=self.training_id, justification="Synthetic concurrency case.",
        )

    def cleanup_owned_rows(self):
        require_authorized_connection(connection)
        with transaction.atomic():
            for model, fields in (
                (AuditLog, {"actor_id__in": self.user_ids}),
                (Notification, {"employee_id": self.employee_id}),
                (TrainingRequest, {"employee_id": self.employee_id}),
                (TrainingAssignment, {"employee_id": self.employee_id, "training_version_id": self.version_id}),
                (TrainingVersion, {"pk": self.version_id, "training_id": self.training_id}),
                (Training, {"pk": self.training_id}),
                (Employee, {"pk": self.employee_id}),
                (get_user_model(), {"pk__in": self.user_ids}),
                (Department, {"pk": self.department_id}),
                (JobRole, {"pk": self.role_id}),
            ):
                # Skip rows whose setup failed before their fresh identity was allocated.
                if None not in fields.values():
                    models.QuerySet(model, using="default").filter(**fields)._raw_delete("default")

    def test_two_concurrent_approvals_create_one_assignment_and_notification(self):
        start = Barrier(2, timeout=10)

        def approve():
            close_old_connections()
            try:
                require_authorized_connection(connection)
                actor = get_user_model().objects.get(pk=self.reviewer.pk)
                start.wait()
                return review_request(actor, self.request.pk, approve=True, reason="Approved by both retries.").assignment_id
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.submit(approve), pool.submit(approve)
            self.assertEqual(first.result(timeout=30), second.result(timeout=30))
        self.assertEqual(TrainingAssignment.objects.filter(employee_id=self.employee_id).count(), 1)
        self.assertEqual(Notification.objects.filter(employee_id=self.employee_id).count(), 1)
        self.assertEqual(AuditLog.objects.filter(
            actor_id=self.reviewer.pk, action="organization.trainingrequest.reviewed",
        ).count(), 1)
