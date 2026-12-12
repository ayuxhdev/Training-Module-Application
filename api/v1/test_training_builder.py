from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import SimpleTestCase
from django.urls import resolve, reverse
from rest_framework.test import APIClient

from audit.models import AuditLog
from config.model_test_utils import CurriculumTestCase
from training.delivery_forms import draft_versions
from training.models import TrainingVersion

from .training_builder_views import BuilderAPI, BuilderPreview, BuilderReadiness, BuilderSettingsInput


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
        result = view.get(SimpleNamespace(user=object()), 7)
        version.validate_publication_configuration.assert_called_once_with(before_freeze=True)
        self.assertEqual(result.data, {"ready": True, "issues": []})

    def test_checklist_selector_uses_a_real_database_field(self):
        conditions = draft_versions("checklists").query.where.children
        self.assertIn("practical_maximum_marks", {node.lhs.target.name for node in conditions})

    def test_preview_projects_prompt_and_option_text_only(self):
        assessment = {"title": "Final", "questions": [{
            "prompt": "Choose", "question_revision_id": 4, "evaluation_criteria": "private",
            "options": [{"text": "A", "is_correct": True, "id": 9}],
        }]}
        self.assertEqual(BuilderPreview.assessment_preview(assessment), {
            "title": "Final", "questions": [{"prompt": "Choose", "options": [{"text": "A"}]}],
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
        result = self.client.post(url, {}, format="json")
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data["status"], "PUBLISHED")
        self.assertEqual(self.client.post(url, {}, format="json").status_code, 409)
        self.assertEqual(self.client.patch(builder_url(pk=pk), {"version_lock_token": token}, format="json").status_code, 409)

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
