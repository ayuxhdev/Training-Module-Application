"""Database-free admission and discovery contracts for existing Android workflows."""
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase

from api.capabilities import WORKFLOW_PERMISSIONS, can_use_mobile, mobile_capabilities
from .assignment_management_views import AssignableTrainingVersionListView


class MobileWorkflowCapabilityTests(SimpleTestCase):
    def actor(self, permissions=(), *, employee=None, active=True):
        groups = Mock()
        groups.filter.return_value.exists.return_value = False
        return SimpleNamespace(
            pk=7, is_authenticated=True, is_active=active, employee=employee,
            groups=groups, has_perm=lambda permission: permission in permissions,
        )

    def test_supported_effective_permissions_admit_without_roles_or_employee(self):
        for capability, permissions in WORKFLOW_PERMISSIONS.items():
            for permission in permissions:
                with self.subTest(permission=permission, capability=capability):
                    actor = self.actor({permission})
                    self.assertIn(capability, mobile_capabilities(actor))
                    self.assertTrue(can_use_mobile(actor))
                    self.assertNotIn("personal_learning", mobile_capabilities(actor))

    def test_unrelated_and_not_yet_supported_permissions_do_not_admit(self):
        for permission in ("auth.change_user", "assessments.evaluate_company_exams", "training.manage_trainer_directory"):
            with self.subTest(permission=permission):
                self.assertFalse(can_use_mobile(self.actor({permission})))
        for permission in ("organization.configure_performance", "organization.configure_learning_paths"):
            with self.subTest(permission=permission):
                self.assertTrue(can_use_mobile(self.actor({permission})))

    def test_inactive_and_unsaved_actors_fail_closed_without_queries(self):
        permission = {"training.record_practical_evaluation"}
        for actor in (self.actor(permission, active=False),
                      self.actor(permission, employee=SimpleNamespace(is_active=False)),
                      get_user_model()(pk=9, is_active=True, is_superuser=True)):
            self.assertEqual(mobile_capabilities(actor), [])

    def test_mixed_learner_and_evaluator_keep_separate_capabilities(self):
        actor = self.actor({"training.record_practical_evaluation"},
                           employee=SimpleNamespace(is_active=True))
        self.assertTrue({"personal_learning", "practical_evaluations", "management_workspace"}
                        .issubset(mobile_capabilities(actor)))
        self.assertNotIn("training.add_trainingassignment", mobile_capabilities(actor))

    def test_observation_authoring_needs_each_effective_grant(self):
        permissions = {
            "organization.evaluate_employees",
            "organization.view_performanceevaluation",
            "organization.view_competency_development",
        }
        self.assertIn("record_training_observations", mobile_capabilities(self.actor(permissions)))
        for permission in permissions:
            with self.subTest(missing=permission):
                self.assertNotIn("record_training_observations", mobile_capabilities(self.actor(permissions - {permission})))

    def test_assignable_versions_remain_published_and_order_newest_first(self):
        view = AssignableTrainingVersionListView()
        view.request = SimpleNamespace(query_params={})
        with patch("api.v1.assignment_management_views.TrainingVersion.objects.filter") as versions:
            view.get_queryset()
            versions.assert_called_once_with(status="PUBLISHED", training__is_active=True)
            versions.return_value.select_related.return_value.order_by.assert_called_once_with(
                "training__catalog_title", "training_id", "-version_number", "-pk",
            )
