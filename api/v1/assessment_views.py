from collections.abc import Mapping
from decimal import InvalidOperation

from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.shortcuts import get_object_or_404
from django.utils.cache import add_never_cache_headers
from django.utils.translation import gettext as _, gettext_lazy
from rest_framework import serializers
from rest_framework.exceptions import APIException
from rest_framework.response import Response

from accounts.language_preferences import language_for_api, offers_content_language_metadata
from assessments import exam_services
from assessments.models import Assessment, AssessmentAttempt
from assessments.views import (
	AssessmentConflict,
	_assessment_state,
	_start_attempt_operation,
	_submit_attempt_operation,
)
from training.localization import approved_hindi_content
from training.models import TrainingAssignment, TrainingVersion
from training.progression import ModuleProgression

from .assessment_serializers import (
	AssessmentOverviewSerializer,
	AssessmentSubmissionSerializer,
	AttemptDetailSerializer,
	ExamAnswerSaveSerializer,
	ExamRevisionSerializer,
	RevisedAttemptDetailSerializer,
)
from .learning_views import JWTActiveEmployeeAPIView, LearningConflict


class ExamUpgradeRequired(APIException):
	status_code = 426
	default_code = "exam_upgrade_required"
	default_detail = gettext_lazy("Update the Android app to open this final assessment.")


def _supports_revised_exam(request):
	return request.headers.get("X-GN-Exam-Version") == "1"


def _require_exam_support(request):
	if not _supports_revised_exam(request):
		raise ExamUpgradeRequired


def _private_response(data, *, status=200):
	response = Response(data, status=status)
	add_never_cache_headers(response)
	return response


def _revised_response(attempt, *, status=200):
	# Keep the exact saved attempt revision, while reading fresh completion state.
	attempt.assignment.refresh_from_db()
	return _private_response(RevisedAttemptDetailSerializer(attempt).data, status=status)


def _revised_write(operation, *args, **kwargs):
	try:
		return operation(*args, **kwargs)
	except exam_services.ExamConflict as exc:
		raise LearningConflict(" ".join(exc.messages)) from exc
	except ValidationError as exc:
		raise serializers.ValidationError(exc.messages) from exc


def _employee_attempt(request, attempt_id):
	return get_object_or_404(
		AssessmentAttempt.objects.select_related("assessment__training_version", "assignment__certificate"),
		pk=attempt_id, assignment__employee=request.user.employee,
	)


class AssessmentListView(JWTActiveEmployeeAPIView):
	def get(self, request, assignment_id):
		assignment = get_object_or_404(
			TrainingAssignment.objects.select_related("training_version"),
			pk=assignment_id, employee=request.user.employee,
			training_version__status__in=(TrainingVersion.Status.PUBLISHED, TrainingVersion.Status.RETIRED),
		)
		if assignment.training_version.revised_final:
			exam_services.expire_due_attempts(assignment_id=assignment.pk)
			assignment.refresh_from_db()
		assessments = (
			Assessment.objects.filter(training_version_id=assignment.training_version_id)
			.select_related("module", "training_version").order_by("-kind", "module__position", "sequence", "pk")
		)
		progression = ModuleProgression.for_assignment(assignment)
		states = [_assessment_state(assignment, assessment, progression=progression) for assessment in assessments]
		preferred_language = language_for_api(request)
		translations = approved_hindi_content(assignment.training_version)
		return _private_response({
			"assignment_id": assignment.pk,
			"training_version_id": assignment.training_version_id,
			"assessments": AssessmentOverviewSerializer(
				states, many=True, context={
					"exam_supported": _supports_revised_exam(request), "language": preferred_language,
					"hindi_translation": translations,
					"include_language_metadata": offers_content_language_metadata(request, preferred_language),
				},
			).data,
		})


class AssessmentStartView(JWTActiveEmployeeAPIView):
	def post(self, request, assignment_id, assessment_id):
		assessment = get_object_or_404(
			Assessment.objects.select_related("training_version"),
			pk=assessment_id, training_version__assignments__pk=assignment_id,
			training_version__assignments__employee=request.user.employee,
		)
		if assessment.is_revised_final:
			_require_exam_support(request)
			if not isinstance(request.data, Mapping):
				raise serializers.ValidationError(_("Submit an examination start object."))
			if not isinstance(request.data, dict) or set(request.data) - {"content_language"}:
				raise serializers.ValidationError(_("Supply only the optional examination content language."))
			language = request.data.get("content_language", language_for_api(request))
			attempt, created = _revised_write(
				exam_services.start_attempt, request.user, assignment_id, assessment_id, content_language=language,
			)
			return _revised_response(attempt, status=201 if created else 200)
		try:
			attempt, created = _start_attempt_operation(request, assignment_id, assessment_id)
		except AssessmentConflict as exc:
			raise LearningConflict(str(exc)) from exc
		except ValidationError as exc:
			raise LearningConflict(" ".join(exc.messages)) from exc
		except IntegrityError as exc:
			raise LearningConflict(_("The attempt could not be started. Reload the assessment before retrying.")) from exc
		return _private_response(
			AttemptDetailSerializer(_employee_attempt(request, attempt.pk)).data,
			status=201 if created else 200,
		)


class AssessmentAttemptDetailView(JWTActiveEmployeeAPIView):
	def get(self, request, attempt_id):
		attempt = _employee_attempt(request, attempt_id)
		if attempt.assessment.is_revised_final:
			_require_exam_support(request)
			return _revised_response(_revised_write(exam_services.get_attempt, request.user, attempt_id))
		if attempt.status == AssessmentAttempt.Status.IN_PROGRESS:
			reason = ModuleProgression.for_assignment(attempt.assignment).assessment_reason(attempt.assessment)
			if reason:
				raise LearningConflict(_(reason))
		return _private_response(AttemptDetailSerializer(attempt).data)


class AssessmentSaveAnswersView(JWTActiveEmployeeAPIView):
	def post(self, request, attempt_id):
		attempt = _employee_attempt(request, attempt_id)
		if not attempt.assessment.is_revised_final:
			raise LearningConflict(_("This assessment does not support autosave."))
		_require_exam_support(request)
		serializer = ExamAnswerSaveSerializer(data=request.data)
		serializer.is_valid(raise_exception=True)
		return _revised_response(_revised_write(
			exam_services.save_answers, request.user, attempt_id, **serializer.validated_data,
		))


class AssessmentSubmitView(JWTActiveEmployeeAPIView):
	def post(self, request, attempt_id):
		# Resolve ownership even when the payload is malformed.
		attempt = _employee_attempt(request, attempt_id)
		if attempt.assessment.is_revised_final:
			_require_exam_support(request)
			serializer = ExamRevisionSerializer(data=request.data)
			serializer.is_valid(raise_exception=True)
			return _revised_response(_revised_write(
				exam_services.submit_attempt, request.user, attempt_id, **serializer.validated_data,
			))
		serializer = AssessmentSubmissionSerializer(data=request.data)
		serializer.is_valid(raise_exception=True)
		try:
			attempt = _submit_attempt_operation(request, attempt_id, serializer.validated_data["answers"])
		except AssessmentConflict as exc:
			raise LearningConflict(str(exc)) from exc
		except ValidationError as exc:
			raise serializers.ValidationError({"answers": exc.messages}) from exc
		except IntegrityError as exc:
			raise LearningConflict(_("The attempt could not be submitted. Reload its result before retrying.")) from exc
		except (InvalidOperation, ValueError) as exc:
			raise serializers.ValidationError(_("Invalid assessment answers.")) from exc
		return _private_response(AttemptDetailSerializer(_employee_attempt(request, attempt.pk)).data)
