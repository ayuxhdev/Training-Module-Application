"""Android access to the persisted website builder and its existing services."""

from django.core.exceptions import ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _, override
from rest_framework import serializers
from rest_framework.exceptions import APIException, PermissionDenied
from rest_framework.response import Response

from accounts.website_access import website_account_is_eligible
from assessments.models import AssessmentQuestion, QuestionRevision
from organization.models import JobRole
from training.builder_services import (
    BuilderConflictError, build_course_preview_context, builder_publication_revision, clone_published_version_to_draft,
    publish_builder_version, save_builder_draft, validate_saved_builder_assessments,
)
from training.delivery_forms import draft_versions
from training.delivery_services import CHECKLIST_CONFIGURE, FEEDBACK_CONFIGURE, question_configuration, save_version_question
from training.localization import (
    APPROVE_TRANSLATION, AUTHOR_TRANSLATION, MAX_TRANSLATION_LENGTH, TranslationConflict, review_translation, save_translation,
    translation_source, validate_content,
)
from training.localization_models import TrainingVersionTranslation
from training.models import Lesson, TrainingVersion
from training.video_uploads import VideoStorageUnavailable

from .development_serializers import identifier
from .development_views import DevelopmentAPIView, DevelopmentConflict
from .training_management_serializers import ExplicitInputSerializer, TrainingVersionSummarySerializer


VIEW_VERSION = "training.view_trainingversion"
CHANGE_VERSION = "training.change_trainingversion"
EDIT_COURSE = "training.change_training"
ADD_VERSION = "training.add_trainingversion"
TRANSLATION_PERMISSIONS = (AUTHOR_TRANSLATION, APPROVE_TRANSLATION)
PUBLISH_PERMISSIONS = ("training.view_training", VIEW_VERSION, CHANGE_VERSION)


class VersionSettings(ExplicitInputSerializer):
    title = serializers.CharField(max_length=200, required=False)
    description = serializers.CharField(required=False, allow_blank=True, trim_whitespace=False)
    learning_objectives = serializers.CharField(required=False, allow_blank=True, trim_whitespace=False)
    change_summary = serializers.CharField(required=False, allow_blank=True, trim_whitespace=False)
    delivery_type = serializers.ChoiceField(choices=TrainingVersion.DeliveryType.values, required=False)
    physical_delivery_notes = serializers.CharField(required=False, allow_blank=True, trim_whitespace=False)
    attendance_required = serializers.BooleanField(required=False)
    practical_evaluation_criteria = serializers.CharField(required=False, allow_blank=True, trim_whitespace=False)
    practical_maximum_marks = serializers.DecimalField(max_digits=7, decimal_places=2, allow_null=True, required=False)
    practical_passing_marks = serializers.DecimalField(max_digits=7, decimal_places=2, allow_null=True, required=False)


class CourseSettings(ExplicitInputSerializer):
    category = serializers.CharField(max_length=120, required=False, allow_blank=True)
    target_job_role_ids = serializers.ListField(child=identifier(), required=False)


class BuilderLockInput(ExplicitInputSerializer):
    version_lock_token = serializers.CharField(max_length=48)


class BuilderPublishInput(ExplicitInputSerializer):
    publication_revision = serializers.RegexField(r"\A[a-f0-9]{64}\Z")


class BuilderSettingsInput(BuilderLockInput):
    version = VersionSettings(required=False)
    training = CourseSettings(required=False)


class TranslationInput(ExplicitInputSerializer):
    revision = serializers.IntegerField(min_value=0, max_value=2_147_483_647)
    source_digest = serializers.RegexField(r"\A[a-f0-9]{64}\Z")
    content = serializers.DictField(child=serializers.CharField(
        max_length=MAX_TRANSLATION_LENGTH, allow_blank=True, trim_whitespace=False,
    ))


class TranslationApprovalInput(ExplicitInputSerializer):
    revision = serializers.IntegerField(min_value=1, max_value=2_147_483_647)


class FeedbackInput(ExplicitInputSerializer):
    position = serializers.IntegerField(min_value=1, max_value=32767)
    prompt = serializers.CharField(max_length=250)
    prompt_hi = serializers.CharField(max_length=250, required=False, allow_blank=True)
    kind = serializers.ChoiceField(choices=("RATING", "OBSERVATION"))
    required = serializers.BooleanField(required=False)
    maximum_rating = serializers.IntegerField(min_value=1, max_value=100, required=False, allow_null=True)


class ChecklistInput(FeedbackInput):
    kind = serializers.ChoiceField(choices=("COMPLETION", "RATING", "OBSERVATION"))
    minimum_rating = serializers.IntegerField(min_value=1, max_value=100, required=False, allow_null=True)


class BuilderStorageUnavailable(APIException):
    status_code = 503
    default_code = "storage_unavailable"
    default_detail = "Video storage is unavailable. Try again later."


def _version_reference(version):
    return {"id": version.pk, "title": version.title, "training_id": version.training_id,
            "training_title": version.training.catalog_title, "number": version.version_number,
            "status": version.status, "delivery_type": version.delivery_type}


class BuilderAPI(DevelopmentAPIView):
    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not website_account_is_eligible(request.user):
            raise PermissionDenied

    def require(self, *permissions):
        if not self.request.user.has_perms(permissions):
            raise PermissionDenied

    def require_translation(self):
        if not any(self.request.user.has_perm(perm) for perm in TRANSLATION_PERMISSIONS):
            raise PermissionDenied

    def version(self, pk):
        return get_object_or_404(TrainingVersion.objects.select_related("training"), pk=pk)

    def input(self, serializer_type, *, partial=False):
        serializer = serializer_type(data=self.request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data

    def apply(self, action):
        # Detect the subclass before DevelopmentAPIView translates model errors.
        def save():
            try:
                return action()
            except BuilderConflictError as exc:
                raise DevelopmentConflict(" ".join(exc.messages)) from exc
            except VideoStorageUnavailable as exc:
                raise BuilderStorageUnavailable from exc

        return self.operation(save)


class BuilderVersionDirectory(BuilderAPI):
    def get(self, request):
        user = request.user
        if user.has_perm(VIEW_VERSION) or any(user.has_perm(p) for p in TRANSLATION_PERMISSIONS):
            allowed = Q()
        elif user.has_perm(FEEDBACK_CONFIGURE):
            allowed = Q(status=TrainingVersion.Status.DRAFT)
        elif user.has_perm(CHECKLIST_CONFIGURE):
            allowed = Q(status=TrainingVersion.Status.DRAFT, practical_maximum_marks__isnull=False,
                        delivery_type__in=(TrainingVersion.DeliveryType.PHYSICAL, TrainingVersion.DeliveryType.HYBRID))
        else:
            raise PermissionDenied
        rows = TrainingVersion.objects.filter(allowed).select_related("training").order_by(
            "training__catalog_title", "training_id", "-version_number", "pk",
        )
        return self.page(rows, _version_reference)


class BuilderOverview(BuilderAPI):
    def payload(self, version):
        user = self.request.user
        draft = version.status == TrainingVersion.Status.DRAFT
        view = user.has_perm(VIEW_VERSION)
        translation = any(user.has_perm(p) for p in TRANSLATION_PERMISSIONS)
        checklist = (draft and version.uses_physical_delivery and version.requires_practical_evaluation
                     and user.has_perm(CHECKLIST_CONFIGURE))
        feedback = draft and user.has_perm(FEEDBACK_CONFIGURE)
        if not (view or translation or checklist or feedback):
            raise PermissionDenied
        edit = draft and user.has_perms((VIEW_VERSION, CHANGE_VERSION))
        course = edit and user.has_perm(EDIT_COURSE)
        result = {
            **_version_reference(version),
            "uses_digital_delivery": version.uses_digital_delivery,
            "uses_physical_delivery": version.uses_physical_delivery,
            "requires_practical_evaluation": version.requires_practical_evaluation,
            "can_edit": edit, "can_edit_course": course, "can_preview": user.has_perms((VIEW_VERSION, CHANGE_VERSION)),
            "can_publish": draft and user.has_perms(PUBLISH_PERMISSIONS),
            "can_clone": not draft and user.has_perms((VIEW_VERSION, ADD_VERSION)),
            "can_translate": translation, "can_configure_checklist": checklist, "can_configure_feedback": feedback,
        }
        if view:
            result["checklist_count"] = version.practical_checklist.count()
            result["feedback_count"] = version.feedback_questions.count()
        if edit:
            result["settings"] = VersionSettings(version).data
            result["version_lock_token"] = version.updated_at.isoformat()
            if not version.uses_digital_delivery:
                requirements = (
                    ("training.change_module", version.modules.all()),
                    ("training.change_lesson", Lesson.objects.filter(module__training_version=version)),
                    ("assessments.change_assessment", version.assessments.all()),
                    ("assessments.change_assessmentquestion", AssessmentQuestion.objects.filter(
                        assessment__training_version=version,
                    )),
                )
                needed = [permission for permission, rows in requirements if rows.exists()]
                result["has_online_content"] = bool(needed)
                result["can_remove_online_content"] = bool(needed) and user.has_perms(needed)
        if course:
            selected = list(version.training.target_job_roles.values_list("pk", flat=True))
            result["course_settings"] = {"category": version.training.category, "target_job_role_ids": selected}
            result["role_options"] = list(JobRole.objects.filter(Q(is_active=True) | Q(pk__in=selected))
                                          .order_by("name", "pk").values("id", "name", "is_active"))
        return result

    def get(self, request, pk):
        return Response(self.payload(self.version(pk)))

    def patch(self, request, pk):
        self.require(VIEW_VERSION, CHANGE_VERSION)
        fields = self.input(BuilderSettingsInput)
        if "training" in fields:
            self.require(EDIT_COURSE)
        version = self.apply(lambda: save_builder_draft(request.user, fields, version_id=pk))
        return Response(self.payload(version))


class BuilderReadiness(BuilderAPI):
    def get(self, request, pk):
        self.require(*PUBLISH_PERMISSIONS)
        version = self.version(pk)
        if version.status != TrainingVersion.Status.DRAFT:
            raise DevelopmentConflict(_("This version is no longer a draft."))
        publication_revision = builder_publication_revision(version)
        issues = []

        def check(section, validate):
            try:
                validate()
            except ValidationError as exc:
                issues.append({"section": section, "messages": exc.messages})

        with override(self.language):
            if version.uses_digital_delivery:
                check("assessments", lambda: validate_saved_builder_assessments(version))
                pending_freeze = AssessmentQuestion.objects.filter(
                    assessment__training_version=version, question_revision__status=QuestionRevision.Status.DRAFT,
                ).exists()
                if pending_freeze and not request.user.has_perm("assessments.change_questionrevision"):
                    issues.append({"section": "freeze", "messages": []})
            check("curriculum", lambda: version.validate_publication_configuration(before_freeze=True))
        return Response({"ready": not issues, "issues": issues, "publication_revision": publication_revision})


class BuilderPreview(BuilderAPI):
    @staticmethod
    def assessment_preview(assessment):
        if assessment is None:
            return None
        return {"title": assessment["title"], "questions": [
            {"prompt": question.get("prompt", ""), "options": [
                {"text": option["text"]} for option in question.get("options", [])
            ]} for question in assessment["questions"]
        ]}

    def get(self, request, pk):
        self.require(VIEW_VERSION, CHANGE_VERSION)
        version = self.version(pk)
        preview = build_course_preview_context(version)
        # Project only the learner-safe structures; never return model instances,
        # storage URLs, question bank metadata, or an author-mode preview.
        fields = ("physical_delivery_notes", "attendance_required",
                  "practical_evaluation_criteria", "practical_maximum_marks", "practical_passing_marks")
        return Response({
            **_version_reference(version), **{field: preview[field] for field in fields},
            "description": version.description, "learning_objectives": version.learning_objectives,
            "modules": [{
                "title": module["title"], "description": module["description"],
                "lessons": [{field: lesson[field] for field in ("title", "content_type", "body", "has_video")}
                            for lesson in module["lessons"]],
                "quiz": self.assessment_preview(module["quiz"]),
            } for module in preview["modules"]],
            "final_assessment": self.assessment_preview(preview["final_assessment"]),
        })


class BuilderClone(BuilderAPI):
    def post(self, request, pk):
        self.require(VIEW_VERSION, ADD_VERSION)
        self.input(ExplicitInputSerializer)
        if self.version(pk).status == TrainingVersion.Status.DRAFT:
            raise DevelopmentConflict(_("Choose a published or retired version to clone."))
        draft, created = self.apply(lambda: clone_published_version_to_draft(request.user, pk))
        return Response({"version": TrainingVersionSummarySerializer(draft).data, "created": created},
                        status=201 if created else 200)


class BuilderPublish(BuilderAPI):
    def post(self, request, pk):
        self.require(*PUBLISH_PERMISSIONS)
        fields = self.input(BuilderPublishInput)
        version = self.apply(lambda: publish_builder_version(request.user, version_id=pk, **fields))
        return Response(TrainingVersionSummarySerializer(version).data)


class BuilderRemoveOnlineContent(BuilderAPI):
    def post(self, request, pk):
        self.require(VIEW_VERSION, CHANGE_VERSION)
        fields = self.input(BuilderLockInput)
        # The same locked, audited deletion path and granular section
        # permissions the website uses when saving an empty digital curriculum.
        version = self.apply(lambda: save_builder_draft(request.user, {
            **fields, "modules": [], "final_assessment": None,
        }, version_id=pk))
        return Response(TrainingVersionSummarySerializer(version).data)


class BuilderTranslation(BuilderAPI):
    def payload(self, version):
        rows, digest = translation_source(version)
        translation = TrainingVersionTranslation.objects.filter(training_version=version).first()
        draft = version.status == TrainingVersion.Status.DRAFT
        content = translation.content if translation else {}
        status = "NOT_STARTED"
        if translation:
            status = ("STALE" if translation.source_digest != digest else
                      "APPROVED" if translation.approved_at else "DRAFT")
        try:
            validate_content(content, rows, complete=True)
            complete = True
        except ValidationError:
            complete = False
        return {
            "status": status, "complete": complete, "source_digest": digest,
            "revision": translation.revision if translation else 0,
            "can_edit": draft and self.request.user.has_perm(AUTHOR_TRANSLATION),
            "can_approve": draft and status == "DRAFT" and complete and self.request.user.has_perm(APPROVE_TRANSLATION),
            "rows": [{"key": row.key, "label": row.label, "source": row.source, "max_length": row.maximum_length,
                      "text": content.get(row.key, "")} for row in rows],
        }

    def get(self, request, pk):
        self.require_translation()
        with override(self.language):
            return Response(self.payload(self.version(pk)))

    def put(self, request, pk):
        self.require(AUTHOR_TRANSLATION)
        fields = self.input(TranslationInput)
        self._write(lambda: save_translation(
            request.user, pk, content=fields["content"], expected_revision=fields["revision"],
            expected_source_digest=fields["source_digest"],
        ))
        return self.get(request, pk)

    def _write(self, action):
        def write():
            try:
                action()
            except TranslationConflict as exc:
                raise DevelopmentConflict(" ".join(exc.messages)) from exc

        self.operation(write)


class BuilderTranslationApproval(BuilderTranslation):
    http_method_names = ["post", "options"]

    def post(self, request, pk):
        self.require(APPROVE_TRANSLATION)
        fields = self.input(TranslationApprovalInput)
        self._write(lambda: review_translation(request.user, pk, expected_revision=fields["revision"]))
        return self.get(request, pk)


class BuilderDeliveryQuestions(BuilderAPI):
    def scope(self, pk, mode):
        model, permission = question_configuration(mode)
        self.require(permission)
        version = get_object_or_404(draft_versions(mode), pk=pk)
        return model.objects.filter(training_version=version)

    def payload(self, question):
        fields = ("id", "position", "prompt", "prompt_hi", "kind", "required", "maximum_rating")
        result = {field: getattr(question, field) for field in fields}
        if hasattr(question, "minimum_rating"):
            result["minimum_rating"] = question.minimum_rating
        return result

    def get(self, request, pk, mode):
        return self.page(self.scope(pk, mode), self.payload)

    def save(self, request, pk, mode, question_pk=None):
        rows = self.scope(pk, mode)
        if question_pk is not None:
            get_object_or_404(rows, pk=question_pk)
        fields = self.input(ChecklistInput if mode == "checklists" else FeedbackInput,
                            partial=question_pk is not None)
        question = self.apply(lambda: save_version_question(
            request.user, mode=mode, version_id=pk, question_id=question_pk, **fields,
        ))
        return Response(self.payload(question), status=201 if question_pk is None else 200)

    def post(self, request, pk, mode):
        return self.save(request, pk, mode)


class BuilderDeliveryQuestionDetail(BuilderDeliveryQuestions):
    http_method_names = ["patch", "options"]

    def patch(self, request, pk, mode, question_pk):
        return self.save(request, pk, mode, question_pk)
