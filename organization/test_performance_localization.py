from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.http import HttpResponse
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse
from django.utils.translation import override

from . import performance_services as services, performance_views as views
from .performance_models import TrainingNeed


class PerformanceLocalizationTests(SimpleTestCase):
    sections = {
        "rating-scales": ("Rating scales", "रेटिंग पैमाने"),
        "rating-levels": ("Rating levels", "रेटिंग स्तर"),
        "competencies": ("Competencies", "दक्षताएँ"),
        "role-targets": ("Job-role targets", "कार्य-भूमिका लक्ष्य"),
        "training-mappings": ("Training mappings", "प्रशिक्षण मैपिंग"),
    }

    @staticmethod
    def render_offline(request, template, context):
        # Render the real template without database-backed shell context processors.
        return HttpResponse(render_to_string(template, {
            **context, "user": request.user,
            "perms": {"organization": {"configure_performance": request.user.has_perm(services.CONFIGURE)}},
        }))

    def request(self, permissions, *, data=None):
        request = RequestFactory().get("/") if data is None else RequestFactory().post("/", data)
        request.user = SimpleNamespace(
            pk=7, is_authenticated=True, is_active=True, get_username="Reviewer",
            has_perm=lambda permission: permission in permissions,
        )
        return request

    def configuration_response(self, section, *, edit=False):
        request = self.request({services.CONFIGURE})
        with (
            patch.object(views, "_page", return_value=SimpleNamespace(object_list=[])),
            patch.object(views, "_configuration_readiness", return_value=[]),
            patch.object(views, "render", side_effect=self.render_offline),
        ):
            return (views.configuration_edit if edit else views.configuration_index)(request, section)

    def review_response(self, *, data=None):
        request = self.request({services.VIEW_EVALUATIONS, services.REVIEW}, data=data)
        employee = SimpleNamespace(user_id=9, display_name="Example employee")
        evaluation = SimpleNamespace(evaluator_id=8, employee=employee, employee_id=2, reviewer_id=7)
        need = SimpleNamespace(
            pk=3, status=TrainingNeed.Status.PENDING, reviewed_by_id=None,
            training=SimpleNamespace(catalog_title="Machine safety"),
            evaluation_item=SimpleNamespace(evaluation=evaluation, evaluation_id=4),
        )
        assignable = Mock()
        assignable.filter.return_value.exists.return_value = False
        with (
            patch.object(services, "visible_training_needs"),
            patch.object(views, "get_object_or_404", return_value=need),
            patch.object(views, "assignable_employees", return_value=assignable),
            patch.object(views, "render", side_effect=self.render_offline),
            patch.object(services, "review_training_need") as review,
        ):
            response = views.training_need_detail(request, need.pk)
            review.assert_not_called()
            return response

    def test_configuration_tabs_and_titles_follow_current_language(self):
        for language, index in (("en", 0), ("hi", 1), ("en", 0)):
            with self.subTest(language=language), override(language):
                self.assertEqual(list(views.CONFIG_SECTIONS), list(self.sections))
                html = self.configuration_response("role-targets").content.decode()
                for slug, labels in self.sections.items():
                    url = reverse("organization:performance-configuration-section", args=[slug])
                    active = ' aria-current="page"' if slug == "role-targets" else ""
                    self.assertIn(f'href="{url}"{active}>{labels[index]}</a>', html)
                self.assertIn(f'id="configuration-list-heading">{self.sections["role-targets"][index]}</h2>', html)
                edit_html = self.configuration_response("rating-scales", edit=True).content.decode()
                self.assertIn(f'class="muted">{self.sections["rating-scales"][index]}</p>', edit_html)

    def test_reject_only_reviewer_sees_localized_choice_and_cannot_approve(self):
        for language, label in (("en", "Reject"), ("hi", "अस्वीकृत करें")):
            with self.subTest(language=language), override(language):
                html = self.review_response().content.decode()
                self.assertIn(f'<option value="reject">{label}</option>', html)
                self.assertNotIn('value="approve"', html)
                self.assertNotIn('name="due_date"', html)
                invalid = self.review_response(data={"action": "approve", "remarks": "Unauthorized"})
                self.assertEqual(invalid.status_code, 200)
                self.assertIn('class="errorlist"', invalid.content.decode())
