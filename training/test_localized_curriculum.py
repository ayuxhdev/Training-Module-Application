from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, SimpleTestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.language_preferences import stored_language
from assessments.exam_services import ExamConflict, attempt_payload, start_attempt
from assessments.models import Assessment, AssessmentQuestion
from audit.models import AuditLog
from audit.services import AuditWriteError
from config.model_test_utils import CurriculumTestCase
from training.builder_services import clone_published_version_to_draft
from training.localization import (
    TranslationRow, _remap_cloned_content, approved_hindi_content, review_translation,
    save_translation, translation_source,
)
from training.localization_models import TrainingVersionTranslation
from training.models import Lesson, LessonProgress, Module, TrainingAssignment, TrainingVersion


class TranslationCloneMappingTests(SimpleTestCase):
    def test_remaps_owned_entities_and_preserves_pinned_option_ids(self):
        mapping = {"module": {1: 5}, "lesson": {2: 6}, "assessment": {3: 7}, "question": {4: 8}}
        keys = ["version.title", "module.1.title", "lesson.2.body", "assessment.3.instructions",
                "question.4.prompt", "option.9.text"]
        expected_keys = ["version.title", "module.5.title", "lesson.6.body", "assessment.7.instructions",
                         "question.8.prompt", "option.9.text"]
        source = [TranslationRow(key, "", key, 200) for key in keys]
        draft = [TranslationRow(key, "", source_key, 200)
                 for key, source_key in zip(expected_keys, keys, strict=True)]
        content = {key: f"Translation {index}" for index, key in enumerate(keys)}
        self.assertEqual(_remap_cloned_content(content, source, draft, mapping),
                         dict(zip(expected_keys, content.values(), strict=True)))

    def test_rejects_unmapped_references_and_different_source_text(self):
        source = [TranslationRow("module.1.title", "", "Original", 200)]
        draft = [TranslationRow("module.2.title", "", "Changed", 200)]
        content = {"module.1.title": "Translation"}
        for mapping in ({"module": {}}, {"module": {1: 2}}):
            with self.subTest(mapping=mapping), self.assertRaises(ValidationError):
                _remap_cloned_content(content, source, draft, mapping)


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

    def test_clone_remaps_current_hindi_as_unapproved_and_preserves_history(self):
        content, digest = self.translation_values()
        source_translation = save_translation(self.author, self.draft.pk, content=content,
                                              expected_revision=0, expected_source_digest=digest)
        source_translation = review_translation(
            self.author, self.draft.pk, expected_revision=source_translation.revision,
        )
        self.publish()
        assignment = self.assign()
        attempt, _ = start_attempt(self.employee_user, assignment.pk, self.exam.pk, content_language="hi")
        original_payload = attempt_payload(attempt)
        author = get_user_model().objects.create_user(username="bilingual-revision-author")
        author.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="training", codename="add_trainingversion",
        ), *Permission.objects.filter(
            content_type__app_label="assessments", codename__in=("add_assessment", "add_assessmentquestion"),
        ))

        cloned, created = clone_published_version_to_draft(author, self.draft.pk)
        self.assertTrue(created)
        copy = cloned.hindi_translation
        self.assertIsNone(copy.approved_at)
        self.assertIsNone(copy.approved_by_id)
        self.assertEqual(copy.revision, 1)
        rows, clone_digest = translation_source(cloned)
        self.assertEqual(copy.source_digest, clone_digest)
        self.assertNotEqual(clone_digest, digest)
        self.assertEqual(set(copy.content), {row.key for row in rows})
        module = cloned.modules.get()
        exam = cloned.assessments.get()
        self.assertEqual(copy.content[f"module.{module.pk}.title"], content[f"module.{self.course_module.pk}.title"])
        self.assertEqual(copy.content[f"lesson.{module.lessons.get().pk}.body"], content[f"lesson.{self.lesson.pk}.body"])
        self.assertEqual(copy.content[f"assessment.{exam.pk}.title"], content[f"assessment.{self.exam.pk}.title"])
        self.assertEqual(copy.content[f"question.{exam.questions.get().pk}.prompt"], content[f"question.{self.item.pk}.prompt"])
        self.assertEqual({k: v for k, v in copy.content.items() if k.startswith("option.")},
                         {k: v for k, v in content.items() if k.startswith("option.")})
        self.assertEqual(clone_published_version_to_draft(author, self.draft.pk), (cloned, False))
        self.assertEqual(cloned.hindi_translation.pk, copy.pk)
        with self.assertRaises(PermissionDenied):
            review_translation(author, cloned.pk, expected_revision=copy.revision)
        review_translation(self.author, cloned.pk, expected_revision=copy.revision)
        module.title = "Changed source for this draft"
        module.save()
        with self.assertRaises(ValidationError):
            review_translation(self.author, cloned.pk, expected_revision=copy.revision)
        cloned.status = TrainingVersion.Status.PUBLISHED
        cloned.published_at = timezone.now()
        cloned.published_by = self.author
        with self.assertRaisesMessage(ValidationError, "Hindi approval is stale"):
            cloned.save()
        cloned.refresh_from_db()
        self.assertEqual(cloned.status, TrainingVersion.Status.DRAFT)

        source_translation.refresh_from_db()
        assignment.refresh_from_db()
        attempt.refresh_from_db()
        self.assertEqual(source_translation.content, content)
        self.assertEqual(source_translation.approved_by_id, self.author.pk)
        self.assertEqual(assignment.training_version_id, self.draft.pk)
        self.assertEqual(assignment.lesson_progress.get().lesson_id, self.lesson.pk)
        self.assertEqual(attempt.assessment_id, self.exam.pk)
        self.assertEqual(attempt_payload(attempt)["questions"], original_payload["questions"])

    def test_clone_omits_unapproved_translation_with_stale_source(self):
        content, digest = self.translation_values()
        save_translation(self.author, self.draft.pk, content=content, expected_revision=0, expected_source_digest=digest)
        self.course_module.title = "Changed before publishing"
        self.course_module.save()
        self.publish()

        cloned, _ = clone_published_version_to_draft(self.author, self.draft.pk)

        self.assertFalse(TrainingVersionTranslation.objects.filter(training_version=cloned).exists())
        self.assertEqual(self.draft.hindi_translation.content, content)

    def test_translation_audit_failure_rolls_back_the_whole_clone(self):
        content, digest = self.translation_values()
        save_translation(self.author, self.draft.pk, content=content, expected_revision=0, expected_source_digest=digest)
        self.publish()
        before = self.training.versions.count(), TrainingVersionTranslation.objects.count(), AuditLog.objects.count()
        with patch("training.localization.record_event", side_effect=AuditWriteError("Synthetic failure")):
            with self.assertRaises(AuditWriteError):
                clone_published_version_to_draft(self.author, self.draft.pk)
        self.assertEqual((self.training.versions.count(), TrainingVersionTranslation.objects.count(), AuditLog.objects.count()),
                         before)
        self.assertEqual(self.draft.hindi_translation.content, content)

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
