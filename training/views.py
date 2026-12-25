import json
import mimetypes
import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation, ROUND_DOWN

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import BooleanField, Case, OuterRef, Prefetch, Subquery, Value, When, prefetch_related_objects
from django.http import Http404, HttpResponse, JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.utils.translation import get_language, gettext as _
from django.views.decorators.http import require_http_methods
from django.views.generic import CreateView, DetailView, FormView, ListView, UpdateView

from accounts.lifecycle_authorization import require_lifecycle_permission
from accounts.website_access import website_account_is_eligible
from audit.mixins import AuditedFormMixin
from audit.services import audit_snapshot, record_event
from notifications.models import Notification
from notifications.services import create_assignment_notification
from organization.models import Employee, JobRole
from organization.views import employee_scope

from .assignment_errors import is_duplicate_assignment
from .builder_services import (
	BuilderConflictError, builder_publication_revision, lock_builder_version,
	publish_locked_version, require_publication_revision,
)
from .forms import (LessonForm, ModuleForm, RoleTrainingAssignmentForm,
					RoleTrainingRequirementCreateForm, RoleTrainingRequirementUpdateForm,
					TrainingAssignmentForm, TrainingForm, TrainingVersionForm)
from .permissions import can_assign_company_training, can_assign_team_training
from .physical_services import learner_physical_status
from .prerequisites import lock_prerequisite_catalog, require_role_prerequisite_compatibility
from .progression import ModuleProgression
from .models import (Lesson, LessonProgress, Module, RoleTrainingRequirement, Training, TrainingAssignment,
					 TrainingVersion, VideoWatchSession, VIDEO_HEARTBEAT_TOLERANCE, load_video_durations)
from .video_uploads import OwnedVideoUpload, VideoStorageUnavailable


class ContentPermissionMixin(AuditedFormMixin, LoginRequiredMixin, PermissionRequiredMixin):
	raise_exception = True


ASSIGNMENT_MANAGE_PERMISSION = "training.add_trainingassignment"


def can_manage_assignments(user):
	return user.is_superuser or user.has_perm(ASSIGNMENT_MANAGE_PERMISSION)


def has_active_learner_identity(user):
	return (
		user.is_authenticated and user.is_active
		and Employee.objects.filter(user=user, is_active=True).exists()
	)


class AssignmentAccessMixin(LoginRequiredMixin):
	raise_exception = True

	def dispatch(self, request, *args, **kwargs):
		learner_access = (
			request.user.groups.filter(name__in=["Trainer", "Supervisor"]).exists()
			and has_active_learner_identity(request.user)
		)
		if not (can_manage_assignments(request.user) or request.user.groups.filter(name__in=["Manager", "Employee"]).exists() or learner_access):
			raise PermissionDenied
		return super().dispatch(request, *args, **kwargs)


def assignment_scope(user):
	if can_manage_assignments(user):
		return Employee.objects.all()
	return employee_scope(user)


# Longer gaps cannot establish continuous playback; the next observation only
# resets the position baseline. Clients must report progress at least every 30s.
VIDEO_HEARTBEAT_MAX_GAP = Decimal("30.0")


def _json_body(request):
	try:
		body = json.loads(request.body or "{}")
	except (TypeError, ValueError):
		raise ValidationError("Request body must be valid JSON.")
	if not isinstance(body, dict):
		raise ValidationError("Request body must be a JSON object.")
	return body


def _position(value, field_name="position"):
	if isinstance(value, bool) or value is None:
		raise ValidationError(f"{field_name} must be a number.")
	try:
		position = Decimal(str(value))
	except (InvalidOperation, ValueError):
		raise ValidationError(f"{field_name} must be a number.")
	if not position.is_finite():
		raise ValidationError(f"{field_name} must be finite.")
	return position


def _bounded_position(position, duration):
	if position < 0 or position > duration:
		raise ValidationError("Position must be within the video duration.")
	return position.quantize(Decimal("0.001"), rounding=ROUND_DOWN)


def _merge_ranges(ranges, new_interval=None):
	intervals = [(Decimal(str(start)), Decimal(str(end))) for start, end in ranges]
	if new_interval:
		intervals.append(tuple(Decimal(str(value)) for value in new_interval))
	intervals.sort(key=lambda interval: interval[0])
	merged = []
	for start, end in intervals:
		if not merged or start > merged[-1][1]:
			merged.append([start, end])
		else:
			merged[-1][1] = max(merged[-1][1], end)
	return [[float(start), float(end)] for start, end in merged]


def _playback_context(request, assignment_pk, lesson_pk):
	assignment = get_object_or_404(
		TrainingAssignment.objects.select_related("employee", "training_version"),
		pk=assignment_pk,
		employee__user=request.user,
	)
	if not assignment.employee.is_active:
		raise PermissionDenied("Inactive employees cannot access video progress.")
	if assignment.status not in (TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS):
		return None, None, JsonResponse({"error": "This assignment does not accept progress."}, status=409)
	lesson = get_object_or_404(
		Lesson.objects.select_related("module"),
		pk=lesson_pk,
		module__training_version_id=assignment.training_version_id,
	)
	if lesson.content_type != Lesson.ContentType.VIDEO:
		return None, None, JsonResponse({"error": "Video progress requires a video lesson."}, status=400)
	error = _module_playback_conflict(assignment, lesson)
	if error:
		return None, None, error
	return assignment, lesson, None


def _module_playback_conflict(assignment, lesson):
	reason = ModuleProgression.for_assignment(assignment).module_reason(lesson.module_id)
	if reason:
		return JsonResponse({"error": _(reason)}, status=409)
	return None


def can_replay_completed_video(assignment, lesson, progress, *, progression=None):
	"""Presentation capability; media requests independently recheck ownership."""
	eligible = bool(
		lesson and progress and progress.completed_at
		and assignment.training_version.status in (
			TrainingVersion.Status.PUBLISHED, TrainingVersion.Status.RETIRED,
		)
		and lesson.content_type == Lesson.ContentType.VIDEO and lesson.video_file
		and lesson.module.training_version_id == assignment.training_version_id
		and progress.assignment_id == assignment.pk and progress.lesson_id == lesson.pk
	)
	if not eligible:
		return False
	if assignment.status == TrainingAssignment.Status.COMPLETED:
		return True
	if assignment.status in (TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS):
		progression = progression or ModuleProgression.for_assignment(assignment)
		return bool(progression.module_reason(lesson.module_id))
	return False


@require_http_methods(["GET", "HEAD"])
@login_required
def video_replay_media(request, assignment_pk, lesson_pk):
	return _video_replay_media_operation(request, assignment_pk, lesson_pk)


def _video_replay_media_operation(request, assignment_pk, lesson_pk):
	# A replay is an authorized read, never a progress-tracking session.
	if not request.user.is_authenticated or not request.user.is_active:
		raise PermissionDenied
	assignment = get_object_or_404(
		TrainingAssignment.objects.select_related("employee", "training_version"),
		pk=assignment_pk, employee__user=request.user,
	)
	if not assignment.employee.is_active:
		raise PermissionDenied("Inactive employees cannot replay videos.")
	lesson = get_object_or_404(
		Lesson.objects.select_related("module"),
		pk=lesson_pk, module__training_version_id=assignment.training_version_id,
	)
	progress = LessonProgress.objects.filter(assignment=assignment, lesson=lesson).first()
	if not can_replay_completed_video(assignment, lesson, progress):
		raise Http404
	response = _stream_lesson_video(request, lesson)
	response["X-Playback-Mode"] = "read-only-replay"
	return response


@require_http_methods(["GET", "HEAD"])
@login_required
def video_media(request, assignment_pk, lesson_pk, session_pk):
	return _video_media_operation(request, assignment_pk, lesson_pk, session_pk)


def _video_media_operation(request, assignment_pk, lesson_pk, session_pk):
	assignment, lesson, error = _playback_context(request, assignment_pk, lesson_pk)
	if error:
		return error
	get_object_or_404(
		VideoWatchSession,
		pk=session_pk,
		assignment=assignment,
		lesson=lesson,
		ended_at__isnull=True,
		updated_at__gte=timezone.now() - timedelta(seconds=float(VIDEO_HEARTBEAT_MAX_GAP)),
	)
	return _stream_lesson_video(request, lesson)


def _stream_lesson_video(request, lesson):
	# Call only after the tracked-session or completed-replay authorization check.
	# The storage key is server-owned; no client path or filename is accepted.
	if not lesson.video_file:
		raise Http404
	try:
		size = lesson.video_file.size
		media = lesson.video_file.open("rb")
	except (OSError, ValueError):
		raise Http404 from None
	if size <= 0:
		media.close()
		raise Http404

	start, end = 0, size - 1
	range_header = request.headers.get("Range")
	if range_header is not None:
		match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header) if len(range_header) <= 100 else None
		if match and (match.group(1) or match.group(2)):
			try:
				if match.group(1):
					start = int(match.group(1))
					end = min(int(match.group(2)), size - 1) if match.group(2) else size - 1
				else:
					start = max(0, size - int(match.group(2)))
			except ValueError:
				match = None
		if not match or start >= size or end < start:
			media.close()
			response = HttpResponse(status=416)
			response["Content-Range"] = f"bytes */{size}"
			response["Cache-Control"] = "private, no-store"
			return response

	content_type = mimetypes.guess_type(lesson.video_file.name)[0] or "application/octet-stream"
	if not content_type.startswith("video/"):
		content_type = "application/octet-stream"
	if request.method == "HEAD":
		media.close()
		response = HttpResponse(content_type=content_type, status=206 if range_header else 200)
	else:
		def chunks():
			try:
				media.seek(start)
				remaining = end - start + 1
				while remaining:
					chunk = media.read(min(64 * 1024, remaining))
					if not chunk:
						break
					remaining -= len(chunk)
					yield chunk
			finally:
				media.close()

		response = StreamingHttpResponse(chunks(), content_type=content_type, status=206 if range_header else 200)
		response._resource_closers.append(media.close)
	response["Accept-Ranges"] = "bytes"
	response["Content-Length"] = str(end - start + 1)
	response["Cache-Control"] = "private, no-store"
	if range_header:
		response["Content-Range"] = f"bytes {start}-{end}/{size}"
	return response


def _lock_playback_assignment(assignment):
	# Match TrainingAssignment.save() lock order before serializing progress writes.
	employee = Employee.objects.select_for_update().get(pk=assignment.employee_id)
	TrainingVersion.objects.select_for_update().get(pk=assignment.training_version_id)
	assignment = TrainingAssignment.objects.select_for_update().get(pk=assignment.pk)
	if not employee.is_active:
		raise PermissionDenied("Inactive employees cannot access video progress.")
	return assignment


def _progress_response(progress, session=None):
	duration = progress.lesson.playback_duration_seconds
	return {
		"progress_id": progress.pk,
		"resume_position": float(_verified_resume_position(progress)),
		"watched_ranges": progress.playback_ranges,
		"playback_duration_seconds": float(duration) if duration is not None else None,
		"recovery_position": _recovery_position(progress),
		"watched_seconds": float(progress.watched_seconds),
		"progress_percent": float(progress.progress_percent),
		"completed": progress.completed_at is not None,
		"completed_at": progress.completed_at.isoformat() if progress.completed_at else None,
		"session_id": session.pk if session else None,
	}


def _verified_resume_position(progress):
	duration = progress.lesson.playback_duration_seconds
	if duration is None:
		return progress.last_position_seconds
	position = min(progress.last_position_seconds, duration)
	return position if progress.completed_at else min(position, _covered_prefix(progress))


def _covered_prefix(progress):
	verified_end = Decimal("0")
	for start, end in progress.playback_ranges:
		if Decimal(str(start)) > verified_end:
			break
		verified_end = max(verified_end, Decimal(str(end)))
	return verified_end


def _recovery_position(progress):
	if progress.completed_at or progress.lesson.playback_duration_seconds is None:
		return None
	# Start just inside verified coverage so native seek rounding cannot leave a gap.
	return float(max(Decimal(0), _covered_prefix(progress) - 1))


def _video_position(lesson, position):
	duration = lesson.playback_duration_seconds
	# Decimal observations use a millisecond grid. A native clock may expose the
	# final partial millisecond, but cannot establish coverage beyond that grid.
	if duration != lesson.video_duration_seconds and duration < position <= duration + Decimal("0.001"):
		position = duration
	return _bounded_position(position, duration)


def _apply_observed_position(progress, session, position, now, *, seek=False):
	duration = progress.lesson.playback_duration_seconds
	position = _video_position(progress.lesson, position)
	previous_position = min(duration, Decimal(str(
		session.ending_position_seconds if session.ending_position_seconds is not None else session.starting_position_seconds
	)))
	# updated_at is written after the observed position was captured.
	last_observed_at = min(session.updated_at, progress.last_accessed_at)
	elapsed = max(Decimal("0"), Decimal(str((now - last_observed_at).total_seconds())))
	session_elapsed = max(Decimal("0"), Decimal(str((now - session.started_at).total_seconds())))
	# Accepted movement spends the session's one-time jitter allowance, including replay.
	remaining_budget = max(Decimal("0"), session_elapsed + VIDEO_HEARTBEAT_TOLERANCE - session.active_watch_seconds)
	# Idle time must not replenish jitter credit on later rapid requests.
	session_tolerance = max(Decimal("0"), VIDEO_HEARTBEAT_TOLERANCE - session.active_watch_seconds)
	interval = None
	advance = position - previous_position
	if (not seek and elapsed <= VIDEO_HEARTBEAT_MAX_GAP
			and 0 < advance <= elapsed + session_tolerance
			and advance <= remaining_budget):
		candidate = _merge_ranges(progress.playback_ranges, (previous_position, position))
		candidate_seconds = sum((Decimal(str(end)) - Decimal(str(start)) for start, end in candidate), Decimal("0"))
		lesson_elapsed = max(Decimal("0"), Decimal(str((now - progress.started_at).total_seconds())))
		new_unique_seconds = candidate_seconds - progress.watched_seconds
		remaining_unique_budget = max(
			Decimal("0"), lesson_elapsed + VIDEO_HEARTBEAT_TOLERANCE - progress.watched_seconds
		)
		# Share the latest observation budget across sessions, so opening another
		# session cannot spend time or jitter already consumed by this lesson.
		observed_elapsed = max(Decimal("0"), Decimal(str((now - progress.last_accessed_at).total_seconds())))
		remaining_unique_budget = min(
			remaining_unique_budget,
			observed_elapsed + max(Decimal("0"), VIDEO_HEARTBEAT_TOLERANCE - progress.watched_seconds),
		)
		if new_unique_seconds <= remaining_unique_budget:
			interval = (previous_position, position)
			session.active_watch_seconds += min(advance, elapsed).quantize(
				Decimal("0.001"), rounding=ROUND_DOWN,
			)
	progress.watched_ranges = _merge_ranges(progress.watched_ranges, interval)
	progress.last_position_seconds = position
	progress.last_accessed_at = now
	# While open, this is the session's last observed position; on end, it is final.
	session.ending_position_seconds = position
	if interval and progress.completed_at is None and progress.progress_percent >= progress.lesson.minimum_watch_percent:
		progress.completed_at = now


def _video_progress_operation(request, assignment_pk, lesson_pk):
	assignment, lesson, error = _playback_context(request, assignment_pk, lesson_pk)
	if error:
		return error
	if request.method == "GET":
		progress = LessonProgress.objects.filter(assignment=assignment, lesson=lesson).first()
		if progress is None:
			return JsonResponse({
				"resume_position": 0.0,
				"watched_ranges": [],
				"playback_duration_seconds": float(lesson.playback_duration_seconds),
				"recovery_position": 0.0,
				"watched_seconds": 0.0,
				"progress_percent": 0.0,
				"completed": False,
				"completed_at": None,
				"session_id": None,
			})
		progress.lesson = lesson
		return JsonResponse(_progress_response(progress))
	if request.method != "POST":
		return JsonResponse({"error": "Only GET and POST are supported."}, status=405)
	try:
		body = _json_body(request)
		session_id = body.get("session_id")
		if type(session_id) is not int or session_id <= 0:
			raise ValidationError("session_id must be a positive integer.")
		position = _position(body.get("position"))
		seek = body.get("seek", False)
		if not isinstance(seek, bool):
			raise ValidationError("seek must be a boolean.")
		with transaction.atomic():
			assignment = _lock_playback_assignment(assignment)
			if assignment.status not in (TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS):
				return JsonResponse({"error": "This assignment does not accept progress."}, status=409)
			error = _module_playback_conflict(assignment, lesson)
			if error:
				return error
			progress = LessonProgress.objects.select_for_update().filter(
				assignment=assignment, lesson=lesson).first()
			was_completed = bool(progress and progress.completed_at)
			session = get_object_or_404(
				VideoWatchSession.objects.select_for_update(),
				pk=session_id,
				assignment=assignment,
				lesson=lesson,
				ended_at__isnull=True,
			)
			if progress is None:
				now = timezone.now()
				progress = LessonProgress(
					assignment=assignment,
					lesson=lesson,
					started_at=now,
					last_accessed_at=now,
					last_position_seconds=session.starting_position_seconds,
				)
			else:
				now = timezone.now()
			progress.lesson = lesson
			_apply_observed_position(progress, session, position, now, seek=seek)
			progress.save()
			session.save()
			if not was_completed and progress.completed_at:
				record_event(
					request.user,
					"training.lessonprogress.completed",
					progress,
					after={
						"assignment_id": assignment.pk,
						"lesson_id": lesson.pk,
						"completed_at": progress.completed_at.isoformat(),
					},
				)
			if assignment.status == TrainingAssignment.Status.ASSIGNED:
				assignment.status = TrainingAssignment.Status.IN_PROGRESS
				assignment.started_at = now
				assignment.save()
		return JsonResponse(_progress_response(progress, session))
	except (ValidationError, IntegrityError, ValueError) as exc:
		return JsonResponse({"error": str(exc)}, status=400)


@login_required
def video_progress(request, assignment_pk, lesson_pk):
	return _video_progress_operation(request, assignment_pk, lesson_pk)


@require_http_methods(["POST"])
@login_required
def start_video_session(request, assignment_pk, lesson_pk):
	return _start_video_session_operation(request, assignment_pk, lesson_pk)


def _start_video_session_operation(request, assignment_pk, lesson_pk):
	assignment, lesson, error = _playback_context(request, assignment_pk, lesson_pk)
	if error:
		return error
	try:
		body = _json_body(request)
		requested_position = body.get("position")
		session_identifier = body.get("session_identifier", "")
		device_identifier = body.get("device_identifier", "")
		for field_name, value in (
			("session_identifier", session_identifier),
			("device_identifier", device_identifier),
		):
			if not isinstance(value, str) or len(value) > 128:
				raise ValidationError(f"{field_name} must be a string of at most 128 characters.")
		with transaction.atomic():
			assignment = _lock_playback_assignment(assignment)
			if assignment.status not in (TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS):
				return JsonResponse({"error": "This assignment does not accept progress."}, status=409)
			error = _module_playback_conflict(assignment, lesson)
			if error:
				return error
			progress = LessonProgress.objects.select_for_update().filter(
				assignment=assignment, lesson=lesson).first()
			if progress is not None:
				progress.lesson = lesson
			if requested_position is None:
				requested_position = _verified_resume_position(progress) if progress else 0
			position = _video_position(lesson, _position(requested_position, "position"))
			now = timezone.now()
			session = VideoWatchSession(
				assignment=assignment,
				lesson=lesson,
				started_at=now,
				starting_position_seconds=position,
				ending_position_seconds=position,
				session_identifier=session_identifier,
				device_identifier=device_identifier,
			)
			session.save()
			if progress is None:
				progress = LessonProgress(
					assignment=assignment,
					lesson=lesson,
					started_at=now,
					last_accessed_at=now,
					last_position_seconds=position,
				)
			else:
				progress.last_position_seconds = position
				progress.last_accessed_at = now
			progress.save()
			if assignment.status == TrainingAssignment.Status.ASSIGNED:
				assignment.status = TrainingAssignment.Status.IN_PROGRESS
				assignment.started_at = now
				assignment.save()
			record_event(
				request.user,
				"training.videowatchsession.started",
				session,
				after={
					"assignment_id": assignment.pk,
					"lesson_id": lesson.pk,
					"session_id": session.pk,
					"started_at": session.started_at.isoformat(),
				},
			)
		return JsonResponse(_progress_response(progress, session), status=201)
	except (ValidationError, IntegrityError, ValueError) as exc:
		return JsonResponse({"error": str(exc)}, status=400)


@require_http_methods(["POST"])
@login_required
def end_video_session(request, assignment_pk, lesson_pk, session_pk):
	return _end_video_session_operation(request, assignment_pk, lesson_pk, session_pk)


def _end_video_session_operation(request, assignment_pk, lesson_pk, session_pk):
	assignment, lesson, error = _playback_context(request, assignment_pk, lesson_pk)
	if error:
		return error
	try:
		body = _json_body(request)
		position = _position(body.get("position"))
		completed_normally = body.get("completed_normally", False)
		if not isinstance(completed_normally, bool):
			raise ValidationError("completed_normally must be a boolean.")
		seek = body.get("seek", False)
		if not isinstance(seek, bool):
			raise ValidationError("seek must be a boolean.")
		with transaction.atomic():
			assignment = _lock_playback_assignment(assignment)
			if assignment.status not in (TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS):
				return JsonResponse({"error": "This assignment does not accept progress."}, status=409)
			error = _module_playback_conflict(assignment, lesson)
			if error:
				return error
			progress = LessonProgress.objects.select_for_update().filter(
				assignment=assignment, lesson=lesson).first()
			was_completed = bool(progress and progress.completed_at)
			session = get_object_or_404(
				VideoWatchSession.objects.select_for_update(),
				pk=session_pk,
				assignment=assignment,
				lesson=lesson,
				ended_at__isnull=True,
			)
			if progress is None:
				now = timezone.now()
				progress = LessonProgress(
					assignment=assignment,
					lesson=lesson,
					started_at=now,
					last_accessed_at=now,
					last_position_seconds=session.starting_position_seconds,
				)
			else:
				now = timezone.now()
			progress.lesson = lesson
			_apply_observed_position(progress, session, position, now, seek=seek)
			progress.save()
			session.ended_at = now
			session.completed_normally = completed_normally
			session.save()
			if not was_completed and progress.completed_at:
				record_event(
					request.user,
					"training.lessonprogress.completed",
					progress,
					after={
						"assignment_id": assignment.pk,
						"lesson_id": lesson.pk,
						"completed_at": progress.completed_at.isoformat(),
					},
				)
			record_event(
				request.user,
				"training.videowatchsession.ended",
				session,
				after={
					"assignment_id": assignment.pk,
					"lesson_id": lesson.pk,
					"session_id": session.pk,
					"ended_at": session.ended_at.isoformat(),
					"completed_normally": session.completed_normally,
				},
			)
		return JsonResponse(_progress_response(progress, session))
	except (ValidationError, IntegrityError, ValueError) as exc:
		return JsonResponse({"error": str(exc)}, status=400)


@require_http_methods(["POST"])
@login_required
def complete_text_lesson(request, assignment_pk, lesson_pk):
	try:
		_complete_text_lesson_operation(request, assignment_pk, lesson_pk)
	except AssignmentLearningConflict as exc:
		return HttpResponse(str(exc), status=409)
	except (ValidationError, IntegrityError, ValueError) as exc:
		return HttpResponse(str(exc), status=400)
	return redirect(reverse("training:assignment-detail", kwargs={"pk": assignment_pk}) + f"?lesson={lesson_pk}")


class AssignmentLearningConflict(Exception):
	pass


def _complete_text_lesson_operation(request, assignment_pk, lesson_pk):
	assignment = get_object_or_404(
		TrainingAssignment.objects.select_related("employee", "training_version"),
		pk=assignment_pk,
		employee__user=request.user,
	)
	lesson = get_object_or_404(
		Lesson,
		pk=lesson_pk,
		module__training_version_id=assignment.training_version_id,
		content_type=Lesson.ContentType.TEXT,
	)
	with transaction.atomic():
		assignment = _lock_playback_assignment(assignment)
		progress = LessonProgress.objects.select_for_update().filter(
			assignment=assignment, lesson=lesson,
		).first()
		if assignment.status == TrainingAssignment.Status.COMPLETED and progress and progress.completed_at:
			return progress
		if assignment.status not in (TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS):
			raise AssignmentLearningConflict("This assignment does not accept progress.")
		reason = ModuleProgression.for_assignment(assignment).module_reason(lesson.module_id)
		if reason:
			if progress and progress.completed_at:
				return progress
			raise AssignmentLearningConflict(_(reason))
		if not progress or not progress.completed_at:
			now = timezone.now()
			if progress is None:
				progress = LessonProgress(
					assignment=assignment, lesson=lesson,
					started_at=now, last_accessed_at=now, completed_at=now,
				)
			else:
				progress.last_accessed_at = now
				progress.completed_at = now
			progress.save()
			record_event(
				request.user, "training.lessonprogress.completed", progress,
				after={"assignment_id": assignment.pk, "lesson_id": lesson.pk,
					"completed_at": progress.completed_at.isoformat()},
			)
		if assignment.status == TrainingAssignment.Status.ASSIGNED:
			assignment.status = TrainingAssignment.Status.IN_PROGRESS
			assignment.started_at = timezone.now()
			assignment.save()
		from assessments.views import _try_complete_assignment
		_try_complete_assignment(assignment, actor=request.user)
	return progress


def _with_assignment_overdue(queryset):
	from reports.queries import overdue_condition

	return queryset.annotate(is_overdue=Case(
		When(overdue_condition(timezone.now()), then=Value(True)),
		default=Value(False),
		output_field=BooleanField(),
	))


class TrainingAssignmentListView(AssignmentAccessMixin, ListView):
	model = TrainingAssignment
	template_name = "training/assignment_list.html"
	context_object_name = "assignments"

	def get_queryset(self):
		# The default learner list requires the same identity as explicit personal scope.
		if self.request.GET.get("scope") == "mine" or not (
			can_manage_assignments(self.request.user)
			or self.request.user.groups.filter(name="Manager").exists()
		):
			if not has_active_learner_identity(self.request.user):
				raise PermissionDenied
			employees = Employee.objects.filter(user=self.request.user, is_active=True)
		else:
			employees = assignment_scope(self.request.user)
		queryset = TrainingAssignment.objects.select_related(
			"employee", "training_version__training", "department_at_assignment", "job_role_at_assignment"
		).filter(employee__in=employees).order_by("due_at", "pk")
		return _with_assignment_overdue(queryset)

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		context["personal_assignments"] = (
			self.request.GET.get("scope") == "mine"
			or not (can_manage_assignments(self.request.user) or self.request.user.groups.filter(name="Manager").exists())
		)
		context["can_assign_training"] = not context["personal_assignments"] and (
			can_assign_company_training(self.request.user) or can_assign_team_training(self.request.user)
		)
		return context


class TrainingAssignmentDetailView(AssignmentAccessMixin, DetailView):
	model = TrainingAssignment
	template_name = "training/assignment_detail.html"
	context_object_name = "assignment"

	def get_queryset(self):
		queryset = TrainingAssignment.objects.select_related(
			"employee", "training_version__training", "department_at_assignment", "job_role_at_assignment",
			"role_requirement", "assigned_by"
		).filter(employee__in=assignment_scope(self.request.user))
		return _with_assignment_overdue(queryset)

	def render_to_response(self, context, **response_kwargs):
		if context.get("selected_locked_reason"):
			response_kwargs["status"] = 409
		response = super().render_to_response(context, **response_kwargs)
		if context.get("physical_progress") is not None or context.get("can_learn"):
			add_never_cache_headers(response)
		return response

	@staticmethod
	def management_progress(assignment):
		"""Read stored results for the already-scoped assignment; never start learning."""
		from assessments.models import Assessment, AssessmentAttempt
		from certifications.models import Certificate

		modules = Module.objects.filter(training_version=assignment.training_version).only(
			"id", "title", "position", "training_version_id",
		).prefetch_related(Prefetch("lessons", queryset=Lesson.objects.only(
			"id", "module_id", "title", "position", "content_type", "is_required",
			"video_duration_seconds", "video_checksum", "minimum_watch_percent",
		))).order_by("position", "pk")
		modules = list(modules)
		load_video_durations(lesson for module in modules for lesson in module.lessons.all())
		progress_by_lesson = {
			progress.lesson_id: progress
			for progress in LessonProgress.objects.filter(
				assignment=assignment, lesson__module__training_version=assignment.training_version,
			).only("lesson_id", "completed_at", "watched_ranges")
		}
		module_items = []
		for module in modules:
			lessons = []
			for lesson in module.lessons.all():
				progress = progress_by_lesson.get(lesson.pk)
				if progress is not None:
					progress.lesson = lesson
				lessons.append({
					"title": lesson.title, "content_type": lesson.content_type,
					"type_label": lesson.get_content_type_display(), "is_required": lesson.is_required,
					"completed_at": progress.completed_at if progress else None,
					"status": "Completed" if progress and progress.completed_at else (
						"In progress" if progress else "Not started"
					),
					"coverage_percent": progress.progress_percent if progress else Decimal(0),
					"display_percent": progress.display_percent if progress else 0,
					"watched_seconds": progress.watched_seconds if progress else Decimal(0),
					"duration_seconds": lesson.playback_duration_seconds,
					"minimum_watch_percent": lesson.minimum_watch_percent,
				})
			module_items.append({
				"title": module.title, "lessons": lessons, "lesson_count": len(lessons),
				"completed_count": sum(bool(lesson["completed_at"]) for lesson in lessons),
			})

		latest_attempts = {}
		for attempt in AssessmentAttempt.objects.filter(
			assignment=assignment, assessment__training_version=assignment.training_version,
		).only(
			"assessment_id", "attempt_number", "status", "passed", "score_points",
			"maximum_points", "submitted_at",
		).order_by("assessment_id", "-attempt_number", "-pk"):
			latest_attempts.setdefault(attempt.assessment_id, attempt)
		assessment_items = []
		for assessment in Assessment.objects.filter(training_version=assignment.training_version).only(
			"id", "title", "kind", "is_required", "sequence",
		).order_by("kind", "sequence", "pk"):
			attempt = latest_attempts.get(assessment.pk)
			assessment_items.append({
				"title": assessment.title, "kind": assessment.get_kind_display(),
				"is_required": assessment.is_required,
				"status": attempt.get_status_display() if attempt else "Not attempted",
				"attempt_number": attempt.attempt_number if attempt else None,
				"has_score": bool(attempt and attempt.status in (
					AssessmentAttempt.Status.SUBMITTED, AssessmentAttempt.Status.EXPIRED,
				)),
				"passed": attempt.passed if attempt else None,
				"score_points": attempt.score_points if attempt else None,
				"maximum_points": attempt.maximum_points if attempt else None,
				"submitted_at": attempt.submitted_at if attempt else None,
			})
		try:
			certificate = assignment.certificate
		except Certificate.DoesNotExist:
			certificate = None
		return {
			"modules": module_items, "assessments": assessment_items,
			"certificate_status": ("Revoked" if certificate.revoked_at else "Issued") if certificate else "Not issued",
			"certificate_issued_at": certificate.issued_at if certificate else None,
			"certificate_revoked_at": certificate.revoked_at if certificate else None,
		}

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		assignment = self.object
		lesson_id = self.request.GET.get("lesson")
		can_learn = (
			assignment.employee.user_id == self.request.user.pk
			and assignment.employee.is_active
			and assignment.training_version.status in (
				TrainingVersion.Status.PUBLISHED, TrainingVersion.Status.RETIRED,
			)
			and assignment.status != TrainingAssignment.Status.CANCELLED
		)
		if not can_learn:
			if lesson_id is not None:
				raise Http404
			if assignment.employee.user_id == self.request.user.pk and assignment.employee.is_active:
				context["assessment_items"] = [
					{"assessment": assessment} for assessment in assignment.training_version.assessments.all()
				]
			user = self.request.user
			if user.is_authenticated and user.is_active and (
				can_manage_assignments(user) or (
					user.groups.filter(name="Manager").exists() and has_active_learner_identity(user)
				)
			):
				context["management_progress"] = self.management_progress(assignment)
				if assignment.training_version.status in (
					TrainingVersion.Status.PUBLISHED, TrainingVersion.Status.RETIRED,
				):
					context["physical_progress"] = learner_physical_status(assignment)
			return context
		from certifications.services import assignment_certificate_status
		from .localization import approved_hindi_content

		version = assignment.training_version
		hindi_requested = (get_language() or "en").split("-")[0] == "hi"
		translation = approved_hindi_content(version) if hindi_requested else None
		context.update(
			can_learn=True,
			physical_progress=learner_physical_status(assignment),
			learning_translation={
				key: value for key, value in translation.items()
				if not key.endswith((".evaluation_criteria", ".practical_evaluation_criteria"))
			} if translation else None,
			hindi_content_unavailable=hindi_requested and translation is None,
		)
		if version.uses_premium_certificate and assignment.status == TrainingAssignment.Status.COMPLETED:
			context["certificate_availability"] = assignment_certificate_status(assignment)

		from assessments.models import Assessment, AssessmentAttempt
		modules = list(Module.objects.filter(training_version=assignment.training_version).prefetch_related("lessons"))
		lessons = [lesson for module in modules for lesson in module.lessons.all()]
		load_video_durations(lessons)
		progress_by_lesson = {
			progress.lesson_id: progress
			for progress in LessonProgress.objects.filter(assignment=assignment).select_related("lesson")
		}
		progression = ModuleProgression.for_assignment(assignment)
		lesson_reasons = {
			lesson.pk: progression.lesson_reason(lesson, progress_by_lesson.get(lesson.pk))
			for lesson in lessons
		}
		assessments = list(version.assessments.all().order_by("sequence", "pk"))
		passed_ids = set()
		in_progress_ids = set()
		pending_review_ids = set()
		for assessment_id, status, passed in AssessmentAttempt.objects.filter(
			assignment=assignment,
		).values_list("assessment_id", "status", "passed"):
			if passed:
				passed_ids.add(assessment_id)
			if status == AssessmentAttempt.Status.IN_PROGRESS:
				in_progress_ids.add(assessment_id)
			elif status == AssessmentAttempt.Status.PENDING_REVIEW:
				pending_review_ids.add(assessment_id)
		assessment_items = [
			{
				"assessment": assessment,
				"blocking_reason": progression.assessment_reason(assessment),
				"passed": assessment.pk in passed_ids,
				"in_progress": assessment.pk in in_progress_ids,
				"pending_review": assessment.pk in pending_review_ids,
			}
			for assessment in assessments
		]
		quizzes_by_module = {}
		final_assessments = []
		for item in assessment_items:
			assessment = item["assessment"]
			if assessment.kind == Assessment.Kind.QUIZ and assessment.module_id:
				quizzes_by_module.setdefault(assessment.module_id, []).append(item)
			else:
				final_assessments.append(item)
		if lesson_id is not None:
			try:
				selected_id = int(lesson_id)
			except (TypeError, ValueError):
				raise Http404 from None
			if not any(lesson.pk == selected_id for lesson in lessons):
				raise Http404
		else:
			selected_id = next((lesson.pk for lesson in lessons if not lesson_reasons[lesson.pk]), None)

		module_items = []
		selected_lesson = None
		selected_module_index = None
		previous_lesson = None
		next_lesson = None
		next_module_lesson = None
		current_module_quiz = None
		next_final_assessment = None
		for module_index, module in enumerate(modules):
			items = []
			completed_count = 0
			for lesson in module.lessons.all():
				progress = progress_by_lesson.get(lesson.pk)
				if progress is not None:
					progress.lesson = lesson
				if progress and progress.completed_at:
					completed_count += 1
				reason = lesson_reasons[lesson.pk]
				items.append({"lesson": lesson, "progress": progress, "blocking_reason": reason})
				if lesson.pk == selected_id:
					if reason:
						context["selected_locked_reason"] = reason
					else:
						selected_lesson = lesson
						selected_module_index = module_index
						context["selected_progress"] = progress
			module_quizzes = quizzes_by_module.get(module.pk, [])
			module_items.append({
				"module": module,
				"lessons": items,
				"quizzes": module_quizzes,
				"completed_count": completed_count,
				"total_count": len(items),
				"blocking_reason": progression.module_reason(module.pk),
			})
		if selected_lesson and selected_module_index is not None:
			index = next(idx for idx, lesson in enumerate(lessons) if lesson.pk == selected_lesson.pk)
			previous_lesson = lessons[index - 1] if index else None
			if previous_lesson and lesson_reasons[previous_lesson.pk]:
				previous_lesson = None
			current_module = module_items[selected_module_index]
			mod_lessons = [entry["lesson"] for entry in current_module["lessons"]]
			mod_idx = next(idx for idx, lesson in enumerate(mod_lessons) if lesson.pk == selected_lesson.pk)
			if mod_idx + 1 < len(mod_lessons):
				candidate = mod_lessons[mod_idx + 1]
				if not lesson_reasons[candidate.pk]:
					next_lesson = candidate
			else:
				if current_module["quizzes"]:
					current_module_quiz = next(
						(q for q in current_module["quizzes"] if q["assessment"].is_required and not q["passed"]),
						next(
							(q for q in current_module["quizzes"] if not q["passed"]),
							current_module["quizzes"][0],
						),
					)
				if selected_module_index + 1 < len(module_items):
					next_mod_lessons = module_items[selected_module_index + 1]["lessons"]
					if next_mod_lessons:
						candidate = next_mod_lessons[0]["lesson"]
						if not lesson_reasons[candidate.pk]:
							next_module_lesson = candidate
				elif final_assessments:
					next_final_assessment = final_assessments[0]
		context.update({
			"module_items": module_items,
			"selected_lesson": selected_lesson,
			"previous_lesson": previous_lesson,
			"next_lesson": next_lesson,
			"next_module_lesson": next_module_lesson,
			"current_module_quiz": current_module_quiz,
			"next_final_assessment": next_final_assessment,
			"final_assessments": final_assessments,
			"can_record_progress": bool(selected_lesson and not progression.module_reason(selected_lesson.module_id)) and assignment.status in (
				TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS,
			),
			"can_replay_video": can_replay_completed_video(
				assignment, selected_lesson, context.get("selected_progress"), progression=progression,
			),
			"assessment_items": assessment_items,
			"completed_lessons_count": sum(1 for lesson in lessons if progress_by_lesson.get(lesson.pk) and progress_by_lesson[lesson.pk].completed_at),
			"total_lessons_count": len(lessons),
		})
		return context


def _locked_assignment_exists(employee_id, version_id):
	return TrainingAssignment.objects.select_for_update().filter(
		employee_id=employee_id, training_version_id=version_id,
	).exists()


class TrainingAssignmentCreateView(AuditedFormMixin, LoginRequiredMixin, PermissionRequiredMixin, CreateView):
	permission_required = ASSIGNMENT_MANAGE_PERMISSION
	raise_exception = True
	form_class = TrainingAssignmentForm
	template_name = "training/assignment_form.html"

	def has_permission(self):
		return can_assign_company_training(self.request.user) or can_assign_team_training(self.request.user)

	def get_form_kwargs(self):
		kwargs = super().get_form_kwargs()
		kwargs["user"] = self.request.user
		return kwargs

	def get_initial(self):
		initial = super().get_initial()
		employee_id = self.request.GET.get("employee", "")
		if employee_id.isascii() and employee_id.isdigit() and len(employee_id) <= 19:
			initial["employee"] = employee_id
		return initial

	@transaction.atomic
	def form_valid(self, form):
		try:
			self.object = form.save(assigned_by=self.request.user)
		except ValidationError as exc:
			if hasattr(exc, "error_dict"):
				for field, errors in exc.error_dict.items():
					form.add_error(field if field in form.fields else None, errors)
			else:
				form.add_error(None, exc)
			return self.form_invalid(form)
		except IntegrityError as exc:
			if not is_duplicate_assignment(exc) or not _locked_assignment_exists(
				form.cleaned_data["employee"].pk, form.cleaned_data["training_version"].pk,
			):
				raise
			form.add_error(None, "This employee already has an assignment for that training version.")
			return self.form_invalid(form)
		record_event(
			self.request.user,
			"training.trainingassignment.created",
			self.object,
			after=audit_snapshot(self.object),
		)
		return redirect("training:assignment-detail", pk=self.object.pk)


class RoleTrainingRequirementListView(ContentPermissionMixin, ListView):
	permission_required = ASSIGNMENT_MANAGE_PERMISSION
	model = RoleTrainingRequirement
	template_name = "training/role_requirement_list.html"
	context_object_name = "requirements"

	def get_queryset(self):
		return RoleTrainingRequirement.objects.select_related(
			"job_role", "training_version__training",
		).order_by("job_role__name", "training_version__training__catalog_title", "training_version__version_number")


class RoleTrainingRequirementCreateView(ContentPermissionMixin, CreateView):
	permission_required = ASSIGNMENT_MANAGE_PERMISSION
	model = RoleTrainingRequirement
	form_class = RoleTrainingRequirementCreateForm
	template_name = "training/role_requirement_form.html"

	def get_initial(self):
		return {"is_active": True}

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		form = context["form"]
		context["can_create_requirement"] = (
			form.fields["job_role"].queryset.exists()
			and form.fields["training_version"].queryset.exists()
		)
		return context

	def form_valid(self, form):
		form.instance.created_by = self.request.user
		return super().form_valid(form)

	def get_success_url(self):
		return reverse("training:role-requirement-list")


class RoleTrainingRequirementUpdateView(ContentPermissionMixin, UpdateView):
	permission_required = ASSIGNMENT_MANAGE_PERMISSION
	model = RoleTrainingRequirement
	form_class = RoleTrainingRequirementUpdateForm
	template_name = "training/role_requirement_form.html"

	def get_form_kwargs(self):
		return {**super().get_form_kwargs(), "check_revision": True}

	@transaction.atomic
	def post(self, request, *args, **kwargs):
		reference = get_object_or_404(RoleTrainingRequirement, pk=kwargs["pk"])
		get_object_or_404(TrainingVersion.objects.select_for_update(), pk=reference.training_version_id)
		return super().post(request, *args, **kwargs)

	def get_queryset(self):
		queryset = super().get_queryset()
		return queryset.select_for_update() if self.request.method == "POST" else queryset

	def get_success_url(self):
		return reverse("training:role-requirement-list")


class RoleTrainingAssignmentCreateView(LoginRequiredMixin, PermissionRequiredMixin, FormView):
	permission_required = ASSIGNMENT_MANAGE_PERMISSION
	raise_exception = True
	form_class = RoleTrainingAssignmentForm
	template_name = "training/role_assignment_form.html"

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		context["has_role_requirements"] = context["form"].fields["role_requirement"].queryset.exists()
		return context

	def form_valid(self, form):
		reference = form.cleaned_data["role_requirement"]
		candidate_ids = list(Employee.objects.filter(job_role_id=reference.job_role_id).values_list("pk", flat=True))
		created = 0
		with transaction.atomic():
			# Take primary-key locks before the version, like manual assignment.
			# A role-index locking scan can acquire rows in a different order.
			employees = [
				employee
				for employee in Employee.objects.filter(pk__in=candidate_ids).order_by("pk").select_for_update()
				if employee.job_role_id == reference.job_role_id
			]
			version = get_object_or_404(TrainingVersion.objects.select_for_update(), pk=reference.training_version_id)
			try:
				lock_prerequisite_catalog(version.training_id, using=version._state.db)
				require_role_prerequisite_compatibility(version.training_id, using=version._state.db, locked=True)
			except ValidationError as exc:
				form.add_error("role_requirement", exc)
				return self.form_invalid(form)
			job_role = get_object_or_404(JobRole.objects.select_for_update(), pk=reference.job_role_id)
			requirement = get_object_or_404(
				RoleTrainingRequirement.objects.select_for_update(), pk=reference.pk,
				job_role_id=job_role.pk, training_version_id=version.pk,
			)
			actor = require_lifecycle_permission(
				self.request.user, self.permission_required, using=requirement._state.db,
			)
			if not website_account_is_eligible(actor):
				raise PermissionDenied
			if not requirement.is_active or version.status != TrainingVersion.Status.PUBLISHED:
				form.add_error("role_requirement", "Choose an active requirement for a published training version.")
				return self.form_invalid(form)
			assigned_at = timezone.now()
			try:
				due_at = assigned_at + timedelta(days=requirement.due_in_days)
			except OverflowError:
				form.add_error("role_requirement", "The due period is outside the supported date range.")
				return self.form_invalid(form)
			# A current read sees assignments committed while these locks were
			# being acquired, even when the transaction already has a snapshot.
			existing_ids = set(TrainingAssignment.objects.select_for_update().filter(
				employee_id__in=[employee.pk for employee in employees], training_version_id=version.pk,
			).values_list("employee_id", flat=True))
			for employee in employees:
				if not employee.is_active or employee.pk in existing_ids:
					continue
				try:
					# The validated model's savepoint rolls the failed insert back.
					assignment = TrainingAssignment.objects.create(
						employee=employee,
						training_version=version,
						source=TrainingAssignment.Source.ROLE,
						role_requirement=requirement,
						department_at_assignment_id=employee.department_id,
						job_role_at_assignment_id=employee.job_role_id,
						assigned_by=actor,
						assigned_at=assigned_at,
						due_at=due_at,
					)
				except IntegrityError as exc:
					if not is_duplicate_assignment(exc) or not _locked_assignment_exists(employee.pk, version.pk):
						raise
					continue
				create_assignment_notification(assignment.pk, Notification.EventType.ASSIGNED)
				created += 1
			skipped = len(employees) - created
			if created:
				record_event(
					actor,
					"training.role_assignment.batch_created",
					requirement,
					after={
						"job_role_id": requirement.job_role_id,
						"training_version_id": version.pk,
						"created_count": created,
						"skipped_count": skipped,
					},
				)
		messages.success(self.request, f"Created {created} assignment(s); skipped {skipped} existing or inactive employee(s).")
		return redirect("training:assignment-list")


class TrainingListView(ContentPermissionMixin, ListView):
	permission_required = "training.view_training"
	model = Training
	template_name = "training/training_list.html"
	context_object_name = "trainings"

	def get_queryset(self):
		return _with_catalog_version_ids(Training.objects.all()).order_by("catalog_title", "code", "pk")


def _with_catalog_version_ids(queryset):
	versions = TrainingVersion.objects.filter(training_id=OuterRef("pk")).order_by("-version_number", "-pk")
	return queryset.annotate(
		draft_version_id=Subquery(versions.filter(status=TrainingVersion.Status.DRAFT).values("pk")[:1]),
		published_version_id=Subquery(versions.filter(status=TrainingVersion.Status.PUBLISHED).values("pk")[:1]),
	)


class TrainingDetailView(ContentPermissionMixin, DetailView):
	permission_required = "training.view_training"
	model = Training
	template_name = "training/training_detail.html"
	context_object_name = "training"

	def get_queryset(self):
		versions = TrainingVersion.objects.order_by("-version_number", "pk")
		return _with_catalog_version_ids(Training.objects.all()).prefetch_related(Prefetch("versions", queryset=versions))


class TrainingCreateView(ContentPermissionMixin, CreateView):
	permission_required = "training.add_training"
	model = Training
	form_class = TrainingForm
	template_name = "training/training_form.html"
	success_url = reverse_lazy("training:training-list")

	def form_valid(self, form):
		form.instance.created_by = self.request.user
		return super().form_valid(form)


class TrainingUpdateView(ContentPermissionMixin, UpdateView):
	permission_required = "training.change_training"
	model = Training
	form_class = TrainingForm
	template_name = "training/training_form.html"
	success_url = reverse_lazy("training:training-list")


class TrainingVersionListView(ContentPermissionMixin, ListView):
	permission_required = "training.view_trainingversion"
	model = TrainingVersion
	template_name = "training/version_list.html"
	context_object_name = "versions"

	def get_queryset(self):
		return TrainingVersion.objects.filter(
			training_id=self.kwargs["training_pk"],
		).order_by("-version_number", "pk")

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		context["training"] = get_object_or_404(_with_catalog_version_ids(Training.objects.all()), pk=self.kwargs["training_pk"])
		return context


class TrainingVersionDetailView(ContentPermissionMixin, DetailView):
	permission_required = "training.view_trainingversion"
	model = TrainingVersion
	template_name = "training/version_detail.html"
	context_object_name = "version"

	def get_queryset(self):
		return TrainingVersion.objects.select_related("training")

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		user = self.request.user
		if (self.object.status == TrainingVersion.Status.DRAFT
				and user.has_perm("training.change_trainingversion")
				and not user.has_perm("training.view_training")):
			context["publication_revision"] = builder_publication_revision(self.object)
		prefetch_related_objects([self.object], "modules__lessons")
		return context


class TrainingVersionCreateView(ContentPermissionMixin, CreateView):
	permission_required = "training.add_trainingversion"
	model = TrainingVersion
	form_class = TrainingVersionForm
	template_name = "training/version_form.html"

	def dispatch(self, request, *args, **kwargs):
		self.training = get_object_or_404(Training, pk=kwargs["training_pk"])
		return super().dispatch(request, *args, **kwargs)

	def get_form_kwargs(self):
		kwargs = super().get_form_kwargs()
		kwargs["instance"] = TrainingVersion(training=self.training)
		return kwargs

	def form_valid(self, form):
		form.instance.created_by = self.request.user
		return super().form_valid(form)

	def get_success_url(self):
		return reverse("training:version-detail", kwargs={"pk": self.object.pk})


class DraftVersionMixin(ContentPermissionMixin):
	def get_queryset(self):
		return super().get_queryset().filter(status=TrainingVersion.Status.DRAFT)


class TrainingVersionUpdateView(DraftVersionMixin, UpdateView):
	permission_required = "training.change_trainingversion"
	model = TrainingVersion
	form_class = TrainingVersionForm
	template_name = "training/version_form.html"

	def get_success_url(self):
		return reverse("training:version-detail", kwargs={"pk": self.object.pk})


class DraftModuleMixin(DraftVersionMixin):
	def get_version(self):
		return get_object_or_404(TrainingVersion, pk=self.kwargs["version_pk"], status=TrainingVersion.Status.DRAFT)

	def get_queryset(self):
		return Module.objects.filter(training_version=self.get_version())


class ModuleCreateView(DraftModuleMixin, CreateView):
	permission_required = "training.add_module"
	model = Module
	form_class = ModuleForm
	template_name = "training/module_form.html"

	def get_form_kwargs(self):
		kwargs = super().get_form_kwargs()
		kwargs["instance"] = Module(training_version=self.get_version())
		return kwargs

	def get_success_url(self):
		return reverse("training:version-detail", kwargs={"pk": self.object.training_version_id})


class ModuleUpdateView(DraftModuleMixin, UpdateView):
	permission_required = "training.change_module"
	model = Module
	form_class = ModuleForm
	template_name = "training/module_form.html"

	def get_queryset(self):
		return Module.objects.filter(training_version__status=TrainingVersion.Status.DRAFT)

	def get_success_url(self):
		return reverse("training:version-detail", kwargs={"pk": self.object.training_version_id})


_VIDEO_STORAGE_UNAVAILABLE_MESSAGE = "Video storage is unavailable. Contact your administrator and try again."


def _apply_validation_error_to_form(form, exc):
	if hasattr(exc, "error_dict"):
		for field, errors in exc.error_dict.items():
			form.add_error(field if field in form.fields else None, errors)
	else:
		form.add_error(None, exc)


def _refresh_lesson_form_instance(view, form, *, initial_module, lesson_id):
	if lesson_id is None:
		refreshed = Lesson(module=initial_module)
		view.object = None
	else:
		refreshed = get_object_or_404(
			Lesson.objects.select_related("module__training_version__training"),
			pk=lesson_id,
		)
		view.object = refreshed
	if form is not None:
		form.instance = refreshed


def _save_website_lesson(view, *, initial_module, lesson_id=None):
	creating = lesson_id is None
	version_id = initial_module.training_version_id
	module_id = initial_module.pk
	form = None
	owned = None
	commit_started = False
	try:
		try:
			with transaction.atomic(durable=True):
				try:
					TrainingVersion.objects.select_for_update().get(
						pk=version_id,
						status=TrainingVersion.Status.DRAFT,
					)
					module = Module.objects.select_for_update().get(
						pk=module_id,
						training_version_id=version_id,
					)
					if creating:
						instance = Lesson(module=module)
					else:
						instance = Lesson.objects.select_for_update().get(pk=lesson_id, module=module)
						instance.module = module
				except (TrainingVersion.DoesNotExist, Module.DoesNotExist, Lesson.DoesNotExist) as exc:
					raise Http404 from exc
				before = {} if creating else audit_snapshot(instance)
				form = view.get_form_class()(
					data=view.request.POST,
					files=view.request.FILES,
					instance=instance,
					initial=view.get_initial(),
					prefix=view.get_prefix(),
				)
				if not form.is_valid():
					transaction.set_rollback(True)
					saved_instance = None
				else:
					changed = list(form.changed_data)
					if not creating and not changed:
						saved_instance = instance
					else:
						saved_instance = form.save(commit=False)
						if (
							saved_instance.content_type == Lesson.ContentType.VIDEO
							and "video_file" in form.files
							and form.cleaned_data.get("video_file")
						):
							uploaded = form.cleaned_data["video_file"]
							try:
								owned = OwnedVideoUpload(saved_instance, uploaded)
								name = owned.save(uploaded, saved_instance._meta.get_field("video_file").max_length)
								# Already stored through the configured storage abstraction;
								# prevent FileField.pre_save() from writing a second copy.
								saved_instance.video_file = name
							except OSError as exc:
								raise VideoStorageUnavailable from exc
						saved_instance.save()
						form.save_playback_duration()
						record_event(
							view.request.user,
							"training.lesson.created" if creating else "training.lesson.updated",
							saved_instance,
							before=before,
							after={**audit_snapshot(saved_instance), "changed_fields": changed},
						)
				commit_started = True
		except BaseException:
			if owned is not None:
				owned.cleanup_if_unreferenced(commit_started=commit_started)
			raise
	except (ValidationError, IntegrityError) as exc:
		if form is None:
			raise
		_refresh_lesson_form_instance(view, form, initial_module=initial_module, lesson_id=lesson_id)
		if isinstance(exc, ValidationError):
			_apply_validation_error_to_form(form, exc)
		else:
			form.add_error(None, "This record conflicts with an existing record.")
		return view.form_invalid(form)
	except VideoStorageUnavailable:
		if form is None:
			raise
		_refresh_lesson_form_instance(view, form, initial_module=initial_module, lesson_id=lesson_id)
		form.add_error(None, _VIDEO_STORAGE_UNAVAILABLE_MESSAGE)
		return view.render_to_response(view.get_context_data(form=form), status=503)

	if saved_instance is None:
		_refresh_lesson_form_instance(view, form, initial_module=initial_module, lesson_id=lesson_id)
		return view.form_invalid(form)

	view.object = saved_instance
	return redirect(view.get_success_url())


class DraftLessonMixin(DraftVersionMixin):
	def get_module(self):
		return get_object_or_404(
			Module.objects.select_related("training_version__training"),
			pk=self.kwargs["module_pk"],
			training_version__status=TrainingVersion.Status.DRAFT,
		)

	def get_queryset(self):
		return Lesson.objects.filter(module=self.get_module())


class LessonCreateView(DraftLessonMixin, CreateView):
	permission_required = "training.add_lesson"
	model = Lesson
	form_class = LessonForm
	template_name = "training/lesson_form.html"

	def get_form_kwargs(self):
		kwargs = super().get_form_kwargs()
		kwargs["instance"] = Lesson(module=self.get_module())
		return kwargs

	def post(self, request, *args, **kwargs):
		self.object = None
		initial_module = self.get_module()
		return _save_website_lesson(self, initial_module=initial_module)

	def get_success_url(self):
		return reverse("training:version-detail", kwargs={"pk": self.object.module.training_version_id})


class LessonUpdateView(DraftLessonMixin, UpdateView):
	permission_required = "training.change_lesson"
	model = Lesson
	form_class = LessonForm
	template_name = "training/lesson_form.html"

	def get_queryset(self):
		return Lesson.objects.select_related("module__training_version__training").filter(
			module__training_version__status=TrainingVersion.Status.DRAFT,
		)

	def post(self, request, *args, **kwargs):
		self.object = self.get_object()
		return _save_website_lesson(
			self,
			initial_module=self.object.module,
			lesson_id=self.object.pk,
		)

	def get_success_url(self):
		return reverse("training:version-detail", kwargs={"pk": self.object.module.training_version_id})


@transaction.atomic
def publish_version(request, pk):
	if not request.user.is_authenticated or not request.user.has_perm("training.change_trainingversion"):
		raise PermissionDenied
	if request.method != "POST":
		raise Http404
	version = lock_builder_version(pk, using=TrainingVersion.objects.db)
	if version.status != TrainingVersion.Status.DRAFT:
		raise Http404
	actor = require_lifecycle_permission(request.user, "training.change_trainingversion", using=version._state.db)
	try:
		require_publication_revision(version, request.POST.get("publication_revision"))
		publish_locked_version(actor, version)
	except ValidationError as exc:
		version.refresh_from_db()
		return render(request, "training/version_detail.html", {
			"version": version, "errors": exc.messages,
			"publication_reload_url": reverse("training:version-detail", args=[pk]),
		}, status=409 if isinstance(exc, BuilderConflictError) else 400)
	return redirect("training:version-detail", pk=version.pk)


@transaction.atomic
def retire_version(request, pk):
	if not request.user.is_authenticated or not request.user.has_perm("training.change_trainingversion"):
		raise PermissionDenied
	if request.method != "POST":
		raise Http404
	version = get_object_or_404(TrainingVersion.objects.select_for_update(), pk=pk, status=TrainingVersion.Status.PUBLISHED)
	actor = require_lifecycle_permission(request.user, "training.change_trainingversion", using=version._state.db)
	before = audit_snapshot(version)
	version.status = TrainingVersion.Status.RETIRED
	version.save()
	record_event(
		actor,
		"training.trainingversion.retired",
		version,
		before=before,
		after=audit_snapshot(version),
	)
	return redirect("training:version-detail", pk=version.pk)
