"""A7 API coverage for capability routing and saved responses."""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from assessments.models import Assessment, AssessmentQuestion
from config.model_test_utils import CurriculumTestCase
from organization.models import Employee
from training.models import Lesson, LessonProgress, Module, TrainingAssignment, TrainingVersion

from .test_assessments import AssessmentAPIRequests


class RevisedAssessmentAPITests(AssessmentAPIRequests, CurriculumTestCase):
    def setUp(self):
        self.exam_version = TrainingVersion.objects.create(
            training=self.training, version_number=2, title="Revised safety", created_by=self.user,
        )
        module = Module.objects.create(training_version=self.exam_version, title="Safety", position=1)
        lesson = Lesson.objects.create(
            module=module, title="Instructions", content_type=Lesson.ContentType.TEXT,
            body="Read before starting.", position=1,
        )
        self.exam = Assessment.objects.create(
            training_version=self.exam_version, kind=Assessment.Kind.FINAL, title="Revised exam",
            time_limit_minutes=20, pass_percentage=Decimal("100"),
            shuffle_questions=True, shuffle_options=True,
        )
        self.question = AssessmentQuestion.objects.create(
            assessment=self.exam, question_revision=self.revision, position=1, points=Decimal("10"),
        )
        self.exam_version.status = TrainingVersion.Status.PUBLISHED
        self.exam_version.published_by = self.user
        self.exam_version.published_at = timezone.now()
        self.exam_version.save()
        self.exam_assignment = TrainingAssignment.objects.create(
            training_version=self.exam_version, assigned_by=self.user, employee=self.employee,
            department_at_assignment=self.department, job_role_at_assignment=self.role,
        )
        now = timezone.now()
        LessonProgress.objects.create(
            assignment=self.exam_assignment, lesson=lesson, started_at=now, last_accessed_at=now,
            completed_at=now,
        )
        self.client = self.authenticated_client()

    def _start_exam(self):
        return self.client.post(
            self.start_url(self.exam, self.exam_assignment), {}, format="json",
            HTTP_X_GN_EXAM_VERSION="1",
        )

    def _save(self, attempt_id, revision, answers):
        return self.client.post(
            reverse("api:v1:assessment-save-answers", args=[attempt_id]),
            {"revision": revision, "answers": answers}, format="json", HTTP_X_GN_EXAM_VERSION="1",
        )

    def test_older_android_cannot_consume_a_revised_attempt(self):
        state = self.client.get(self.list_url(self.exam_assignment)).data["assessments"][0]
        self.assertFalse(state["can_start"])
        self.assertFalse(state["can_resume"])
        self.assertIn("Update", state["blocking_reason"])
        response = self.client.post(self.start_url(self.exam, self.exam_assignment), {}, format="json")
        self.assertEqual(response.status_code, 426)
        self.assertFalse(self.exam_assignment.attempts.exists())

    def test_revision_conflict_does_not_replace_newer_saved_choices(self):
        started = self._start_exam()
        self.assertEqual(started.status_code, 201, started.data)
        attempt_id = started.data["id"]
        question_id = str(self.question.pk)
        first = self._save(attempt_id, 0, {question_id: self.correct_option.pk})
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(first.data["response_version"], 1)
        self.assertEqual(first.data["saved_answers"], {question_id: self.correct_option.pk})

        stale = self._save(attempt_id, 0, {question_id: self.wrong_option.pk})
        self.assertEqual(stale.status_code, 409, stale.data)
        resumed = self.client.get(self.detail_url(attempt_id), HTTP_X_GN_EXAM_VERSION="1")
        self.assertEqual(resumed.data["questions"], started.data["questions"])
        self.assertEqual(resumed.data["saved_answers"], first.data["saved_answers"])
        self.assertNotIn("is_correct", str(resumed.data))
        self.assertNotIn("points_awarded", str(resumed.data))

        response = self.client.post(
            self.submit_url(attempt_id), {"revision": 1}, format="json", HTTP_X_GN_EXAM_VERSION="1",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data["passed"])
        self.assertEqual(response.data["answers"], [])

    def test_other_employee_cannot_read_save_or_submit_revised_attempt(self):
        attempt_id = self._start_exam().data["id"]
        outsider = get_user_model().objects.create_user(username="a7-unrelated-learner")
        Employee.objects.create(
            user=outsider, employee_code="A7-OTHER", display_name="Other learner",
            department=self.department, job_role=self.role, date_joined=self.now.date(),
        )
        client = self.authenticated_client(outsider)
        detail = client.get(self.detail_url(attempt_id), HTTP_X_GN_EXAM_VERSION="1")
        self.assertEqual(detail.status_code, 404)
        for url in (
            reverse("api:v1:assessment-save-answers", args=[attempt_id]), self.submit_url(attempt_id),
        ):
            response = client.post(url, {"revision": 0}, format="json", HTTP_X_GN_EXAM_VERSION="1")
            self.assertEqual(response.status_code, 404)
