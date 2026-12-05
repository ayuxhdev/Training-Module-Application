from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse
from django.utils.translation import override

from training.templatetags.training_i18n import training_text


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
