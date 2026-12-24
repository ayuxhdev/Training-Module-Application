from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import models, transaction
from rest_framework.exceptions import ValidationError as APIValidationError
from django.contrib.auth.models import Group, Permission
from django.test import SimpleTestCase
from django.urls import resolve, reverse
from rest_framework.test import APIClient

from audit.models import AuditLog
from config.model_test_utils import CurriculumTestCase
from training.builder_services import save_builder_draft
from training.delivery_forms import draft_versions
from training.delivery_models import TrainingFeedbackQuestion
from training.localization import TranslationConflict
from training.models import Lesson, Training, TrainingVersion

from .development_views import DevelopmentConflict
from .test_m21_concurrency import MySQLConcurrencyFixtures
from .training_management_serializers import PublicationRevisionInput
from .training_builder_views import (
    BuilderAPI, BuilderPreview, BuilderReadiness, BuilderSettingsInput, BuilderTranslation,
)


def builder_url(suffix="", **kwargs):
    return reverse(f"api:v1:management-builder{suffix}", kwargs=kwargs or None)


class BuilderContractTests(SimpleTestCase):
    def test_routes_and_metadata_transport(self):
        routes = ("", "-readiness", "-preview", "-clone", "-publish", "-translation", "-translation-approve",
                  "-remove-online-content")
        for suffix in routes:
            self.assertTrue(issubclass(resolve(builder_url(suffix, pk=7)).func.cls, BuilderAPI))
        for mode in ("checklists", "feedback"):
            self.assertTrue(issubclass(resolve(builder_url("-config", pk=7, mode=mode)).func.cls, BuilderAPI))
            self.assertTrue(issubclass(resolve(builder_url("-config-detail", pk=7, mode=mode, question_pk=9)).func.cls, BuilderAPI))
        form = BuilderSettingsInput(data={"version_lock_token": "sample", "version": {"delivery_type": "HYBRID"}})
        self.assertTrue(form.is_valid(), form.errors)
        for version in ({"status": "PUBLISHED"}, {"delivery_type": "OTHER"}, {"published_by": 1}):
            form = BuilderSettingsInput(data={"version_lock_token": "sample", "version": version})
            self.assertFalse(form.is_valid())

    def test_physical_readiness_reuses_read_only_publication_validation(self):
        view = BuilderReadiness()
        view.require = Mock()
        view.language = "en"
        version = SimpleNamespace(status=TrainingVersion.Status.DRAFT, uses_digital_delivery=False,
                                  validate_publication_configuration=Mock())
        view.version = Mock(return_value=version)
        with patch("api.v1.training_builder_views.builder_publication_revision", return_value="a" * 64):
            result = view.get(SimpleNamespace(user=object()), 7)
        version.validate_publication_configuration.assert_called_once_with(before_freeze=True)
        self.assertEqual(result.data, {"ready": True, "issues": [], "publication_revision": "a" * 64})
        self.assertFalse(PublicationRevisionInput(data={}).is_valid())
        self.assertTrue(PublicationRevisionInput(data={"publication_revision": "a" * 64}).is_valid())

    def test_translation_error_class_controls_status_without_message_matching(self):
        view = BuilderTranslation()
        view.language = "hi"
        for error_type, api_error_type, status in (
            (ValidationError, APIValidationError, 400),
            (TranslationConflict, DevelopmentConflict, 409),
        ):
            with self.subTest(status=status):
                writer = Mock(side_effect=error_type("Localized detail"))
                with self.assertRaises(api_error_type) as response:
                    view._write(writer)
                self.assertEqual(response.exception.status_code, status)

    def test_checklist_selector_uses_a_real_database_field(self):
        conditions = draft_versions("checklists").query.where.children
        self.assertIn("practical_maximum_marks", {node.lhs.target.name for node in conditions})

    def test_preview_projects_prompt_and_option_text_only(self):
        assessment = {"title": "Final", "is_required": True, "questions": [{
            "prompt": "Choose", "question_revision_id": 4, "evaluation_criteria": "private",
            "points": "2.50", "options": [{"text": "A", "is_correct": True, "id": 9}],
        }]}
        self.assertEqual(BuilderPreview.assessment_preview(assessment), {
            "title": "Final", "is_required": True, "questions": [{"prompt": "Choose", "options": [{"text": "A"}]}],
        })


class TrainingBuilderAPITests(CurriculumTestCase):
    def setUp(self):
        self.client = APIClient()
        self.author = get_user_model().objects.create_superuser(username="builder-author")
        self.client.force_authenticate(self.author)

    def draft(self):
        history = reverse("api:v1:management-training-history", kwargs={"pk": self.training.pk})
        response = self.client.post(history, {"title": "Mobile draft"}, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        return response.data["id"]

    def settings(self, pk, **fields):
        url = builder_url(pk=pk)
        token = self.client.get(url).data["version_lock_token"]
        return self.client.patch(url, {"version_lock_token": token, "version": fields}, format="json")

    def limited_actor(self, name, perm, *, group=False):
        user = get_user_model().objects.create_user(username=name)
        permission = Permission.objects.get(content_type__app_label="training", codename=perm)
        if group:
            grant = Group.objects.create(name=name)
            grant.permissions.add(permission)
            user.groups.add(grant)
        else:
            user.user_permissions.add(permission)
        return user

    def test_course_draft_delivery_and_physical_publication(self):
        catalog = reverse("api:v1:management-trainings")
        created = self.client.post(catalog, {"code": "MOB", "catalog_title": "Mobile safety"}, format="json")
        self.assertEqual(created.status_code, 201, created.data)
        history = reverse("api:v1:management-training-history", kwargs={"pk": created.data["id"]})
        draft = self.client.post(history, {"title": "New version"}, format="json")
        self.assertEqual(draft.status_code, 201, draft.data)
        pk = draft.data["id"]
        readiness = builder_url("-readiness", pk=pk)
        token = self.client.get(builder_url(pk=pk)).data["version_lock_token"]
        self.assertFalse(self.client.get(readiness).data["ready"])
        incomplete = self.settings(pk, delivery_type="HYBRID", attendance_required=True)
        self.assertEqual(incomplete.status_code, 200, incomplete.data)
        self.assertTrue(incomplete.data["uses_physical_delivery"])
        self.assertTrue(incomplete.data["uses_digital_delivery"])
        self.assertFalse(self.client.get(readiness).data["ready"])
        stale = self.client.patch(builder_url(pk=pk), {"version_lock_token": token, "version": {"title": "Stale"}}, format="json")
        self.assertEqual(stale.status_code, 409)
        physical = self.settings(pk, delivery_type="PHYSICAL", physical_delivery_notes="Bring PPE.")
        self.assertEqual(physical.status_code, 200, physical.data)
        self.assertFalse(physical.data["uses_digital_delivery"])
        self.assertTrue(self.client.get(readiness).data["ready"])
        self.assertFalse(AuditLog.objects.filter(entity_id=str(pk), action="training.trainingversion.published").exists())
        url = builder_url("-publish", pk=pk)
        self.assertEqual(self.client.post(url, {}, format="json").status_code, 400)
        revision = self.client.get(readiness).data["publication_revision"]
        self.assertEqual(self.client.post(url, {"publication_revision": "0" * 64}, format="json").status_code, 409)
        result = self.client.post(url, {"publication_revision": revision}, format="json")
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data["status"], "PUBLISHED")
        self.assertEqual(self.client.post(url, {"publication_revision": revision}, format="json").status_code, 409)
        self.assertEqual(self.client.patch(builder_url(pk=pk), {"version_lock_token": token}, format="json").status_code, 409)

    def test_legacy_lesson_edit_invalidates_android_and_website_publication_review(self):
        draft = save_builder_draft(self.author, {
            "version": {"title": "Reviewed draft"},
            "modules": [{"title": "Module", "lessons": [{"title": "Lesson", "content_type": "TEXT", "body": "Read"}]}],
            "final_assessment": {
                "title": "Final", "time_limit_minutes": 10,
                "questions": [{"question_revision_id": self.revision.pk, "use_bank_revision": True, "points": "1.00"}],
            },
        }, training_id=self.training.pk)
        pk = draft.pk
        readiness = builder_url("-readiness", pk=pk)
        url = builder_url("-publish", pk=pk)
        preview = reverse("training:builder-preview", args=[pk])
        website_publish = reverse("training:builder-publish", args=[pk])
        self.client.force_login(self.author)
        revision = self.client.get(readiness).data["publication_revision"]
        self.assertContains(self.client.get(preview), revision)
        draft = TrainingVersion.objects.get(pk=pk)
        original_updated_at = draft.updated_at
        lesson = Lesson.objects.filter(module__training_version=draft).first()
        lesson.title = "Updated through the legacy lesson editor"
        lesson.save()
        draft.refresh_from_db()
        self.assertEqual(draft.updated_at, original_updated_at)
        self.assertEqual(self.client.post(url, {"publication_revision": revision}, format="json").status_code, 409)
        conflict = self.client.post(website_publish, {"publication_revision": revision})
        self.assertContains(conflict, "Reload and review the saved draft before publishing.", status_code=409)
        self.assertContains(conflict, f'href="{preview}">Reload saved draft', status_code=409)
        self.assertNotContains(conflict, 'id="builder-publish-btn"', status_code=409)
        draft.refresh_from_db()
        self.assertEqual(draft.status, TrainingVersion.Status.DRAFT)
        self.assertFalse(AuditLog.objects.filter(action="training.trainingversion.published", entity_id=str(pk)).exists())
        fresh = self.client.get(readiness).data["publication_revision"]
        self.assertNotEqual(revision, fresh)
        self.assertEqual(self.client.post(website_publish, {"publication_revision": fresh}).status_code, 302)

    def test_clone_reuses_draft_and_preserves_pinned_media_assessments_and_assignments(self):
        url = builder_url("-clone", pk=self.version.pk)
        result = self.client.post(url, {}, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        draft = TrainingVersion.objects.get(pk=result.data["version"]["id"])
        self.assertEqual(self.client.post(url, {}, format="json").data["version"]["id"], draft.pk)
        self.assertEqual(self.client.post(builder_url("-clone", pk=draft.pk), {}, format="json").status_code, 409)
        self.assertEqual(draft.status, TrainingVersion.Status.DRAFT)
        cloned_lesson = draft.modules.get().lessons.get(content_type="VIDEO")
        self.assertEqual(cloned_lesson.video_file.name, self.video_lesson.video_file.name)
        self.assertEqual(draft.assessments.get(kind="FINAL").questions.get().question_revision_id, self.revision.pk)
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.training_version_id, self.version.pk)
        preview = self.client.get(builder_url("-preview", pk=draft.pk))
        self.assertEqual(preview.status_code, 200, preview.data)
        for key in ("is_correct", "correct_option", "video_file", "video_url"):
            self.assertNotIn(key, str(preview.data))

        result = self.settings(draft.pk, delivery_type="PHYSICAL", attendance_required=True,
                               physical_delivery_notes="Bring protective equipment.")
        self.assertEqual(result.status_code, 200, result.data)
        self.assertTrue(result.data["can_remove_online_content"])
        readiness = builder_url("-readiness", pk=draft.pk)
        self.assertFalse(self.client.get(readiness).data["ready"])
        cleared = self.client.post(builder_url("-remove-online-content", pk=draft.pk), {
            "version_lock_token": result.data["version_lock_token"],
        }, format="json")
        self.assertEqual(cleared.status_code, 200, cleared.data)
        self.assertTrue(self.client.get(readiness).data["ready"])
        self.assertTrue(self.version.modules.filter(pk=self.module.pk).exists())
        self.assertTrue(self.version.assessments.filter(pk=self.final.pk).exists())

    def test_translation_author_and_approver_are_independently_scoped(self):
        pk = self.draft()
        writer = self.limited_actor("translation-writer", "change_training_translation")
        reviewer = self.limited_actor("translation-reviewer", "approve_training_translation", group=True)
        url = builder_url("-translation", pk=pk)
        approve = builder_url("-translation-approve", pk=pk)
        self.client.force_authenticate(self.employee_user)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_authenticate(writer)
        current = self.client.get(url).data
        self.assertTrue(current["can_edit"])
        content = {row["key"]: "सुरक्षा" for row in current["rows"] if row["source"].strip()}
        body = {"revision": current["revision"], "source_digest": current["source_digest"], "content": content}
        invalid = self.client.put(url, {**body, "content": {"unknown": "text"}}, format="json")
        self.assertEqual(invalid.status_code, 400, invalid.data)
        saved = self.client.put(url, body, format="json")
        self.assertEqual(saved.status_code, 200, saved.data)
        self.assertEqual(self.client.put(url, body, format="json").status_code, 409)
        revision = saved.data["revision"]
        self.assertEqual(self.client.post(approve, {"revision": revision}, format="json").status_code, 403)
        self.client.force_authenticate(reviewer)
        self.assertEqual(self.client.put(url, body, format="json").status_code, 403)
        reviewed = self.client.post(approve, {"revision": revision}, format="json")
        self.assertEqual(reviewed.status_code, 200, reviewed.data)
        self.assertEqual(reviewed.data["status"], "APPROVED")
        self.client.force_authenticate(writer)
        self.assertFalse(self.client.get(builder_url("-translation", pk=self.version.pk)).data["can_edit"])
        self.assertEqual(self.client.put(builder_url("-translation", pk=self.version.pk), body, format="json").status_code, 409)

    def test_checklist_and_feedback_use_exact_draft_and_separate_permissions(self):
        pk = self.draft()
        checklist = builder_url("-config", pk=pk, mode="checklists")
        feedback = builder_url("-config", pk=pk, mode="feedback")
        saved = self.settings(pk, delivery_type="HYBRID", practical_evaluation_criteria="Demonstrate safe operation.",
                              practical_maximum_marks="10", practical_passing_marks="5")
        self.assertEqual(saved.status_code, 200, saved.data)
        configurator = self.limited_actor("checklist-author", "configure_practical_checklists", group=True)
        self.client.force_authenticate(configurator)
        self.assertEqual([row["id"] for row in self.client.get(builder_url("-versions")).data["results"]], [pk])
        self.assertEqual(self.client.get(feedback).status_code, 403)
        result = self.client.post(checklist, {"position": 1, "prompt": "Check the guard", "kind": "COMPLETION"}, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(self.client.get(builder_url("-config", pk=self.version.pk, mode="checklists")).status_code, 404)
        self.client.force_authenticate(self.author)
        result = self.client.post(feedback, {"position": 1, "prompt": "Was this clear?", "kind": "RATING",
                                            "maximum_rating": 5, "required": True}, format="json")
        self.assertEqual(result.status_code, 201, result.data)


class BuilderPublicationConcurrencyTests(MySQLConcurrencyFixtures):
    def test_publish_waits_for_a_draft_child_edit_and_rejects_its_old_revision(self):
        actor = self.create_user("publisher", is_superuser=True)
        training = Training.objects.create(code=self.marker, catalog_title="Race course", created_by=actor)
        self.addCleanup(models.QuerySet(Training, using="default").filter(pk=training.pk)._raw_delete, "default")
        draft = TrainingVersion.objects.create(
            training=training, version_number=1, title="Race draft", created_by=actor,
            delivery_type="PHYSICAL", physical_delivery_notes="Bring PPE.", attendance_required=True,
        )
        self.addCleanup(models.QuerySet(TrainingVersion, using="default").filter(pk=draft.pk)._raw_delete, "default")
        feedback = TrainingFeedbackQuestion.objects.create(
            training_version=draft, position=1, kind="OBSERVATION", prompt="Original prompt",
        )
        self.addCleanup(
            models.QuerySet(TrainingFeedbackQuestion, using="default").filter(pk=feedback.pk)._raw_delete, "default",
        )
        client = APIClient()
        client.force_authenticate(actor)
        readiness = builder_url("-readiness", pk=draft.pk)
        initial = client.get(readiness).data
        self.assertTrue(initial["ready"], initial)
        revision = initial["publication_revision"]
        writing, waiting, release = Event(), Event(), Event()

        def edit():
            with transaction.atomic():
                feedback.prompt = "Concurrent prompt"
                feedback.save()
                writing.set()
                if not release.wait(15):
                    raise AssertionError("Draft edit was not released")

        def observe(execute, sql, params, many, context):
            if "FOR UPDATE" in sql.upper() and "training_trainingversion" in sql.lower():
                waiting.set()
            return execute(sql, params, many, context)

        def publish():
            worker_client = APIClient()
            worker_client.force_authenticate(actor)
            return worker_client.post(
                builder_url("-publish", pk=draft.pk), {"publication_revision": revision}, format="json",
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            edit_future = pool.submit(self.worker, edit)
            try:
                self.assertTrue(writing.wait(10), "Editor did not acquire the version lock")
                publish_future = pool.submit(self.worker, publish, observe)
                self.assertTrue(waiting.wait(10), "Publisher did not attempt the version lock")
            finally:
                release.set()
            edit_future.result(timeout=15)
            response = publish_future.result(timeout=15)

        self.assertEqual(response.status_code, 409, response.data)
        draft.refresh_from_db()
        self.assertEqual(draft.status, TrainingVersion.Status.DRAFT)
        self.assertNotEqual(client.get(readiness).data["publication_revision"], revision)
        self.assertFalse(AuditLog.objects.filter(actor=actor, action="training.trainingversion.published").exists())
