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
