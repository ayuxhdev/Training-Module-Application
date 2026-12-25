from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import override, gettext
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from api.v1.learning_serializers import LessonLearningSerializer
from assessments.models import Assessment, AssessmentAttempt, AssessmentQuestion
from config.model_test_utils import CurriculumTestCase, save_historical_publication
from training.models import Lesson, LessonProgress, Module, TrainingAssignment, VideoAssetDuration, VideoWatchSession
from training.progression import ModuleProgression
from training.views import _video_media_operation


class ModuleProgressionOfflineTests(SimpleTestCase):
    def test_first_unmet_prerequisite_controls_successors_and_own_quiz(self):
        quiz = SimpleNamespace(kind=Assessment.Kind.QUIZ, module_id=2)
        final = SimpleNamespace(kind=Assessment.Kind.FINAL)
        for rows, expected in (
            ([(1, True, True), (2, False, False), (3, False, False)],
             "Complete the required lessons in earlier modules."),
            ([(1, False, True), (2, False, False), (3, False, False)],
             "Pass the required quizzes in earlier modules."),
        ):
            with self.subTest(rows=rows):
                progression = ModuleProgression(rows)
                self.assertIsNone(progression.module_reason(1))
                self.assertEqual(progression.module_reason(2), expected)
                self.assertEqual(progression.module_reason(3), expected)
                self.assertEqual(progression.assessment_reason(quiz), expected)
                self.assertIsNotNone(progression.assessment_reason(final))
                with override("hi"):
                    self.assertNotEqual(gettext(expected), expected)
        progression = ModuleProgression([(1, False, False), (2, True, False), (3, False, False)])
        self.assertIsNone(progression.module_reason(2))
        self.assertEqual(progression.assessment_reason(quiz),
                         "Complete the required module lessons before starting this quiz.")
        self.assertIsNotNone(progression.module_reason(3))
        finished = ModuleProgression([(1, False, False), (2, False, False)])
        self.assertIsNone(finished.assessment_reason(final))
        self.assertIsNone(finished.module_reason(2))

    def test_completed_and_physical_assignments_need_no_prerequisite_query(self):
        for status, digital in (("COMPLETED", True), ("ASSIGNED", False)):
            assignment = SimpleNamespace(
                status=status, training_version=SimpleNamespace(uses_digital_delivery=digital),
            )
            # SimpleTestCase prohibits all database queries.
            progression = ModuleProgression.for_assignment(assignment)
            self.assertIsNone(progression.module_reason(2))

    def test_locked_body_is_redacted_but_existing_completion_can_be_reviewed(self):
        lesson = Lesson(id=11, module_id=2, title="Later lesson", position=1,
                        content_type=Lesson.ContentType.TEXT, body="Protected body")
        progression = ModuleProgression([(1, False, True), (2, False, False)])
        context = {"progression": progression, "progress_by_lesson": {}, "language": "hi"}
        serializer = LessonLearningSerializer(lesson, context=context)
        self.assertTrue(serializer.get_locked(lesson))
        self.assertEqual(serializer.get_body(lesson), "")
        self.assertNotEqual(serializer.get_blocking_reason(lesson), progression.module_reason(2))
        context["progress_by_lesson"][lesson.pk] = SimpleNamespace(completed_at=timezone.now())
        self.assertFalse(serializer.get_locked(lesson))
        self.assertEqual(serializer.get_body(lesson), lesson.body)

    def test_private_media_gate_runs_before_session_lookup_or_streaming(self):
        assignment = SimpleNamespace(
            pk=1, employee=SimpleNamespace(is_active=True),
            status=TrainingAssignment.Status.IN_PROGRESS, training_version_id=1,
        )
        lesson = SimpleNamespace(pk=2, module_id=2, content_type=Lesson.ContentType.VIDEO)
        request = RequestFactory().get("/protected-video/")
        request.user = SimpleNamespace(pk=1)
        progression = ModuleProgression([(1, False, True), (2, False, False)])
        with (
            patch("training.views.get_object_or_404", side_effect=[assignment, lesson]) as lookup,
            patch("training.views.ModuleProgression.for_assignment", return_value=progression),
            patch("training.views._stream_lesson_video") as stream,
            override("hi"),
        ):
            response = _video_media_operation(request, 1, 2, 3)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(lookup.call_count, 2)
        stream.assert_not_called()


class SequentialModuleProgressionTests(CurriculumTestCase):
    revised_publication = False

    def setUp(self):
        Group.objects.get(name="Employee").user_set.add(self.employee_user)
        self.client.force_login(self.employee_user)
        self.api = APIClient()
        self.api.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(self.employee_user).access_token}")
        version = self.new_version()
        modules = [Module.objects.create(training_version=version, title=f"Module {i}", position=i)
                   for i in range(1, 4)]
        self.first, self.second, self.third = modules
        self.readings = [
            Lesson.objects.create(module=module, title=f"Reading {i}", position=1,
                                  content_type="TEXT", body=f"Private content {i}")
            for i, module in enumerate(modules, 1)
        ]
        self.videos = [
            Lesson.objects.create(module=module, title=f"Video {i}", position=2, content_type="VIDEO",
                                  video_file="training/videos/lesson.mp4", video_duration_seconds=100,
                                  video_checksum=sha256(b"\x00\x00\x00\x18ftyp").hexdigest(),
                                  minimum_watch_percent=100)
            for i, module in enumerate(modules[:2], 1)
        ]
        self.quizzes = [
            Assessment.objects.create(training_version=version, module=module, kind="QUIZ",
                                      title=f"Quiz {i}", sequence=i, is_required=required)
            for i, (module, required) in enumerate(
                [(self.first, True), (self.first, True), (self.first, False), (self.third, True)], 1)
        ]
        self.final = Assessment.objects.create(
            training_version=version, kind="FINAL", title="Final",
            pass_percentage=100 if self.revised_publication else 80,
            time_limit_minutes=30 if self.revised_publication else None,
            shuffle_questions=self.revised_publication, shuffle_options=self.revised_publication,
        )
        for assessment in [*self.quizzes, self.final]:
            AssessmentQuestion.objects.create(assessment=assessment, question_revision=self.revision,
                                              position=1, points=Decimal("2.00"))
        version.status = "PUBLISHED"
        version.published_at = self.now
        version.published_by = self.user
        if self.revised_publication:
            version.save()
            self.assertTrue(version.revised_final)
        else:
            save_historical_publication(version)
        self.assignment = TrainingAssignment.objects.create(
            employee=self.employee, training_version=version, assigned_by=self.user,
            department_at_assignment=self.department, job_role_at_assignment=self.role,
            assigned_at=self.now, started_at=self.now, status="IN_PROGRESS",
        )

    def url(self, name, *args):
        return reverse(name, args=[self.assignment.pk, *args])

    def curriculum(self):
        response = self.api.get(self.url("api:v1:assignment-detail"))
        self.assertEqual(response.status_code, 200)
        return response.data["modules"]

    def complete_video_fixture(self, video):
        return LessonProgress.objects.create(
            assignment=self.assignment, lesson=video, started_at=self.now,
            last_accessed_at=timezone.now(), completed_at=timezone.now(), watched_ranges=[[0, 100]],
        )

    def submit_quiz(self, quiz, *, correct):
        response = self.api.post(self.url("api:v1:assessment-start", quiz.pk), {}, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        attempt = response.data["id"]
        self.assertTrue(self.curriculum()[1]["locked"])
        option = self.correct_option if correct else self.wrong_option
        response = self.api.post(reverse("api:v1:assessment-submit", args=[attempt]), {
            "answers": {str(quiz.questions.get().pk): option.pk},
        }, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(AssessmentAttempt.objects.get(pk=attempt).passed, correct)

    def test_required_lessons_and_all_required_quizzes_unlock_in_order(self):
        legacy_attempt = self.start_attempt(self.quizzes[3])
        first, second, third = self.curriculum()
        self.assertFalse(first["locked"])
        self.assertTrue(second["locked"])
        self.assertTrue(third["locked"])
        self.assertEqual(second["lessons"][0]["body"], "")
        self.assertEqual(self.api.post(self.url("api:v1:assessment-start", self.quizzes[0].pk), {}).status_code, 409)
        self.assertEqual(self.api.post(self.url("api:v1:lesson-complete", self.readings[0].pk), {}).status_code, 200)
        self.assertEqual(self.api.post(self.url("api:v1:assessment-start", self.quizzes[0].pk), {}).status_code, 409)
        self.complete_video_fixture(self.videos[0])
        self.submit_quiz(self.quizzes[2], correct=False)
        self.submit_quiz(self.quizzes[0], correct=False)
        self.assertTrue(self.curriculum()[1]["locked"])
        self.submit_quiz(self.quizzes[0], correct=True)
        self.assertTrue(self.curriculum()[1]["locked"])
        self.submit_quiz(self.quizzes[1], correct=True)
        self.assertFalse(self.curriculum()[1]["locked"])
        self.assertEqual(self.curriculum()[1]["lessons"][1]["playback_mode"], "tracked")
        self.assertEqual(self.api.get(self.url("api:v1:lesson-progress", self.videos[1].pk)).status_code, 200)
        self.assertFalse(self.assignment.attempts.get(assessment=self.quizzes[2]).passed)
        self.assertTrue(self.curriculum()[2]["locked"])
        self.assertEqual(self.api.post(self.url("api:v1:lesson-complete", self.readings[1].pk), {}).status_code, 200)
        self.complete_video_fixture(self.videos[1])
        self.assertFalse(self.curriculum()[2]["locked"])
        self.assertEqual(self.client.get(self.url("training:assignment-detail"), {"lesson": self.readings[2].pk}).status_code, 200)
        self.assertEqual(self.api.post(self.url("api:v1:assessment-start", self.quizzes[3].pk), {}).status_code, 409)
        self.assertEqual(self.api.post(self.url("api:v1:lesson-complete", self.readings[2].pk), {}).status_code, 200)
        response = self.api.post(self.url("api:v1:assessment-start", self.quizzes[3].pk), {})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["id"], legacy_attempt.pk)
        final_overview = self.url("assessments:learner-overview", self.final.pk)
        self.assertContains(self.client.get(final_overview), "Pass required quizzes before the final assessment.")
        states = self.api.get(self.url("api:v1:assessment-list"), HTTP_X_GN_EXAM_VERSION="1").data["assessments"]
        self.assertFalse(next(row for row in states if row["id"] == self.final.pk)["can_start"])
        response = self.api.post(reverse("api:v1:assessment-submit", args=[legacy_attempt.pk]), {
            "answers": {str(self.quizzes[3].questions.get().pk): self.correct_option.pk},
        }, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        states = self.api.get(self.url("api:v1:assessment-list"), HTTP_X_GN_EXAM_VERSION="1").data["assessments"]
        self.assertTrue(next(row for row in states if row["id"] == self.final.pk)["can_start"])

    def test_backfill_keeps_published_progress_and_verified_tail_unlocks_quiz(self):
        video = self.videos[0]
        progress = LessonProgress.objects.create(
            assignment=self.assignment, lesson=video, watched_ranges=[[0, 99.797]],
            last_position_seconds=Decimal("99.797"),
            started_at=timezone.now() - timedelta(seconds=120),
        )
        historical = LessonProgress.objects.create(
            assignment=self.assignment, lesson=self.videos[1], watched_ranges=[[0, 99.999]],
        )
        self.assertEqual(self.api.post(self.url("api:v1:lesson-complete", self.readings[0].pk), {}).status_code, 200)
        args = {"version_id": self.assignment.training_version_id, "stdout": StringIO()}
        with patch("training.video_uploads._probe_video_duration", return_value=Decimal("99.995805")) as probe:
            call_command("backfill_video_durations", **args)
            self.assertFalse(VideoAssetDuration.objects.exists())
            with self.assertRaises(CommandError):
                call_command("backfill_video_durations", **args, apply=True, expect_database="other")
            call_command("backfill_video_durations", **args, apply=True, expect_database=connection.settings_dict["NAME"])
            call_command("backfill_video_durations", **args, apply=True, expect_database=connection.settings_dict["NAME"])
            self.assertEqual(probe.call_count, 2)
        self.assertEqual(VideoAssetDuration.objects.get().duration_ms, 99995)
        progress.refresh_from_db()
        self.assertEqual(progress.watched_ranges, [[0, 99.797]])
        self.assertIsNone(progress.completed_at)
        video.refresh_from_db()
        self.assertEqual(video.video_duration_seconds, 100)
        self.assertEqual(video.playback_duration_seconds, Decimal("99.995"))
        historical.refresh_from_db()
        historical.save()
        self.assertEqual(historical.watched_ranges, [[0, 99.999]])
        self.assertIsNone(historical.completed_at)
        historical.watched_ranges = [[0, 100]]
        with self.assertRaises(ValidationError):
            historical.save()
        historical.refresh_from_db()
        self.assertEqual(historical.watched_ranges, [[0, 99.999]])
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.training_version_id, args["version_id"])
        self.assertEqual(self.assignment.training_version.status, "PUBLISHED")

        quiz = self.quizzes[0]
        overview = self.url("assessments:learner-overview", quiz.pk)
        self.assertContains(self.client.get(overview), "Complete the required module lessons")
        self.assertEqual(self.api.post(self.url("api:v1:assessment-start", quiz.pk), {}).status_code, 409)

        start_at = timezone.now() + timedelta(seconds=1)
        with patch("training.views.timezone.now", return_value=start_at):
            response = self.client.post(
                self.url("training:video-session-start", video.pk),
                {"position": 99.797}, content_type="application/json",
            )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()["playback_duration_seconds"], 99.995)
        session_id = response.json()["session_id"]
        end_url = self.url("api:v1:video-session-end", video.pk, session_id)
        with patch("training.views.timezone.now", return_value=start_at + timedelta(seconds=1)):
            response = self.api.post(end_url, {
                "position": 99.995805, "completed_normally": True, "seek": True,
            }, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(response.data["completed"])
        self.assertEqual(response.data["watched_ranges"], [[0, 99.797]])
        with patch("training.views.timezone.now", return_value=start_at + timedelta(seconds=2)):
            recovery = self.api.post(
                self.url("api:v1:video-session-start", video.pk),
                {"position": response.data["recovery_position"]}, format="json",
            )
        self.assertEqual(recovery.status_code, 201, recovery.data)
        with patch("training.views.timezone.now", return_value=start_at + timedelta(seconds=4)):
            response = self.api.post(
                self.url("api:v1:video-session-end", video.pk, recovery.data["session_id"]),
                {"position": 99.995805, "completed_normally": False}, format="json",
            )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data["completed"])
        self.assertEqual(response.data["progress_percent"], 100)
        self.assertEqual(self.client.get(self.url("training:video-progress", video.pk)).json()["watched_ranges"],
                         [[0, 99.995]])
        self.assertNotContains(self.client.get(overview), "Complete the required module lessons")
        self.assertEqual(self.api.post(self.url("api:v1:assessment-start", quiz.pk), {}).status_code, 201)

    def test_direct_urls_media_and_legacy_open_attempt_cannot_bypass_lock(self):
        text, video = self.readings[1], self.videos[1]
        response = self.client.get(self.url("training:assignment-detail"), {"lesson": text.pk})
        self.assertContains(response, "Complete the required lessons in earlier modules.", status_code=409)
        self.assertNotContains(response, text.body, status_code=409)
        self.assertEqual(self.client.post(self.url("training:text-lesson-complete", text.pk)).status_code, 409)
        self.assertEqual(self.api.post(self.url("api:v1:lesson-complete", text.pk), {}).status_code, 409)
        session = VideoWatchSession.objects.create(assignment=self.assignment, lesson=video)
        for client, prefix, progress_name, media_name in (
            (self.client, "training:", "video-progress", "video-media"),
            (self.api, "api:v1:", "lesson-progress", "video-session-media"),
        ):
            with self.subTest(prefix=prefix):
                self.assertEqual(client.get(self.url(prefix + progress_name, video.pk)).status_code, 409)
                self.assertEqual(client.get(self.url(prefix + media_name, video.pk, session.pk)).status_code, 409)
                for name, args, payload in (
                    ("video-session-start", [video.pk], {}),
                    (progress_name, [video.pk], {"session_id": session.pk, "position": 1}),
                    ("video-session-end", [video.pk, session.pk], {"position": 1}),
                ):
                    response = client.post(self.url(prefix + name, *args), payload, content_type="application/json")
                    self.assertEqual(response.status_code, 409)
        self.assertEqual(self.api.post(self.url("api:v1:assessment-start", self.quizzes[3].pk), {}).status_code, 409)
        self.assertEqual(self.client.post(self.url("assessments:attempt-start", self.quizzes[3].pk)).status_code, 409)
        # A quiz attempt created before sequential gating was introduced.
        attempt = self.start_attempt(self.quizzes[3])
        self.assertEqual(self.api.get(reverse("api:v1:assessment-attempt-detail", args=[attempt.pk])).status_code, 409)
        self.assertEqual(self.client.get(reverse("assessments:attempt-detail", args=[attempt.pk])).status_code, 409)
        self.assertEqual(self.api.post(reverse("api:v1:assessment-submit", args=[attempt.pk]), {"answers": {}}, format="json").status_code, 409)
        self.assertFalse(attempt.answers.exists())
        self.assertFalse(self.assignment.lesson_progress.exists())
        self.assertEqual(self.assignment.video_watch_sessions.count(), 1)

    def test_out_of_order_completion_replay_and_scope_are_preserved(self):
        video = self.videos[1]
        progress = self.complete_video_fixture(video)
        before = progress.completed_at
        second = self.curriculum()[1]
        self.assertTrue(second["locked"])
        self.assertTrue(second["lessons"][0]["locked"])
        self.assertFalse(second["lessons"][1]["locked"])
        self.assertEqual(second["lessons"][1]["playback_mode"], "read_only_replay")
        self.assertEqual(self.client.get(self.url("training:assignment-detail"), {"lesson": video.pk}).status_code, 200)
        for client, name in ((self.client, "training:video-replay-media"), (self.api, "api:v1:video-replay-media")):
            response = client.get(self.url(name, video.pk), HTTP_RANGE="bytes=0-3")
            self.assertEqual(response.status_code, 206)
            self.assertEqual(b"".join(response.streaming_content), b"\x00\x00\x00\x18")
        self.assertFalse(self.assignment.video_watch_sessions.exists())
        progress.refresh_from_db()
        self.assertEqual(progress.completed_at, before)
        self.assertEqual(self.api.post(self.url("api:v1:video-session-start", video.pk), {}).status_code, 409)
        self.assertEqual(self.api.get(self.url("api:v1:video-replay-media", self.videos[0].pk)).status_code, 404)
        self.api.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(self.user).access_token}")
        self.assertIn(self.api.get(self.url("api:v1:assignment-detail")).status_code, (403, 404))
        self.assertIn(self.api.get(self.url("api:v1:video-replay-media", video.pk)).status_code, (403, 404))

    def test_exhausted_required_quiz_attempts_keep_successors_and_final_locked(self):
        quiz = self.quizzes[0]
        self.assertTrue(quiz.is_required)
        self.assertEqual(self.api.post(self.url("api:v1:lesson-complete", self.readings[0].pk), {}).status_code, 200)
        self.complete_video_fixture(self.videos[0])
        # The exhausted quiz must be the only unmet prerequisite in the first module.
        self.submit_quiz(self.quizzes[1], correct=True)
        for _ in range(quiz.max_attempts):
            self.submit_quiz(quiz, correct=False)
        attempts = self.assignment.attempts.filter(assessment=quiz)
        self.assertEqual(attempts.filter(status=AssessmentAttempt.Status.SUBMITTED, passed=False).count(), quiz.max_attempts)
        self.assertEqual(self.api.post(self.url("api:v1:assessment-start", quiz.pk), {}).status_code, 409)
        self.assertEqual(self.client.post(self.url("assessments:attempt-start", quiz.pk)).status_code, 409)
        self.assertEqual(attempts.count(), quiz.max_attempts)
        states = self.api.get(self.url("api:v1:assessment-list"), HTTP_X_GN_EXAM_VERSION="1").data["assessments"]
        quiz_state = next(row for row in states if row["id"] == quiz.pk)
        final_state = next(row for row in states if row["id"] == self.final.pk)
        self.assertEqual(quiz_state["attempts_remaining"], 0)
        self.assertFalse(quiz_state["can_start"])
        self.assertEqual(quiz_state["blocking_reason"], "The attempt limit has been reached.")
        self.assertFalse(final_state["can_start"])
        self.assertEqual(final_state["blocking_reason"], "Complete required lessons before the final assessment.")
        from django.db import connection
        if not self.revised_publication or connection.vendor == "mysql":
            self.assertEqual(
                self.api.post(self.url("api:v1:assessment-start", self.final.pk), {}, HTTP_X_GN_EXAM_VERSION="1").status_code,
                409,
            )
            self.assertEqual(self.client.post(self.url("assessments:attempt-start", self.final.pk)).status_code, 409)
        _, second, third = self.curriculum()
        self.assertTrue(second["locked"])
        self.assertEqual(second["blocking_reason"], "Pass the required quizzes in earlier modules.")
        self.assertTrue(third["locked"])
        self.assertEqual(self.api.post(self.url("api:v1:lesson-complete", self.readings[1].pk), {}).status_code, 409)
        response = self.client.get(self.url("training:assignment-detail"), {"lesson": self.readings[1].pk})
        self.assertContains(response, "Pass the required quizzes in earlier modules.", status_code=409)
        self.assertNotContains(response, self.readings[1].body, status_code=409)


class RevisedSequentialModuleProgressionTests(SequentialModuleProgressionTests):
    """Run the same progression and bypass checks with a newly published digital version."""

    revised_publication = True
