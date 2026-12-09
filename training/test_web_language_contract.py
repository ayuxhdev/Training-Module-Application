from unittest.mock import patch

from django.template import Context, Template
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse
from django.utils.translation import override

from training.templatetags.training_i18n import LITERAL_TRANSLATE_MESSAGES, training_text


class WebsiteLanguageTests(SimpleTestCase):
    def test_hindi_preference_control_preserves_return_path(self):
        request = RequestFactory().get("/assignments/7/", {"lesson": 3})
        with override("hi"):
            html = render_to_string("components/language_control.html", {"request": request})
        self.assertIn(reverse("accounts:language"), html)
        self.assertIn('name="next" value="/assignments/7/?lesson=3"', html)
        self.assertIn('value="hi" selected', html)
        self.assertIn("भाषा", html)

    def test_learner_content_tag_never_emits_private_grading_text(self):
        approved = {"lesson.7.title": "Approved title", "question.8.evaluation_criteria": "Private translated rubric"}
        self.assertEqual(training_text(approved, "lesson", 7, "title", "Original title"), "Approved title")
        self.assertEqual(training_text(None, "lesson", 7, "title", "Original title"), "Original title")
        self.assertEqual(training_text(approved, "question", 8, "evaluation_criteria", "Private source rubric"), "")

    def test_selected_lesson_uses_the_approved_module_title_in_both_locations(self):
        module = {"pk": 4, "title": "Original module"}
        lesson = {
            "pk": 7, "module_id": 4, "module": module, "position": 1, "title": "Original lesson",
            "content_type": "VIDEO", "video_file": "synthetic.mp4", "video_duration_seconds": 12,
        }
        with override("hi"):
            html = render_to_string("training/assignment_detail.html", {
                "assignment": {"pk": 3, "training_version": {"uses_digital_delivery": True}},
                "learning_translation": {"module.4.title": "Approved module", "lesson.7.title": "Approved lesson"},
                "can_learn": True,
                "can_record_progress": True,
                "module_items": [{"module": module, "lessons": [{"lesson": lesson}]}],
                "selected_lesson": lesson,
                "selected_progress": {},
            })

        self.assertEqual(html.count("Approved module"), 3)
        self.assertNotIn("Original module", html)
        self.assertIn(reverse("training:video-session-start", args=[3, 7]), html)

    def test_certificate_claim_action_is_offered_only_when_ready(self):
        claim_url = reverse("certifications:certificate-claim", args=[3])
        with override("en"):
            for status in ("pending_configuration", "ready"):
                with self.subTest(status=status):
                    html = render_to_string("training/assignment_detail.html", {
                        "assignment": {"pk": 3, "training_version": {}},
                        "certificate_availability": {"status": status},
                    })
                    if status == "ready":
                        self.assertIn(f'action="{claim_url}"', html)
                    else:
                        self.assertNotIn(claim_url, html)
                        self.assertIn("waiting for an authorized signature", html)

    def test_percent_strings_translate_in_standalone_templates_under_hindi(self):
        from django.utils import timezone as dj_timezone

        with override("hi"):
            summary_html = render_to_string(
                "reports/components/assignment_summary.html",
                {"metrics": {"total": 1, "completion_percent": 50, "assigned": 0, "in_progress": 0, "completed": 1, "overdue": 0}},
            )
            dept_html = render_to_string(
                "reports/components/department_summary_table.html",
                {
                    "department_summaries": [{
                        "department_name": "Operations",
                        "department_code": "OPS",
                        "is_active": True,
                        "active_employee_count": 1,
                        "total": 1,
                        "assigned": 0,
                        "in_progress": 0,
                        "completed": 1,
                        "cancelled": 0,
                        "overdue": 0,
                        "completion_percent": 100,
                    }],
                    "can_export_summary": False,
                },
            )
            overview_html = render_to_string(
                "assessments/learner_overview.html",
                {
                    "assignment": {"pk": 1, "training_version": {"training": {"catalog_title": "Safety"}}},
                    "assessment": {"pk": 1, "get_kind_display": "Final assessment", "is_revised_final": True, "attempt_limit": 3, "time_limit_minutes": 10},
                    "assessment_heading": "Exam",
                    "attempts": [],
                    "attempts_remaining": 3,
                    "passed": False,
                    "pending": False,
                    "ongoing": False,
                    "can_start": False,
                },
            )
            result_html = render_to_string(
                "assessments/exam_result.html",
                {
                    "attempt": {
                        "pk": 1,
                        "assignment_id": 1,
                        "assessment_id": 1,
                        "attempt_number": 1,
                        "status": "SUBMITTED",
                        "passed": True,
                        "score_points": "10.00",
                        "maximum_points": "10.00",
                        "submitted_at": dj_timezone.now(),
                    },
                    "exam_heading": "Exam",
                },
            )

        self.assertIn("<dt>पूर्णता (%)</dt>", summary_html)
        self.assertNotIn("Completion (%)", summary_html)
        self.assertIn('<th scope="col">पूर्णता (%)</th>', dept_html)
        self.assertNotIn("Completion (%)", dept_html)
        self.assertIn("वस्तुनिष्ठ प्रश्नों में 100% शुद्धता", overview_html)
        self.assertIn("वस्तुनिष्ठ प्रश्नों में 100% शुद्धता और वर्णनात्मक प्रश्नों में आवश्यक अंक", result_html)
        self.assertIn("Completion (%)", LITERAL_TRANSLATE_MESSAGES)
        with patch("training.templatetags.training_i18n.gettext", return_value="<script>unsafe & 100%</script>"):
            escaped = Template("{% load training_i18n %}{% literal_translate 'Completion (%)' %}").render(Context({}))
        self.assertEqual(escaped, "&lt;script&gt;unsafe &amp; 100%&lt;/script&gt;")
