import json

from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.db.models import BooleanField, Case, Value, When
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from rest_framework import generics, serializers
from rest_framework.exceptions import APIException
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework.views import APIView

from accounts.language_preferences import language_for_api, offers_content_language_metadata
from api.permissions import IsActiveEmployee
from reports.queries import overdue_condition
from training.models import Lesson, LessonProgress, Module, TrainingAssignment, TrainingVersion, load_video_durations
from training.views import (
	AssignmentLearningConflict,
	_complete_text_lesson_operation,
	_end_video_session_operation,
	_progress_response,
	_start_video_session_operation,
	_video_media_operation,
	_video_replay_media_operation,
	_video_progress_operation,
)

from .learning_serializers import AssignmentDetailSerializer, AssignmentListSerializer
from .assignment_queries import with_assignment_summary


class LearningConflict(APIException):
	status_code = 409
	default_detail = "This learning operation conflicts with the current assignment state."
	default_code = "conflict"


class JWTActiveEmployeeAPIView(APIView):
	authentication_classes = [JWTAuthentication]
	permission_classes = [IsAuthenticated, IsActiveEmployee]


class AssignmentListView(generics.ListAPIView):
	authentication_classes = [JWTAuthentication]
	permission_classes = [IsAuthenticated, IsActiveEmployee]
	serializer_class = AssignmentListSerializer

	def get_queryset(self):
		assignments = TrainingAssignment.objects.filter(employee=self.request.user.employee).select_related(
			"training_version__hindi_translation",
		)
		return with_assignment_summary(assignments).order_by("due_at", "pk")

	def get_serializer_context(self):
		language = language_for_api(self.request)
		return {
			**super().get_serializer_context(), "language": language,
			"include_language_metadata": offers_content_language_metadata(self.request, language),
		}

	def list(self, request, *args, **kwargs):
		response = super().list(request, *args, **kwargs)
		add_never_cache_headers(response)
		return response


class AssignmentDetailView(JWTActiveEmployeeAPIView):
	def get(self, request, assignment_id):
		now = timezone.now()
		assignment = get_object_or_404(
			TrainingAssignment.objects.filter(employee=request.user.employee).select_related(
				"training_version__training",
				"training_version__hindi_translation",
				"certificate",
			).annotate(
				is_overdue=Case(
					When(overdue_condition(now), then=Value(True)),
					default=Value(False),
					output_field=BooleanField(),
				),
			),
			pk=assignment_id,
		)
		learning_available = (
			assignment.status != TrainingAssignment.Status.CANCELLED
			and assignment.training_version.status in (
				TrainingVersion.Status.PUBLISHED, TrainingVersion.Status.RETIRED,
			)
		)
		modules = list(
			Module.objects.filter(training_version=assignment.training_version).prefetch_related("lessons")
		) if learning_available else []
		lessons = {lesson.pk: lesson for module in modules for lesson in module.lessons.all()}
		load_video_durations(lessons.values())
		progress_by_lesson = {
			progress.lesson_id: progress
			for progress in LessonProgress.objects.filter(
				assignment=assignment,
				lesson_id__in=lessons,
			)
		}
		for lesson_id, progress in progress_by_lesson.items():
			progress.lesson = lessons[lesson_id]
		language = language_for_api(request)
		serializer = AssignmentDetailSerializer(
			assignment,
			context={
				"modules": modules, "progress_by_lesson": progress_by_lesson,
				"language": language,
				"include_language_metadata": offers_content_language_metadata(request, language),
			},
		)
		response = Response(serializer.data)
		add_never_cache_headers(response)
		return response


def _adapt_learning_response(response):
	if not isinstance(response, JsonResponse):
		return response
	data = json.loads(response.content.decode("utf-8"))
	if response.status_code == 409:
		raise LearningConflict(data.get("error", LearningConflict.default_detail))
	if response.status_code >= 400:
		raise serializers.ValidationError(data.get("error", "Invalid learning request."))
	return Response(data, status=response.status_code)


def _adapt_media_response(response):
	if isinstance(response, JsonResponse):
		return _adapt_learning_response(response)
	if response.status_code == 416:
		adapted = Response({
			"error": {
				"code": "range_not_satisfiable",
				"message": "The requested byte range is not satisfiable.",
				"fields": {},
			}
		}, status=416)
		for header in ("Content-Range", "Cache-Control"):
			if header in response:
				adapted[header] = response[header]
		return adapted
	return response


class LessonProgressView(JWTActiveEmployeeAPIView):
	def get(self, request, assignment_id, lesson_id):
		return _adapt_learning_response(
			_video_progress_operation(request, assignment_id, lesson_id),
		)

	def post(self, request, assignment_id, lesson_id):
		return _adapt_learning_response(
			_video_progress_operation(request, assignment_id, lesson_id),
		)


class TextLessonCompletionView(JWTActiveEmployeeAPIView):
	def post(self, request, assignment_id, lesson_id):
		try:
			progress = _complete_text_lesson_operation(request, assignment_id, lesson_id)
		except AssignmentLearningConflict as exc:
			raise LearningConflict(str(exc)) from exc
		except (ValidationError, IntegrityError, ValueError) as exc:
			raise serializers.ValidationError(str(exc)) from exc
		return Response(_progress_response(progress))


class VideoSessionStartView(JWTActiveEmployeeAPIView):
	def post(self, request, assignment_id, lesson_id):
		return _adapt_learning_response(
			_start_video_session_operation(request, assignment_id, lesson_id),
		)


class VideoSessionMediaView(JWTActiveEmployeeAPIView):
	def get(self, request, assignment_id, lesson_id, session_id):
		return _adapt_media_response(
			_video_media_operation(request, assignment_id, lesson_id, session_id),
		)

	def head(self, request, assignment_id, lesson_id, session_id):
		return _adapt_media_response(
			_video_media_operation(request, assignment_id, lesson_id, session_id),
		)


class VideoReplayMediaView(JWTActiveEmployeeAPIView):
	def get(self, request, assignment_id, lesson_id):
		return _adapt_media_response(
			_video_replay_media_operation(request, assignment_id, lesson_id),
		)

	def head(self, request, assignment_id, lesson_id):
		return self.get(request, assignment_id, lesson_id)


class VideoSessionEndView(JWTActiveEmployeeAPIView):
	def post(self, request, assignment_id, lesson_id, session_id):
		return _adapt_learning_response(
			_end_video_session_operation(request, assignment_id, lesson_id, session_id),
		)
