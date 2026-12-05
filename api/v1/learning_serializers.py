from rest_framework import serializers

from training.models import Lesson, Module, TrainingAssignment, TrainingVersion
from training.physical_services import learner_physical_status
from training.views import _progress_response, can_replay_completed_video


class AssignmentListSerializer(serializers.ModelSerializer):
	training_id = serializers.IntegerField(source="training_version.training_id", read_only=True)
	training_title = serializers.CharField(source="training_version.title", read_only=True)
	version_number = serializers.IntegerField(source="training_version.version_number", read_only=True)
	is_overdue = serializers.BooleanField(read_only=True)
	delivery_type = serializers.CharField(source="training_version.delivery_type", read_only=True)
	progress_summary = serializers.SerializerMethodField()

	class Meta:
		model = TrainingAssignment
		fields = (
			"id", "training_id", "training_title", "version_number", "status",
			"assigned_at", "due_at", "started_at", "completed_at", "is_overdue",
			"progress_summary", "delivery_type",
		)

	def get_progress_summary(self, obj):
		return {
			"required_lessons_completed": obj.required_lessons_completed,
			"required_lessons_total": obj.required_lessons_total,
		}


class LessonLearningSerializer(serializers.ModelSerializer):
	type = serializers.CharField(source="content_type", read_only=True)
	progress = serializers.SerializerMethodField()
	body = serializers.SerializerMethodField()
	playback_mode = serializers.SerializerMethodField()

	class Meta:
		model = Lesson
		fields = (
			"id", "title", "position", "type", "is_required", "body",
			"video_duration_seconds", "minimum_watch_percent", "progress", "playback_mode",
		)

	def get_playback_mode(self, obj):
		if obj.content_type != Lesson.ContentType.VIDEO:
			return None
		assignment = self.context["assignment"]
		progress = self.context["progress_by_lesson"].get(obj.pk)
		if can_replay_completed_video(assignment, obj, progress):
			return "read_only_replay"
		if assignment.status in (TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS):
			return "tracked"
		return "unavailable"

	def get_body(self, obj):
		return obj.body if obj.content_type == Lesson.ContentType.TEXT else ""

	def get_progress(self, obj):
		progress = self.context["progress_by_lesson"].get(obj.pk)
		if progress:
			return _progress_response(progress)
		return {
			"resume_position": 0.0,
			"watched_ranges": [],
			"watched_seconds": 0.0,
			"progress_percent": 0.0,
			"completed": False,
			"completed_at": None,
			"session_id": None,
		}


class ModuleLearningSerializer(serializers.ModelSerializer):
	lessons = LessonLearningSerializer(many=True, read_only=True)

	class Meta:
		model = Module
		fields = ("id", "title", "description", "position", "lessons")


class AssignmentDetailSerializer(serializers.ModelSerializer):
	training_id = serializers.IntegerField(source="training_version.training_id", read_only=True)
	training_title = serializers.CharField(source="training_version.title", read_only=True)
	version_number = serializers.IntegerField(source="training_version.version_number", read_only=True)
	is_overdue = serializers.BooleanField(read_only=True)
	certificate_id = serializers.IntegerField(source="certificate.pk", default=None, allow_null=True, read_only=True)
	delivery_type = serializers.CharField(source="training_version.delivery_type", read_only=True)
	physical = serializers.SerializerMethodField()
	modules = serializers.SerializerMethodField()

	class Meta:
		model = TrainingAssignment
		fields = (
			"id", "training_id", "training_title", "version_number", "status",
			"assigned_at", "due_at", "started_at", "completed_at", "is_overdue",
			"certificate_id", "modules", "delivery_type", "physical",
		)

	def get_physical(self, obj):
		version = obj.training_version
		if (
			not version.uses_physical_delivery
			or version.status not in (TrainingVersion.Status.PUBLISHED, TrainingVersion.Status.RETIRED)
			or obj.status == TrainingAssignment.Status.CANCELLED
		):
			return None
		details = learner_physical_status(obj)
		return {**details, "instructions": version.physical_delivery_notes}

	def get_modules(self, obj):
		return ModuleLearningSerializer(
			self.context["modules"],
			many=True,
			context={"progress_by_lesson": self.context["progress_by_lesson"], "assignment": obj},
		).data
