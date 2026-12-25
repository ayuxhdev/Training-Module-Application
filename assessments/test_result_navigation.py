from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse
from django.utils.translation import gettext, override

from assessments.models import Assessment, AssessmentAttempt
from assessments.views import _result_navigation_context
from training.models import TrainingAssignment


def _make_attempt(passed=True, status="SUBMITTED", is_required=True, kind="QUIZ", module_id=1, is_revised_final=False):
    assessment = SimpleNamespace(
        pk=301,
        title="Setup Quiz",
        kind=kind,
        module_id=module_id,
        is_required=is_required,
        is_revised_final=is_revised_final,
    )
    return SimpleNamespace(
        pk=901,
        attempt_number=1,
        status=status,
        get_status_display="Submitted" if status == "SUBMITTED" else "Pending evaluation",
        passed=passed,
        score_points=10 if passed else 4,
        maximum_points=10,
        pass_percentage_snapshot=100,
        submitted_at=datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc),
        finalization_reason=None,
        assignment_id=42,
        assessment_id=301,
        assessment=assessment,
        answers=SimpleNamespace(all=lambda: []),
    )


class PostQuizResultNavigationTests(SimpleTestCase):
    databases = set()

    def setUp(self):
        super().setUp()
        self.request = RequestFactory().get("/attempts/901/")
        self.request.user = AnonymousUser()
        self.next_lesson = SimpleNamespace(pk=201, title="Emergency Stops")
        self.final_exam = SimpleNamespace(pk=401, title="Final Exam", kind=Assessment.Kind.FINAL, is_required=True)

    def _render_result(self, attempt, **nav_overrides):
        context = {
            "request": self.request,
            "user": self.request.user,
            "attempt": attempt,
            "assessment_state": {
                "passed": bool(attempt.passed),
                "ongoing": None,
                "pending": None,
                "can_start": not attempt.passed,
                "can_resume": False,
                "attempts_remaining": 0 if nav_overrides.get("attempts_exhausted") else 2,
                "unavailable_reason": None,
            },
            "next_quiz": None,
            "next_lesson": None,
            "next_lesson_locked_reason": None,
            "next_final_assessment": None,
            "next_final_locked_reason": None,
            "show_retry_form": False,
            "show_review_retry_link": False,
            "attempts_exhausted": False,
        }
        context.update(nav_overrides)
        return render_to_string("assessments/result.html", context, request=self.request)

    def test_passed_quiz_offers_continue_to_next_module_as_primary(self):
        html = self._render_result(_make_attempt(passed=True), next_lesson=self.next_lesson)
        self.assertIn(f'class="btn btn-primary" href="{reverse("training:assignment-detail", args=[42])}?lesson=201">Continue to next module</a>', html)
        self.assertNotIn("Try again", html)
        self.assertIn("View attempts and next steps", html)
        self.assertIn("Back to assignment", html)

    def test_passed_last_module_quiz_offers_final_assessment(self):
        html = self._render_result(_make_attempt(passed=True), next_final_assessment=self.final_exam)
        final_url = reverse("assessments:learner-overview", args=[42, 401])
        self.assertIn(f'class="btn btn-primary" href="{final_url}">Take final assessment</a>', html)

    def test_failed_required_quiz_with_retries_shows_retry_and_locked_next_module(self):
        html = self._render_result(
            _make_attempt(passed=False, is_required=True),
            show_retry_form=True,
            next_lesson_locked_reason="Pass the required quizzes in earlier modules.",
        )
        start_url = reverse("assessments:attempt-start", args=[42, 301])
        self.assertIn(f'action="{start_url}"', html)
        self.assertIn('class="btn btn-primary">Try again</button>', html)
        self.assertNotIn("Continue to next module", html)
        self.assertIn("Next step locked", html)
        self.assertIn("Pass the required quizzes in earlier modules.", html)

    def test_failed_optional_quiz_offers_continue_primary_and_retry_secondary(self):
        html = self._render_result(
            _make_attempt(passed=False, is_required=False),
            next_lesson=self.next_lesson,
            show_retry_form=True,
        )
        self.assertIn('class="btn btn-primary" href="/assignments/42/?lesson=201">Continue to next module</a>', html)
        self.assertIn('class="btn btn-secondary">Try again</button>', html)

    def test_exhausted_required_quiz_hides_retry_and_continue_and_shows_notice(self):
        html = self._render_result(
            _make_attempt(passed=False, is_required=True),
            attempts_exhausted=True,
            show_retry_form=False,
            next_lesson_locked_reason="Pass the required quizzes in earlier modules.",
        )
        self.assertNotIn("Try again", html)
        self.assertNotIn("Continue to next module", html)
        self.assertIn("The attempt limit has been reached.", html)
        self.assertIn("Contact your training coordinator.", html)

    def test_pending_review_exam_shows_locked_final_without_bypass(self):
        attempt = _make_attempt(passed=None, status="PENDING_REVIEW", is_required=True, kind="FINAL", module_id=None, is_revised_final=True)
        html = render_to_string(
            "assessments/exam_result.html",
            {
                "request": self.request,
                "user": self.request.user,
                "attempt": attempt,
                "exam_heading": "Final Safety Exam",
                "exam_language": "en",
                "passing_requirements_label": "100% objective accuracy",
                "assessment_state": {"passed": False, "ongoing": None, "pending": attempt, "can_start": False, "can_resume": False, "attempts_remaining": 1},
                "next_quiz": None,
                "next_lesson": None,
                "next_lesson_locked_reason": None,
                "next_final_assessment": None,
                "next_final_locked_reason": None,
                "show_retry_form": False,
                "show_review_retry_link": False,
                "attempts_exhausted": False,
            },
            request=self.request,
        )
        self.assertNotIn("Try again", html)
        self.assertNotIn("Continue to next module", html)
        self.assertIn("View attempts and next steps", html)

    def test_hindi_result_actions_render_compiled_translations(self):
        with override("hi"):
            html = self._render_result(
                _make_attempt(passed=False, is_required=True),
                attempts_exhausted=True,
                next_lesson_locked_reason="Pass the required quizzes in earlier modules.",
            )
            self.assertIn("अगला चरण बंद", html)
            self.assertIn("अपने प्रशिक्षण समन्वयक से संपर्क करें।", html)
            self.assertIn(gettext("The attempt limit has been reached."), html)

    def test_result_navigation_context_skips_empty_modules_and_respects_locks(self):
        assignment = SimpleNamespace(pk=42, training_version_id=5, status=TrainingAssignment.Status.IN_PROGRESS)
        quiz = SimpleNamespace(pk=301, kind=Assessment.Kind.QUIZ, module_id=1, is_required=True, is_revised_final=False)
        sibling_opt = SimpleNamespace(pk=302, kind=Assessment.Kind.QUIZ, module_id=1, is_required=False)
        sibling_req = SimpleNamespace(pk=303, kind=Assessment.Kind.QUIZ, module_id=1, is_required=True)
        mod1 = SimpleNamespace(pk=1, position=1, lessons=SimpleNamespace(all=lambda: []))
        mod2_empty = SimpleNamespace(pk=2, position=2, lessons=SimpleNamespace(all=lambda: []))
        first_l3 = SimpleNamespace(pk=3010, title="L3")
        mod3 = SimpleNamespace(pk=3, position=3, lessons=SimpleNamespace(all=lambda: [first_l3]))

        class _FakeProgression:
            def assessment_reason(self, item):
                return None

            def lesson_reason(self, lesson, progress):
                return "Pass the required quizzes in earlier modules." if lesson.pk == 3010 else None

        with (
            patch("assessments.views.ModuleProgression.for_assignment", return_value=_FakeProgression()),
            patch("assessments.views._assessment_state", return_value={
                "passed": False, "ongoing": None, "pending": None,
                "can_start": True, "can_resume": False, "attempts_remaining": 2,
                "unavailable_reason": None,
            }),
            patch("assessments.qualification.qualifying_attempts") as mock_qual,
            patch("assessments.views.AssessmentAttempt.objects.filter", return_value=[]),
            patch("assessments.views.Assessment.objects.filter") as mock_assessments,
            patch("assessments.views.Module.objects.filter") as mock_modules,
            patch("assessments.views.LessonProgress.objects.filter", return_value=[]),
        ):
            mock_qual.return_value.values_list.return_value = []
            mock_assessments.return_value.order_by.return_value = [quiz, sibling_opt, sibling_req]
            mock_modules.return_value.order_by.return_value.prefetch_related.return_value = [mod1, mod2_empty, mod3]
            nav = _result_navigation_context(assignment, quiz)

        self.assertEqual(nav["next_quiz"].pk, 303)  # Prefers required sibling quiz over optional.
        self.assertIsNone(nav["next_lesson"])  # Module 3 is locked!
        self.assertEqual(nav["next_lesson_locked_reason"], "Pass the required quizzes in earlier modules.")
        self.assertTrue(nav["show_retry_form"])
        self.assertFalse(nav["attempts_exhausted"])
