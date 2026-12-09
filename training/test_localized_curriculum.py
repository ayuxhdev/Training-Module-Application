from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.language_preferences import stored_language
from assessments.exam_services import ExamConflict, attempt_payload, start_attempt
from assessments.models import Assessment, AssessmentQuestion
from config.model_test_utils import CurriculumTestCase
from training.localization import approved_hindi_content, review_translation, save_translation, translation_source
from training.models import Lesson, LessonProgress, Module, TrainingAssignment, TrainingVersion


class BilingualCurriculumTests(CurriculumTestCase):
    def setUp(self):
        self.author = get_user_model().objects.create_user(username="synthetic-translation-author", is_superuser=True)
        self.draft = self.new_version()
        self.course_module = Module.objects.create(training_version=self.draft, title="Safety", position=1)
        self.lesson = Lesson.objects.create(
            module=self.course_module, title="Reading", position=1, content_type="TEXT", body="Read the instructions.",
        )
        self.exam = Assessment.objects.create(
            training_version=self.draft, kind="FINAL", title="Review", time_limit_minutes=15, pass_percentage=100,
            shuffle_questions=True, shuffle_options=True,
        )
        self.item = AssessmentQuestion.objects.create(
            assessment=self.exam, question_revision=self.revision, position=1,
        )

    def translation_values(self):
        rows, digest = translation_source(self.draft)
        return {row.key: f"हिन्दी {row.key}" if row.source else "" for row in rows}, digest

    def publish(self):
        self.draft.status = TrainingVersion.Status.PUBLISHED
        self.draft.published_at = timezone.now()
        self.draft.published_by = self.author
        self.draft.save()

    def assign(self):
        assignment = TrainingAssignment.objects.create(
            employee=self.employee, training_version=self.draft, assigned_by=self.author,
            department_at_assignment=self.department, job_role_at_assignment=self.role,
        )
        now = timezone.now()
        LessonProgress.objects.create(
            assignment=assignment, lesson=self.lesson, started_at=now, last_accessed_at=now, completed_at=now,
        )
        return assignment

    def test_stale_approved_translation_cannot_be_published(self):
        content, digest = self.translation_values()
        translation = save_translation(self.author, self.draft.pk, content=content, expected_revision=0, expected_source_digest=digest)
        review_translation(self.author, self.draft.pk, expected_revision=translation.revision)
        self.course_module.title = "Changed English source"
        self.course_module.save()
        with self.assertRaisesMessage(ValidationError, "Hindi approval is stale"):
            self.publish()
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, TrainingVersion.Status.DRAFT)

    def test_hindi_attempt_remains_pinned_when_a_client_requests_english(self):
        content, digest = self.translation_values()
        translation = save_translation(self.author, self.draft.pk, content=content, expected_revision=0, expected_source_digest=digest)
        review_translation(self.author, self.draft.pk, expected_revision=translation.revision)
        self.publish()
        assignment = self.assign()
        attempt, created = start_attempt(self.employee_user, assignment.pk, self.exam.pk, content_language="hi")
        resumed, created_again = start_attempt(self.employee_user, assignment.pk, self.exam.pk, content_language="en")
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(attempt.pk, resumed.pk)
        self.assertEqual(attempt.deadline_at, resumed.deadline_at)
        payload = attempt_payload(resumed)
        self.assertEqual(payload["content_language"], "hi")
        self.assertEqual(payload["questions"][0]["prompt"], content[f"question.{self.item.pk}.prompt"])
        self.assertEqual(set(payload["questions"][0]["options"][0]), {"id", "text", "position"})
        self.assertTrue(approved_hindi_content(self.draft))
        with self.assertRaises(ValidationError):
            translation.save()

    def test_unapproved_hindi_does_not_consume_an_attempt(self):
        content, digest = self.translation_values()
        with self.assertRaises(PermissionDenied):
            save_translation(self.employee_user, self.draft.pk, content=content, expected_revision=0, expected_source_digest=digest)
        incomplete = save_translation(self.author, self.draft.pk, content={}, expected_revision=0, expected_source_digest=digest)
        with self.assertRaises(ValidationError):
            review_translation(self.author, self.draft.pk, expected_revision=incomplete.revision)
        self.publish()
        assignment = self.assign()
        with self.assertRaises(ExamConflict):
            start_attempt(self.employee_user, assignment.pk, self.exam.pk, content_language="hi")
        self.assertFalse(assignment.attempts.exists())

    def test_hindi_learning_projection_is_scoped_and_keeps_stable_ids(self):
        content, digest = self.translation_values()
        translation = save_translation(self.author, self.draft.pk, content=content, expected_revision=0, expected_source_digest=digest)
        review_translation(self.author, self.draft.pk, expected_revision=translation.revision)
        self.publish()
        assignment = self.assign()
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(self.employee_user).access_token}")
        response = client.get(reverse("api:v1:assignment-detail", args=[assignment.pk]), HTTP_ACCEPT_LANGUAGE="hi")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["content_language"], "hi")
        self.assertEqual(response.data["training_title"], content["version.title"])
        lesson = response.data["modules"][0]["lessons"][0]
        self.assertEqual(lesson["id"], self.lesson.pk)
        self.assertEqual(lesson["title"], content[f"lesson.{self.lesson.pk}.title"])

    def test_language_preference_rejects_another_user_and_external_return_url(self):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(self.employee_user).access_token}")
        url = reverse("api:v1:language-preference")
        invalid = client.put(url, {"language": "hi", "user_id": self.author.pk}, format="json")
        self.assertEqual(invalid.status_code, 400)
        self.assertIsNone(stored_language(self.author))
        self.assertEqual(client.put(url, {"language": "hi"}, format="json").status_code, 200)
        self.assertEqual(stored_language(self.employee_user), "hi")
        web = Client()
        web.force_login(self.employee_user)
        response = web.post(reverse("accounts:language"), {"language": "en", "next": "https://invalid.example/"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/")
        self.assertEqual(stored_language(self.employee_user), "en")
