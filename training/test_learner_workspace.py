from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse
from django.utils.translation import gettext, override

from assessments.models import Assessment, AssessmentAttempt
from training.views import TrainingAssignmentDetailView


def _make_assignment(status="IN_PROGRESS"):
    training = SimpleNamespace(catalog_title="Injection Moulding Safety")
    version = SimpleNamespace(
        pk=5,
        training=training,
        title="Safety v2",
        version_number=2,
        status="PUBLISHED",
        uses_digital_delivery=True,
        uses_physical_delivery=False,
        uses_premium_certificate=False,
        feedback_questions=SimpleNamespace(exists=lambda: False),
        assessments=SimpleNamespace(all=lambda: []),
    )
    return SimpleNamespace(
        pk=42,
        status=status,
        get_status_display="In progress" if status == "IN_PROGRESS" else "Completed",
        is_overdue=False,
        training_version=version,
        training_version_id=5,
        due_at=None,
        started_at=datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc),
        completed_at=None,
        cancelled_at=None,
        assigned_at=datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc),
        assigned_by=None,
        get_source_display="Manual assignment",
        role_requirement=None,
        certificate=None,
        employee=SimpleNamespace(
            user=None,
            is_active=True,
            display_name="Asha Patel",
        ),
        department_at_assignment=SimpleNamespace(name="Production"),
        job_role_at_assignment=SimpleNamespace(name="Operator"),
    )


def _make_lesson(pk, module, position, title, content_type="VIDEO", is_required=True):
    return SimpleNamespace(
        pk=pk,
        module=module,
        module_id=module.pk,
        position=position,
        title=title,
        body="Read the safety instructions carefully.",
        content_type=content_type,
        get_content_type_display="Video" if content_type == "VIDEO" else "Text",
        is_required=is_required,
        minimum_watch_percent=95,
        playback_duration_seconds=120,
        video_file="synthetic.mp4" if content_type == "VIDEO" else None,
    )


def _make_assessment(pk, kind, title, module_id=None, is_required=True):
    return SimpleNamespace(
        pk=pk,
        kind=kind,
        get_kind_display="Module quiz" if kind == Assessment.Kind.QUIZ else "Final assessment",
        title=title,
        module_id=module_id,
        is_required=is_required,
        is_revised_final=False,
    )


class LearnerWorkspaceTemplateTests(SimpleTestCase):
    databases = set()

    def setUp(self):
        super().setUp()
        self.factory = RequestFactory()
        self.request = self.factory.get("/assignments/42/")
        self.request.user = AnonymousUser()
        self.assignment = _make_assignment()
        self.mod1 = SimpleNamespace(pk=1, position=1, title="Machine Setup")
        self.mod2 = SimpleNamespace(pk=2, position=2, title="Safe Operation")
        self.l1 = _make_lesson(101, self.mod1, 1, "Pre-start checks", content_type="VIDEO", is_required=True)
        self.l2 = _make_lesson(102, self.mod1, 2, "Optional tips", content_type="TEXT", is_required=False)
        self.l3 = _make_lesson(201, self.mod2, 1, "Emergency stops", content_type="VIDEO", is_required=True)
        self.q1 = _make_assessment(301, Assessment.Kind.QUIZ, "Setup Quiz", module_id=1, is_required=True)
        self.final_exam = _make_assessment(401, Assessment.Kind.FINAL, "Safety Final", module_id=None, is_required=True)

    def _base_context(self, **overrides):
        quiz_item = {
            "assessment": self.q1,
            "blocking_reason": None,
            "passed": False,
            "in_progress": False,
            "pending_review": False,
        }
        final_item = {
            "assessment": self.final_exam,
            "blocking_reason": "Complete required lessons first.",
            "passed": False,
            "in_progress": False,
            "pending_review": False,
        }
        context = {
            "request": self.request,
            "user": self.request.user,
            "assignment": self.assignment,
            "can_learn": True,
            "can_record_progress": True,
            "can_replay_video": False,
            "selected_lesson": self.l2,
            "selected_progress": SimpleNamespace(completed_at=None, last_position_seconds=0, progress_percent=0, display_percent=0),
            "previous_lesson": self.l1,
            "next_lesson": None,
            "current_module_quiz": quiz_item,
            "next_module_lesson": self.l3,
            "next_final_assessment": None,
            "final_assessments": [final_item],
            "completed_lessons_count": 1,
            "total_lessons_count": 3,
            "module_items": [
                {
                    "module": self.mod1,
                    "lessons": [
                        {"lesson": self.l1, "progress": SimpleNamespace(completed_at=datetime(2026, 12, 1, tzinfo=timezone.utc)), "blocking_reason": None},
                        {"lesson": self.l2, "progress": SimpleNamespace(completed_at=None), "blocking_reason": None},
                    ],
                    "quizzes": [quiz_item],
                    "completed_count": 1,
                    "total_count": 2,
                    "blocking_reason": None,
                },
                {
                    "module": self.mod2,
                    "lessons": [
                        {"lesson": self.l3, "progress": None, "blocking_reason": "Pass the required quizzes in earlier modules."},
                    ],
                    "quizzes": [],
                    "completed_count": 0,
                    "total_count": 1,
                    "blocking_reason": "Pass the required quizzes in earlier modules.",
                },
            ],
        }
        context.update(overrides)
        return context

    def test_lesson_precedes_right_sidebar_and_quizzes_are_grouped_in_module(self):
        html = render_to_string("training/assignment_detail.html", self._base_context(), request=self.request)

        lesson_pos = html.index('class="learning-lesson-column"')
        sidebar_pos = html.index('class="learning-curriculum"')
        self.assertLess(lesson_pos, sidebar_pos)

        # Module 1 quiz renders inside module 1 after its lessons and before module 2.
        mod1_pos = html.index('id="curriculum-module-1"')
        l2_pos = html.index("Optional tips", mod1_pos)
        quiz_pos = html.index("Setup Quiz", mod1_pos)
        mod2_pos = html.index('id="curriculum-module-2"')
        self.assertLess(l2_pos, quiz_pos)
        self.assertLess(quiz_pos, mod2_pos)

        # Unlocked quiz and locked final exam keep "View assessment" overview links
        # (learner_overview enforces prerequisites server-side), while locked title stays non-link.
        quiz_url = reverse("assessments:learner-overview", args=[42, 301])
        final_url = reverse("assessments:learner-overview", args=[42, 401])
        self.assertIn(f'href="{quiz_url}"', html)
        self.assertIn(f'href="{final_url}"', html)
        self.assertIn("View assessment", html)
        self.assertIn('class="learning-quiz-item is-locked"', html)
        self.assertIn("Complete required lessons first.", html)
        self.assertNotIn("Take final assessment", html)

        # Distinct state classes and badges are present.
        self.assertIn("is-completed", html)
        self.assertIn("is-active", html)
        self.assertIn("is-locked", html)
        self.assertIn('aria-current="page"', html)
        self.assertIn("Required", html)
        self.assertIn("Optional", html)
        self.assertIn("Active", html)
        self.assertIn("Ready", html)

        # Redundant learner overview wall and detached Assessments panel are replaced;
        # pinned version title stays inside Assignment details without internal version numbers.
        self.assertNotIn('id="assignment-overview-heading"', html)
        self.assertNotIn('id="assignment-assessments-heading"', html)
        self.assertIn('class="assignment-meta-disclosure"', html)
        self.assertIn("Safety v2", html)
        self.assertNotIn("Version 2", html)

    def test_contextual_navigation_actions_for_mid_and_end_of_module(self):
        html = render_to_string("training/assignment_detail.html", self._base_context(), request=self.request)
        self.assertIn("Previous lesson", html)
        self.assertIn("?lesson=101", html)
        self.assertIn("Take quiz", html)
        self.assertIn(reverse("assessments:learner-overview", args=[42, 301]), html)
        self.assertIn("Continue to next module", html)
        self.assertIn("?lesson=201", html)

        # Locked quiz and no unlocked next module must never expose bypass links.
        locked_quiz = {
            "assessment": self.q1,
            "blocking_reason": "Complete required lessons first.",
            "passed": False,
            "in_progress": False,
            "pending_review": False,
        }
        locked_html = render_to_string(
            "training/assignment_detail.html",
            self._base_context(
                current_module_quiz=locked_quiz,
                next_module_lesson=None,
                module_items=[{
                    "module": self.mod1,
                    "lessons": [
                        {"lesson": self.l1, "progress": None, "blocking_reason": None},
                        {"lesson": self.l2, "progress": None, "blocking_reason": None},
                    ],
                    "quizzes": [locked_quiz],
                    "completed_count": 0,
                    "total_count": 2,
                    "blocking_reason": None,
                }],
            ),
            request=self.request,
        )
        # Locked quiz and no unlocked next module must not expose contextual bypass actions.
        self.assertIn("Quiz locked", locked_html)
        footer_start = locked_html.index('class="lesson-steps"')
        footer_end = locked_html.index("</nav>", footer_start)
        footer_html = locked_html[footer_start:footer_end]
        self.assertNotIn(reverse("assessments:learner-overview", args=[42, 301]), footer_html)
        self.assertNotIn("Take quiz", footer_html)
        self.assertNotIn("Continue to next module", footer_html)

    def test_non_learner_view_keeps_overview_and_detached_assessments_panel(self):
        assignment = _make_assignment()
        assignment.employee.user = self.request.user
        html = render_to_string(
            "training/assignment_detail.html",
            {
                "request": self.request,
                "user": self.request.user,
                "assignment": assignment,
                "can_learn": False,
                "assessment_items": [{"assessment": self.final_exam, "blocking_reason": None}],
            },
            request=self.request,
        )
        self.assertIn('id="assignment-overview-heading"', html)
        self.assertIn('id="assignment-assessments-heading"', html)
        self.assertNotIn('class="learning-workspace"', html)

    def test_hindi_labels_render_for_existing_translated_terms(self):
        with override("hi"):
            self.q1.get_kind_display = gettext("Module quiz")
            self.final_exam.get_kind_display = gettext("Final assessment")
            html = render_to_string("training/assignment_detail.html", self._base_context(), request=self.request)
            self.assertIn(gettext("Previous lesson"), html)
            self.assertIn(gettext("Locked"), html)
            self.assertIn(gettext("Completed"), html)
            self.assertIn(gettext("Required"), html)
            self.assertIn(gettext("Optional"), html)
            self.assertIn(gettext("Active"), html)
            self.assertIn(gettext("Ready"), html)
            self.assertIn(gettext("Module quiz"), html)
            self.assertIn(gettext("Final assessment"), html)
            self.assertIn(gettext("Assignment details"), html)
            # Newly compiled Hindi catalog strings
            self.assertIn("पाठ्यक्रम मॉड्यूल", html)
            self.assertIn("पाठ्यक्रम कार्यक्षेत्र", html)
            self.assertIn("पाठ्यक्रम नेविगेशन", html)
            self.assertIn("क्विज़ दें", html)
            self.assertIn("अगले मॉड्यूल पर जाएँ", html)

    def test_single_primary_action_hierarchy_for_passed_and_optional_quizzes(self):
        passed_quiz = {
            "assessment": self.q1,
            "blocking_reason": None,
            "passed": True,
            "in_progress": False,
            "pending_review": False,
        }
        passed_html = render_to_string(
            "training/assignment_detail.html",
            self._base_context(current_module_quiz=passed_quiz),
            request=self.request,
        )
        self.assertIn('class="btn btn-secondary" href="/assignments/42/assessments/301/">Review quiz</a>', passed_html)
        self.assertIn('class="btn btn-primary" href="/assignments/42/?lesson=201">Continue to next module</a>', passed_html)

        optional_quiz = _make_assessment(302, Assessment.Kind.QUIZ, "Optional Quiz", module_id=1, is_required=False)
        optional_html = render_to_string(
            "training/assignment_detail.html",
            self._base_context(
                current_module_quiz={
                    "assessment": optional_quiz,
                    "blocking_reason": None,
                    "passed": False,
                    "in_progress": False,
                    "pending_review": False,
                },
            ),
            request=self.request,
        )
        self.assertIn('class="btn btn-secondary" href="/assignments/42/assessments/302/">Take quiz</a>', optional_html)
        self.assertIn('class="btn btn-primary" href="/assignments/42/?lesson=201">Continue to next module</a>', optional_html)

    def test_view_context_computes_grouped_quizzes_and_respects_locks(self):
        mod1 = SimpleNamespace(pk=1, position=1, title="Module 1")
        mod2 = SimpleNamespace(pk=2, position=2, title="Module 2")
        l1 = _make_lesson(10, mod1, 1, "Lesson 1")
        l2 = _make_lesson(11, mod1, 2, "Lesson 2")
        l3 = _make_lesson(20, mod2, 1, "Lesson 3")
        mod1.lessons = SimpleNamespace(all=lambda: [l1, l2])
        mod2.lessons = SimpleNamespace(all=lambda: [l3])
        optional_quiz = _make_assessment(29, Assessment.Kind.QUIZ, "Optional 1", module_id=1, is_required=False)
        quiz = _make_assessment(30, Assessment.Kind.QUIZ, "Quiz 1", module_id=1, is_required=True)
        final_exam = _make_assessment(40, Assessment.Kind.FINAL, "Final", module_id=None)

        assignment = _make_assignment()
        assignment.training_version.assessments = SimpleNamespace(
            all=lambda: SimpleNamespace(order_by=lambda *args: [optional_quiz, quiz, final_exam])
        )
        prog_l1 = SimpleNamespace(lesson_id=10, lesson=l1, completed_at=datetime(2026, 12, 1, tzinfo=timezone.utc))

        class _FakeProgression:
            def lesson_reason(self, lesson, progress):
                return "Pass the required quizzes in earlier modules." if lesson.pk == 20 else None

            def assessment_reason(self, assessment):
                return "Pass the required quizzes in earlier modules." if assessment.pk == 40 else None

            def module_reason(self, module_id):
                return "Pass the required quizzes in earlier modules." if module_id == 2 else None

        assignment.employee.user_id = 99
        view = TrainingAssignmentDetailView()
        view.object = assignment
        view.request = self.factory.get("/assignments/42/", {"lesson": "11"})
        view.request.user = SimpleNamespace(pk=99, is_authenticated=True, is_active=True)

        with (
            patch("training.views.DetailView.get_context_data", return_value={"assignment": assignment}),
            patch("training.views.Module.objects.filter") as mock_modules,
            patch("training.views.LessonProgress.objects.filter") as mock_progress,
            patch("training.views.load_video_durations"),
            patch("training.views.ModuleProgression.for_assignment", return_value=_FakeProgression()),
            patch("training.views.can_replay_completed_video", return_value=False),
            patch("training.views.learner_physical_status", return_value=None),
            patch("training.localization.approved_hindi_content", return_value=None),
            patch("assessments.models.AssessmentAttempt.objects.filter") as mock_attempts,
        ):
            mock_modules.return_value.prefetch_related.return_value = [mod1, mod2]
            mock_progress.return_value.select_related.return_value = [prog_l1]
            mock_attempts.return_value.values_list.return_value = [
                (30, AssessmentAttempt.Status.IN_PROGRESS, False),
            ]
            ctx = view.get_context_data()

        self.assertEqual(ctx["selected_lesson"].pk, 11)
        self.assertEqual(ctx["previous_lesson"].pk, 10)
        self.assertIsNone(ctx["next_lesson"])
        self.assertEqual(ctx["current_module_quiz"]["assessment"].pk, 30)
        self.assertTrue(ctx["current_module_quiz"]["in_progress"])
        self.assertIsNone(ctx["next_module_lesson"])  # Module 2 is locked!
        self.assertEqual(ctx["completed_lessons_count"], 1)
        self.assertEqual(ctx["total_lessons_count"], 3)
        self.assertEqual([q["assessment"].pk for q in ctx["module_items"][0]["quizzes"]], [29, 30])
        self.assertEqual(ctx["module_items"][1]["quizzes"], [])
        self.assertEqual([f["assessment"].pk for f in ctx["final_assessments"]], [40])
