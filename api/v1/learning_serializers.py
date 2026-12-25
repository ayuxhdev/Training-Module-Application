from rest_framework import serializers
from django.utils.translation import gettext as _, override

from training.localization import approved_hindi_content
from training.models import Lesson, Module, TrainingAssignment, TrainingVersion
from training.progression import ModuleProgression
from training.physical_services import learner_physical_status
from training.views import _progress_response, can_replay_completed_video


class AssignmentContentLanguageMixin:
	def to_representation(self, instance):
		data = super().to_representation(instance)
		if not self.context.get("include_language_metadata"):
			for field in ("content_language", "available_content_languages", "description", "learning_objectives"):
				data.pop(field, None)
		return data

	def _translation(self, obj):
		return approved_hindi_content(obj.training_version)

	def get_training_title(self, obj):
		translation = self._translation(obj) if self.context.get("language") == "hi" else None
		return translation["version.title"] if translation else obj.training_version.title

	def get_content_language(self, obj):
		return "hi" if self.context.get("language") == "hi" and self._translation(obj) else "en"

	def get_available_content_languages(self, obj):
		return ["en", "hi"] if self._translation(obj) else ["en"]


class AssignmentListSerializer(AssignmentContentLanguageMixin, serializers.ModelSerializer):
	training_id = serializers.IntegerField(source="training_version.training_id", read_only=True)
	training_title = serializers.SerializerMethodField()
	content_language = serializers.SerializerMethodField()
	available_content_languages = serializers.SerializerMethodField()
	version_number = serializers.IntegerField(source="training_version.version_number", read_only=True)
	is_overdue = serializers.BooleanField(read_only=True)
	delivery_type = serializers.CharField(source="training_version.delivery_type", read_only=True)
	progress_summary = serializers.SerializerMethodField()

	class Meta:
		model = TrainingAssignment
		fields = (
			"id", "training_id", "training_title", "version_number", "status",
			"assigned_at", "due_at", "started_at", "completed_at", "is_overdue",
			"progress_summary", "delivery_type", "content_language", "available_content_languages",
		)

	def get_progress_summary(self, obj):
		return {
			"required_lessons_completed": obj.required_lessons_completed,
			"required_lessons_total": obj.required_lessons_total,
		}


class LessonLearningSerializer(serializers.ModelSerializer):
	title = serializers.SerializerMethodField()
	type = serializers.CharField(source="content_type", read_only=True)
	progress = serializers.SerializerMethodField()
	body = serializers.SerializerMethodField()
	playback_mode = serializers.SerializerMethodField()
	locked = serializers.SerializerMethodField()
	blocking_reason = serializers.SerializerMethodField()

	class Meta:
		model = Lesson
		fields = (
			"id", "title", "position", "type", "is_required", "body",
			"video_duration_seconds", "minimum_watch_percent", "progress", "playback_mode", "locked", "blocking_reason",
		)

	def get_locked(self, obj):
		return bool(self.context["progression"].lesson_reason(obj, self.context["progress_by_lesson"].get(obj.pk)))

	def get_blocking_reason(self, obj):
		reason = self.context["progression"].lesson_reason(obj, self.context["progress_by_lesson"].get(obj.pk))
		with override(self.context.get("language", "en")):
			return _(reason) if reason else None

	def get_playback_mode(self, obj):
		if obj.content_type != Lesson.ContentType.VIDEO:
			return None
		assignment = self.context["assignment"]
		progress = self.context["progress_by_lesson"].get(obj.pk)
		if self.get_locked(obj):
			return "unavailable"
		if can_replay_completed_video(assignment, obj, progress, progression=self.context["progression"]):
			return "read_only_replay"
		if assignment.status in (TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS):
			return "tracked"
		return "unavailable"

	def get_title(self, obj):
		translation = self.context.get("translation")
		return translation.get(f"lesson.{obj.pk}.title", obj.title) if translation else obj.title

	def get_body(self, obj):
		if obj.content_type != Lesson.ContentType.TEXT or self.get_locked(obj):
			return ""
		translation = self.context.get("translation")
		return translation.get(f"lesson.{obj.pk}.body", obj.body) if translation else obj.body

	def get_progress(self, obj):
		progress = self.context["progress_by_lesson"].get(obj.pk)
		if progress:
			return _progress_response(progress)
		duration = obj.playback_duration_seconds
		return {
			"resume_position": 0.0,
			"watched_ranges": [],
			"playback_duration_seconds": float(duration) if duration is not None else None,
			"recovery_position": 0.0 if duration is not None else None,
			"watched_seconds": 0.0,
			"progress_percent": 0.0,
			"completed": False,
			"completed_at": None,
			"session_id": None,
		}


class ModuleLearningSerializer(serializers.ModelSerializer):
	title = serializers.SerializerMethodField()
	description = serializers.SerializerMethodField()
	lessons = LessonLearningSerializer(many=True, read_only=True)
	locked = serializers.SerializerMethodField()
	blocking_reason = serializers.SerializerMethodField()

	class Meta:
		model = Module
		fields = ("id", "title", "description", "position", "lessons", "locked", "blocking_reason")

	def get_locked(self, obj):
		return bool(self.context["progression"].module_reason(obj.pk))

	def get_blocking_reason(self, obj):
		reason = self.context["progression"].module_reason(obj.pk)
		with override(self.context.get("language", "en")):
			return _(reason) if reason else None

	def get_title(self, obj):
		translation = self.context.get("translation")
		return translation.get(f"module.{obj.pk}.title", obj.title) if translation else obj.title

	def get_description(self, obj):
		translation = self.context.get("translation")
		return translation.get(f"module.{obj.pk}.description", obj.description) if translation else obj.description


class AssignmentDetailSerializer(AssignmentContentLanguageMixin, serializers.ModelSerializer):
	training_id = serializers.IntegerField(source="training_version.training_id", read_only=True)
	training_title = serializers.SerializerMethodField()
	content_language = serializers.SerializerMethodField()
	available_content_languages = serializers.SerializerMethodField()
	version_number = serializers.IntegerField(source="training_version.version_number", read_only=True)
	is_overdue = serializers.BooleanField(read_only=True)
	certificate_id = serializers.IntegerField(source="certificate.pk", default=None, allow_null=True, read_only=True)
	delivery_type = serializers.CharField(source="training_version.delivery_type", read_only=True)
	physical = serializers.SerializerMethodField()
	modules = serializers.SerializerMethodField()
	description = serializers.SerializerMethodField()
	learning_objectives = serializers.SerializerMethodField()

	class Meta:
		model = TrainingAssignment
		fields = (
			"id", "training_id", "training_title", "version_number", "status",
			"assigned_at", "due_at", "started_at", "completed_at", "is_overdue",
			"certificate_id", "modules", "delivery_type", "physical",
			"content_language", "available_content_languages", "description", "learning_objectives",
		)

	def to_representation(self, instance):
		data = super().to_representation(instance)
		if instance.training_version.uses_premium_certificate:
			data["uses_premium_certificate"] = True
		if instance.status == TrainingAssignment.Status.COMPLETED and instance.training_version.feedback_questions.exists():
			data["feedback_available"] = True
		return data

	def _version_content(self, obj, field):
		translation = self._translation(obj) if self.context.get("language") == "hi" else None
		original = getattr(obj.training_version, field)
		return translation.get(f"version.{field}", original) if translation else original

	def get_description(self, obj):
		return self._version_content(obj, "description")

	def get_learning_objectives(self, obj):
		return self._version_content(obj, "learning_objectives")

	def get_physical(self, obj):
		version = obj.training_version
		if (
			not version.uses_physical_delivery
			or version.status not in (TrainingVersion.Status.PUBLISHED, TrainingVersion.Status.RETIRED)
			or obj.status == TrainingAssignment.Status.CANCELLED
		):
			return None
		details = learner_physical_status(obj)
		return {**details, "instructions": self._version_content(obj, "physical_delivery_notes")}

	def get_modules(self, obj):
		return ModuleLearningSerializer(
			self.context["modules"],
			many=True,
			context={
				"progress_by_lesson": self.context["progress_by_lesson"], "assignment": obj,
				"progression": ModuleProgression.for_assignment(obj) if self.context["modules"] else ModuleProgression([]),
				"language": self.context.get("language", "en"),
				"translation": self._translation(obj) if self.context.get("language") == "hi" else None,
			},
		).data
