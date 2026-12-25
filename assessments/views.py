import json
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django import forms
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, OuterRef, Subquery
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import get_language, gettext as _, gettext_lazy, gettext_noop
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods
from django.views.generic import CreateView, DetailView, ListView, UpdateView

from accounts.lifecycle_authorization import require_lifecycle_permission
from audit.mixins import AuditedFormMixin
from audit.services import audit_snapshot, record_event
from organization.models import Employee
from training.localization import approved_hindi_content
from training.models import LessonProgress, Module, TrainingAssignment, TrainingVersion
from training.progression import ModuleProgression

from . import exam_services
from .forms import (
	AssessmentForm,
	AssessmentQuestionForm,
	QuestionForm,
	QuestionOptionFormSet,
	QuestionRevisionForm,
)
from .models import (
	MAX_RESPONSE_LENGTH,
	Assessment,
	AssessmentAttempt,
	AssessmentQuestion,
	AttemptAnswer,
	Question,
	QuestionOption,
	QuestionRevision,
)


class AssessmentPermissionMixin(AuditedFormMixin, LoginRequiredMixin, PermissionRequiredMixin):
	raise_exception = True


class QuestionListView(AssessmentPermissionMixin, ListView):
	permission_required = "assessments.view_question"
	model = Question
	template_name = "assessments/question_list.html"
	context_object_name = "questions"

	def get_queryset(self):
		latest_revision = QuestionRevision.objects.filter(
			question=OuterRef("pk")
		).order_by("-revision_number", "-id")
		return (
			super()
			.get_queryset()
			.annotate(
				revision_count=Count("revisions"),
				latest_prompt=Subquery(latest_revision.values("prompt")[:1]),
			)
		)


class QuestionDetailView(AssessmentPermissionMixin, DetailView):
	permission_required = "assessments.view_question"
	model = Question
	template_name = "assessments/question_detail.html"
	context_object_name = "question"


class QuestionCreateView(AssessmentPermissionMixin, CreateView):
	permission_required = "assessments.add_question"
	model = Question
	form_class = QuestionForm
	template_name = "assessments/question_form.html"

	def form_valid(self, form):
		with transaction.atomic():
			form.instance.created_by = self.request.user
			response = super().form_valid(form)
			if form.errors:
				return response
			revision = QuestionRevision.objects.create(
				question=self.object,
				revision_number=1,
				prompt="Draft question",
				created_by=self.request.user,
			)
			record_event(
				self.request.user,
				"assessments.questionrevision.created",
				revision,
				after=audit_snapshot(revision),
			)
		return response

	def get_success_url(self):
		return reverse("assessments:question-detail", kwargs={"pk": self.object.pk})


class QuestionUpdateView(AssessmentPermissionMixin, UpdateView):
	permission_required = "assessments.change_question"
	model = Question
	form_class = QuestionForm
	template_name = "assessments/question_form.html"

	def get_success_url(self):
		return reverse("assessments:question-detail", kwargs={"pk": self.object.pk})


def _check_permission(request, permission):
	if not request.user.has_perm(permission):
		raise PermissionDenied


@login_required
def create_question_revision(request, pk):
	_check_permission(request, "assessments.add_questionrevision")
	question = get_object_or_404(Question, pk=pk)
	if request.method == "POST":
		form = QuestionRevisionForm(request.POST)
		if form.is_valid():
			with transaction.atomic():
				question = Question.objects.select_for_update().get(pk=question.pk)
				number = (question.revisions.order_by("-revision_number").values_list("revision_number", flat=True).first() or 0) + 1
				revision = form.save(commit=False)
				revision.question = question
				revision.revision_number = number
				revision.created_by = request.user
				revision.save()
				record_event(
					request.user,
					"assessments.questionrevision.created",
					revision,
					after=audit_snapshot(revision),
				)
			return redirect("assessments:revision-detail", pk=revision.pk)
	else:
		form = QuestionRevisionForm()
	return render(request, "assessments/revision_form.html", {"form": form, "question": question})


def _locked_draft_revision(pk):
	reference = get_object_or_404(QuestionRevision.objects.only("question_id"), pk=pk, status=QuestionRevision.Status.DRAFT)
	get_object_or_404(Question.objects.select_for_update(), pk=reference.question_id)
	return get_object_or_404(
		QuestionRevision.objects.select_for_update(),
		pk=pk, question_id=reference.question_id, status=QuestionRevision.Status.DRAFT,
	)


@login_required
def edit_question_revision(request, pk):
	_check_permission(request, "assessments.change_questionrevision")
	if request.method == "POST":
		with transaction.atomic():
			revision = _locked_draft_revision(pk)
			actor = require_lifecycle_permission(request.user, "assessments.change_questionrevision", using=revision._state.db)
			before = audit_snapshot(revision)
			form = QuestionRevisionForm(request.POST, instance=revision)
			options = QuestionOptionFormSet(request.POST, instance=revision)
			if form.is_valid() and options.is_valid():
				form.save()
				options.save()
				record_event(
					actor,
					"assessments.questionrevision.updated",
					revision,
					before=before,
					after={**audit_snapshot(revision), "content_updated": True},
				)
				return redirect("assessments:revision-detail", pk=revision.pk)
	else:
		revision = get_object_or_404(QuestionRevision, pk=pk, status=QuestionRevision.Status.DRAFT)
		form = QuestionRevisionForm(instance=revision)
		options = QuestionOptionFormSet(instance=revision)
	return render(request, "assessments/revision_form.html", {
		"form": form, "options": options, "question": revision.question, "revision": revision,
	})


@login_required
def question_revision_detail(request, pk):
	_check_permission(request, "assessments.view_questionrevision")
	revision = get_object_or_404(QuestionRevision.objects.prefetch_related("options"), pk=pk)
	return render(request, "assessments/revision_detail.html", {"revision": revision})


@login_required
@transaction.atomic
def freeze_question_revision(request, pk):
	_check_permission(request, "assessments.change_questionrevision")
	if request.method != "POST":
		raise Http404
	revision = _locked_draft_revision(pk)
	actor = require_lifecycle_permission(request.user, "assessments.change_questionrevision", using=revision._state.db)
	before = audit_snapshot(revision)
	revision.status = QuestionRevision.Status.FROZEN
	revision.frozen_at = timezone.now()
	try:
		revision.save()
	except ValidationError as exc:
		revision.refresh_from_db()
		return render(request, "assessments/revision_detail.html", {"revision": revision, "errors": exc.messages}, status=400)
	record_event(
		actor,
		"assessments.questionrevision.frozen",
		revision,
		before=before,
		after=audit_snapshot(revision),
	)
	return redirect("assessments:revision-detail", pk=revision.pk)


class VersionAssessmentListView(AssessmentPermissionMixin, ListView):
	permission_required = "assessments.view_assessment"
	model = Assessment
	template_name = "assessments/assessment_list.html"
	context_object_name = "assessments"

	def get_queryset(self):
		return Assessment.objects.filter(training_version_id=self.kwargs["version_pk"]).select_related("module").order_by("kind", "sequence")

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		context["version"] = get_object_or_404(TrainingVersion, pk=self.kwargs["version_pk"])
		return context


class AssessmentCreateView(AssessmentPermissionMixin, CreateView):
	permission_required = "assessments.add_assessment"
	model = Assessment
	form_class = AssessmentForm
	template_name = "assessments/assessment_form.html"

	def dispatch(self, request, *args, **kwargs):
		self.training_version = get_object_or_404(
			TrainingVersion, pk=kwargs["version_pk"], status=TrainingVersion.Status.DRAFT,
		)
		return super().dispatch(request, *args, **kwargs)

	def get_form_kwargs(self):
		kwargs = super().get_form_kwargs()
		kwargs["training_version"] = self.training_version
		kwargs["instance"] = Assessment(training_version=self.training_version)
		return kwargs

	def form_valid(self, form):
		form.instance.training_version = self.training_version
		return super().form_valid(form)

	def get_success_url(self):
		return reverse("assessments:assessment-detail", kwargs={"pk": self.object.pk})


class DraftAssessmentMixin(AssessmentPermissionMixin):
	def get_queryset(self):
		return Assessment.objects.filter(training_version__status=TrainingVersion.Status.DRAFT)

	def get_form_kwargs(self):
		kwargs = super().get_form_kwargs()
		kwargs["training_version"] = self.object.training_version if hasattr(self, "object") else self.get_object().training_version
		return kwargs


class AssessmentUpdateView(DraftAssessmentMixin, UpdateView):
	permission_required = "assessments.change_assessment"
	model = Assessment
	form_class = AssessmentForm
	template_name = "assessments/assessment_form.html"

	def get_success_url(self):
		return reverse("assessments:assessment-detail", kwargs={"pk": self.object.pk})


class AssessmentDetailView(AssessmentPermissionMixin, DetailView):
	permission_required = "assessments.view_assessment"
	model = Assessment
	template_name = "assessments/assessment_detail.html"
	context_object_name = "assessment"


class AssessmentQuestionCreateView(AssessmentPermissionMixin, CreateView):
	permission_required = "assessments.add_assessmentquestion"
	model = AssessmentQuestion
	form_class = AssessmentQuestionForm
	template_name = "assessments/assessment_question_form.html"

	def dispatch(self, request, *args, **kwargs):
		self.assessment = get_object_or_404(
			Assessment.objects.select_related("training_version"),
			pk=kwargs["assessment_pk"], training_version__status=TrainingVersion.Status.DRAFT,
		)
		return super().dispatch(request, *args, **kwargs)

	def get_form_kwargs(self):
		kwargs = super().get_form_kwargs()
		kwargs["instance"] = AssessmentQuestion(assessment=self.assessment)
		return kwargs

	def form_valid(self, form):
		form.instance.assessment = self.assessment
		try:
			return super().form_valid(form)
		except ValidationError as exc:
			form.add_error(None, exc)
			return self.form_invalid(form)

	def get_success_url(self):
		return reverse("assessments:assessment-detail", kwargs={"pk": self.assessment.pk})


class AssessmentQuestionUpdateView(AssessmentPermissionMixin, UpdateView):
	permission_required = "assessments.change_assessmentquestion"
	model = AssessmentQuestion
	form_class = AssessmentQuestionForm
	template_name = "assessments/assessment_question_form.html"

	def get_queryset(self):
		return AssessmentQuestion.objects.filter(assessment__training_version__status=TrainingVersion.Status.DRAFT)

	def form_valid(self, form):
		try:
			return super().form_valid(form)
		except ValidationError as exc:
			form.add_error(None, exc)
			return self.form_invalid(form)

	def get_success_url(self):
		return reverse("assessments:assessment-detail", kwargs={"pk": self.object.assessment_id})


def _active_employee(request):
	return get_object_or_404(Employee, user=request.user, is_active=True)


def _assignment_for_employee(request, assignment_pk, *, lock=False):
	queryset = TrainingAssignment.objects.select_related("training_version", "employee")
	if lock:
		queryset = queryset.select_for_update()
	return get_object_or_404(
		queryset,
		pk=assignment_pk,
		employee=_active_employee(request),
		status__in=(TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS),
	)


def _attempt_total(assessment):
	return sum(assessment.questions.values_list("points", flat=True), Decimal("0"))


def _assessment_state(assignment, assessment, *, progression=None):
	"""Shared web/API eligibility from recorded attempts."""
	attempts = list(AssessmentAttempt.objects.filter(
		assignment=assignment, assessment=assessment,
	).order_by("-attempt_number"))
	ongoing = next((attempt for attempt in attempts if attempt.status == AssessmentAttempt.Status.IN_PROGRESS), None)
	pending = next((attempt for attempt in attempts if attempt.status == AssessmentAttempt.Status.PENDING_REVIEW), None)
	passed = any(attempt.passed and (
		attempt.status == AssessmentAttempt.Status.SUBMITTED
		or (assessment.is_revised_final and attempt.status == AssessmentAttempt.Status.EXPIRED
			and attempt.finalization_reason == AssessmentAttempt.FinalizationReason.DEADLINE)
	) for attempt in attempts)
	progression = progression or ModuleProgression.for_assignment(assignment)
	prerequisite = progression.assessment_reason(assessment)
	reason = None
	if passed:
		reason = gettext_noop("You have already passed this assessment.")
	elif assignment.status not in (TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS):
		reason = gettext_noop("This assignment no longer accepts attempts.")
	elif prerequisite:
		reason = prerequisite
	elif ongoing:
		reason = gettext_noop("An attempt is already in progress.")
	elif pending:
		reason = gettext_noop("Your previous attempt is pending evaluation.")
	elif len(attempts) >= assessment.attempt_limit:
		reason = gettext_noop("The attempt limit has been reached.")
	elif _attempt_total(assessment) <= 0:
		reason = gettext_noop("This assessment has no scorable questions.")
	return {
		"assignment": assignment, "assessment": assessment, "attempts": attempts,
		"ongoing": ongoing, "pending": pending, "passed": passed, "unavailable_reason": reason,
		"attempts_remaining": max(0, assessment.attempt_limit - len(attempts)),
		"can_start": reason is None,
		"can_resume": bool(not passed and not prerequisite and ongoing and assignment.status in (
			TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS,
		)),
	}


@login_required
@never_cache
@require_GET
def assessment_overview(request, assignment_pk, assessment_pk):
	assignment = get_object_or_404(
		TrainingAssignment.objects.select_related("training_version__training", "employee"),
		pk=assignment_pk, employee=_active_employee(request),
	)
	assessment = get_object_or_404(
		Assessment.objects.select_related("module"),
		pk=assessment_pk, training_version_id=assignment.training_version_id,
		training_version__status__in=(TrainingVersion.Status.PUBLISHED, TrainingVersion.Status.RETIRED),
	)
	if assessment.is_revised_final and exam_services.expire_due_attempts(assignment_id=assignment.pk):
		assignment.refresh_from_db(fields=["status"])
	state = _assessment_state(assignment, assessment)
	translation = (
		approved_hindi_content(assignment.training_version)
		if assessment.is_revised_final else None
	)
	hindi_selected = (get_language() or "en").split("-")[0] == "hi"
	state.update(
		hindi_available=translation is not None,
		hindi_requested=hindi_selected,
		assessment_heading=(
			translation[f"assessment.{assessment.pk}.title"]
			if hindi_selected and translation else assessment.title
		),
		translated_instructions=(
			translation[f"assessment.{assessment.pk}.instructions"]
			if hindi_selected and translation else ""
		),
		revised_final_rule_label=_("100% objective accuracy"),
	)
	return render(request, "assessments/learner_overview.html", state)


def _try_complete_assignment(assignment, actor=None):
	from training.completion import reconcile_assignment

	reconcile_assignment(assignment.pk, actor=actor)


class AssessmentConflict(Exception):
	"""An authorized operation conflicts with persisted assessment state."""


@transaction.atomic
def _start_attempt_operation(request, assignment_pk, assessment_pk):
	assignment = _assignment_for_employee(request, assignment_pk)
	Employee.objects.select_for_update().get(pk=assignment.employee_id)
	TrainingVersion.objects.select_for_update().get(pk=assignment.training_version_id)
	assignment = _assignment_for_employee(request, assignment_pk, lock=True)
	assessment = get_object_or_404(
		Assessment.objects.select_related("training_version", "module"),
		pk=assessment_pk,
		training_version_id=assignment.training_version_id,
		training_version__status__in=(TrainingVersion.Status.PUBLISHED, TrainingVersion.Status.RETIRED),
	)
	if assessment.is_revised_final:
		raise AssessmentConflict(_("Use the revised examination to start or resume this attempt."))
	state = _assessment_state(assignment, assessment)
	if state["can_resume"]:
		return state["ongoing"], False
	if not state["can_start"]:
		raise AssessmentConflict(_(state["unavailable_reason"]))
	started = timezone.now()
	attempt = AssessmentAttempt.objects.create(
		assignment=assignment,
		assessment=assessment,
		attempt_number=len(state["attempts"]) + 1,
		started_at=started,
		deadline_at=started + timedelta(minutes=assessment.time_limit_minutes) if assessment.time_limit_minutes else None,
		maximum_points=_attempt_total(assessment),
		pass_percentage_snapshot=assessment.pass_percentage,
	)
	record_event(
		request.user,
		"assessments.attempt.started",
		attempt,
		after={
			"assignment_id": assignment.pk,
			"assessment_id": assessment.pk,
			"attempt_number": attempt.attempt_number,
			"status": attempt.status,
		},
	)
	if assignment.status == TrainingAssignment.Status.ASSIGNED:
		assignment.status = TrainingAssignment.Status.IN_PROGRESS
		assignment.started_at = started
		assignment.save()
	return attempt, True


@login_required
@never_cache
def start_attempt(request, assignment_pk, assessment_pk):
	if request.method != "POST":
		raise Http404
	assignment = get_object_or_404(
		TrainingAssignment, pk=assignment_pk, employee=_active_employee(request),
	)
	assessment = get_object_or_404(
		Assessment.objects.select_related("training_version"),
		pk=assessment_pk, training_version_id=assignment.training_version_id,
	)
	try:
		if assessment.is_revised_final:
			preferred = (get_language() or "en").split("-")[0]
			attempt, _ = exam_services.start_attempt(
				request.user, assignment.pk, assessment.pk,
				content_language=request.POST.get("content_language", preferred),
			)
		else:
			attempt, _ = _start_attempt_operation(request, assignment.pk, assessment.pk)
	except exam_services.ExamConflict as exc:
		return JsonResponse({"error": exc.messages[0]}, status=409)
	except (AssessmentConflict, ValidationError, IntegrityError) as exc:
		if assessment.is_revised_final:
			return JsonResponse({"error": "This final examination could not be started."}, status=409)
		return JsonResponse({"error": str(exc)}, status=409)
	return redirect("assessments:attempt-detail", pk=attempt.pk)


def _owned_attempt(request, pk):
	return get_object_or_404(
		AssessmentAttempt.objects.select_related("assessment__training_version", "assignment__employee"),
		pk=pk, assignment__employee__user=request.user, assignment__employee__is_active=True,
	)


def _exam_state_payload(attempt):
	return {
		**exam_services.attempt_payload(attempt),
		"status": attempt.status,
		"deadline_at": attempt.deadline_at.isoformat() if attempt.deadline_at else None,
	}


def _exam_json(request, *, fields):
	if request.content_type != "application/json":
		raise ValidationError(_("Send examination updates as JSON."))
	try:
		payload = json.loads(request.body)
	except (ValueError, UnicodeError) as exc:
		raise ValidationError(_("Send valid examination data.")) from exc
	if not isinstance(payload, dict) or set(payload) != fields:
		raise ValidationError(_("Send the required examination fields."))
	return payload


def _attempt_unavailable_response(request, attempt, reason):
	if (
		request.content_type == "application/json"
		or request.headers.get("X-Requested-With") == "XMLHttpRequest"
		or request.get_preferred_type(["application/json", "text/html"]) != "text/html"
	):
		return JsonResponse({"error": reason}, status=409)
	return render(request, "assessments/attempt_unavailable.html", {
		"attempt": attempt, "reason": reason,
	}, status=409)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def exam_state(request, pk):
	try:
		if request.method == "GET":
			attempt = exam_services.get_attempt(request.user, pk)
		else:
			payload = _exam_json(request, fields={"revision", "answers"})
			attempt = exam_services.save_answers(request.user, pk, **payload)
	except exam_services.ExamConflict as exc:
		return JsonResponse({"error": exc.messages[0]}, status=409)
	except ValidationError as exc:
		return JsonResponse({"error": exc.messages[0]}, status=400)
	return JsonResponse(_exam_state_payload(attempt))


def _result_navigation_context(assignment, assessment):
	"""Compute server-authoritative post-submission navigation actions."""
	from .qualification import qualifying_attempts

	progression = ModuleProgression.for_assignment(assignment)
	state = _assessment_state(assignment, assessment, progression=progression)
	attempts_exhausted = bool(
		not state["passed"]
		and not state["ongoing"]
		and not state["pending"]
		and state["attempts_remaining"] == 0
	)
	context = {
		"assessment_state": state,
		"next_quiz": None,
		"next_lesson": None,
		"next_lesson_locked_reason": None,
		"next_final_assessment": None,
		"next_final_locked_reason": None,
		"show_retry_form": bool(
			not assessment.is_revised_final
			and state["can_start"]
			and not state["passed"]
		),
		"show_review_retry_link": bool(
			assessment.is_revised_final
			and state["can_start"]
			and not state["passed"]
		),
		"attempts_exhausted": attempts_exhausted,
	}
	if (
		assessment.kind != Assessment.Kind.QUIZ
		or not assessment.module_id
		or assignment.status == TrainingAssignment.Status.CANCELLED
	):
		return context

	passed_ids = set(
		qualifying_attempts(
			AssessmentAttempt.objects.filter(assignment=assignment)
		).values_list("assessment_id", flat=True)
	)
	all_assessments = list(
		Assessment.objects.filter(
			training_version_id=assignment.training_version_id
		).order_by("sequence", "pk")
	)
	sibling_candidates = [
		item for item in all_assessments
		if item.kind == Assessment.Kind.QUIZ
		and item.module_id == assessment.module_id
		and item.pk != assessment.pk
		and item.pk not in passed_ids
		and not progression.assessment_reason(item)
	]
	if sibling_candidates:
		context["next_quiz"] = next(
			(item for item in sibling_candidates if item.is_required),
			sibling_candidates[0],
		)

	modules = list(
		Module.objects.filter(
			training_version_id=assignment.training_version_id
		).order_by("position", "pk").prefetch_related("lessons")
	)
	module_index = next(
		(idx for idx, mod in enumerate(modules) if mod.pk == assessment.module_id),
		None,
	)
	progress_by_lesson = {
		p.lesson_id: p
		for p in LessonProgress.objects.filter(assignment=assignment)
	}
	next_module_first_lesson = None
	if module_index is not None:
		for next_mod in modules[module_index + 1:]:
			mod_lessons = list(next_mod.lessons.all())
			if mod_lessons:
				next_module_first_lesson = mod_lessons[0]
				break
	if next_module_first_lesson is not None:
		reason = progression.lesson_reason(
			next_module_first_lesson,
			progress_by_lesson.get(next_module_first_lesson.pk),
		)
		if reason:
			context["next_lesson_locked_reason"] = reason
		else:
			context["next_lesson"] = next_module_first_lesson
	else:
		finals = [
			item for item in all_assessments
			if item.kind == Assessment.Kind.FINAL and item.pk not in passed_ids
		]
		if finals:
			final_item = finals[0]
			reason = progression.assessment_reason(final_item)
			if reason:
				context["next_final_locked_reason"] = reason
			else:
				context["next_final_assessment"] = final_item
	return context


@login_required
@never_cache
@require_GET
def attempt_detail(request, pk):
	attempt = _owned_attempt(request, pk)
	if attempt.assessment.is_revised_final:
		try:
			attempt = exam_services.get_attempt(request.user, pk)
		except exam_services.ExamConflict as exc:
			return _attempt_unavailable_response(request, attempt, exc.messages[0])
		exam_language = attempt.content_language
		title = attempt.assessment.title
		if exam_language == "hi":
			translation = approved_hindi_content(attempt.assignment.training_version)
			if translation is not None:
				title = translation[f"assessment.{attempt.assessment_id}.title"]
		if attempt.status != AssessmentAttempt.Status.IN_PROGRESS:
			nav = _result_navigation_context(attempt.assignment, attempt.assessment)
			return render(request, "assessments/exam_result.html", {
				"attempt": attempt,
				"exam_heading": title,
				"exam_language": exam_language,
				"passing_requirements_label": _("100% objective accuracy and the required descriptive marks"),
				**nav,
			})
		state = _exam_state_payload(attempt)
		state["messages"] = {
			"answered": _("Answered"),
			"unanswered": _("Unanswered"),
			"saving": _("Saving answers..."),
			"saved": _("Answers saved."),
			"unsaved": _("Unsaved changes."),
			"reload_conflict": _("Answers changed in another session. Reload to use the answers saved on the server."),
			"save_error": _("Answers are unsaved. Reconnect and select Retry."),
			"deadline_error": _("Couldn't verify the deadline. Reload to continue."),
			"status_error": _("Couldn't verify the exam status. Reconnect and select Retry."),
			"checking": _("Checking the final assessment status."),
			"confirm": _("Submit this final assessment?"),
			"submit_conflict": _("The saved answers changed. Reload before submitting."),
			"submit_error": _("Submission could not be confirmed. Retry to check the server before submitting again."),
		}
		questions = []
		for question in state["questions"]:
			answer = state["saved_answers"].get(str(question["id"]))
			selected = answer if isinstance(answer, list) else [answer]
			questions.append({
				**question,
				"answered": answer is not None,
				"response": answer if isinstance(answer, str) else "",
				"options": [{**option, "checked": option["id"] in selected} for option in question["options"]],
			})
		return render(request, "assessments/exam_attempt.html", {
			"attempt": attempt, "questions": questions, "state": state,
			"exam_heading": title, "exam_language": exam_language,
			"max_response_length": MAX_RESPONSE_LENGTH,
		})
	if attempt.status == AssessmentAttempt.Status.IN_PROGRESS:
		return _render_attempt(request, attempt)
	nav = _result_navigation_context(attempt.assignment, attempt.assessment)
	return render(request, "assessments/result.html", {"attempt": attempt, **nav})


def _render_attempt(request, attempt, *, error=None, status=200):
	reason = ModuleProgression.for_assignment(attempt.assignment).assessment_reason(attempt.assessment)
	if reason:
		return _attempt_unavailable_response(request, attempt, _(reason))
	questions = list(attempt.assessment.questions.select_related("question_revision").prefetch_related("question_revision__options"))
	for item in questions:
		item.selected_option_id = request.POST.get(f"answer_{item.pk}") if error else None
	return render(request, "assessments/attempt.html", {
		"attempt": attempt, "questions": questions, "form_error": error,
		"can_submit": attempt.assignment.status in (
			TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS,
		),
	}, status=status)


def _posted_answers(request):
	if request.content_type == "application/json":
		try:
			payload = json.loads(request.body or "{}")
		except (TypeError, ValueError):
			raise ValidationError(_("Request body must be valid JSON."))
		if not isinstance(payload, dict) or not isinstance(payload.get("answers", {}), dict):
			raise ValidationError(_("Answers must be an object keyed by assessment question ID."))
		raw = payload.get("answers", {})
		pairs = raw.items()
	else:
		pairs = []
		for key in request.POST:
			if key.startswith("answer_"):
				values = request.POST.getlist(key)
				if len(values) != 1:
					raise ValidationError(_("Each question may have only one answer."))
				pairs.append((key[7:], values[0]))
	return _parse_answer_pairs(pairs)


def _parse_answer_pairs(pairs):
	"""Normalize the established web/API answer IDs without accepting coercible floats/bools."""
	answers = {}
	for question_id, option_id in pairs:
		if isinstance(question_id, bool) or not isinstance(question_id, (str, int)):
			raise ValidationError(_("Question IDs must be integers."))
		try:
			parsed_question = int(question_id)
		except (TypeError, ValueError):
			raise ValidationError(_("Question IDs must be integers."))
		if parsed_question <= 0 or parsed_question in answers:
			raise ValidationError(_("Question IDs must be unique positive integers."))
		if option_id in (None, ""):
			answers[parsed_question] = None
			continue
		if isinstance(option_id, bool) or not isinstance(option_id, (str, int)):
			raise ValidationError(_("Option IDs must be integers."))
		try:
			parsed_option = int(option_id)
		except (TypeError, ValueError):
			raise ValidationError(_("Option IDs must be integers."))
		if parsed_option <= 0:
			raise ValidationError(_("Option IDs must be positive integers."))
		answers[parsed_question] = parsed_option
	return answers


@transaction.atomic
def _submit_attempt_operation(request, pk, selected):
	attempt_ref = get_object_or_404(
		AssessmentAttempt.objects.select_related("assessment", "assignment__employee"),
		pk=pk,
		assignment__employee__user=request.user,
		assignment__employee__is_active=True,
	)
	Employee.objects.select_for_update().get(pk=attempt_ref.assignment.employee_id)
	TrainingVersion.objects.select_for_update().get(pk=attempt_ref.assignment.training_version_id)
	assignment = TrainingAssignment.objects.select_for_update().get(pk=attempt_ref.assignment_id)
	attempt = get_object_or_404(
		AssessmentAttempt.objects.select_for_update().select_related("assessment", "assignment__employee"),
		pk=attempt_ref.pk, assignment__employee__user=request.user, assignment__employee__is_active=True,
	)
	if attempt.assessment.is_revised_final:
		raise AssessmentConflict(_("Submit the saved answers through the revised examination."))
	if attempt.status != AssessmentAttempt.Status.IN_PROGRESS:
		raise AssessmentConflict(_("This attempt is already closed."))
	if assignment.status not in (TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS):
		raise AssessmentConflict(_("This assignment no longer accepts attempts."))
	reason = ModuleProgression.for_assignment(assignment).assessment_reason(attempt.assessment)
	if reason:
		raise AssessmentConflict(_(reason))
	items = list(attempt.assessment.questions.select_related("question_revision"))
	allowed_ids = {item.pk for item in items}
	if set(selected) - allowed_ids:
		raise ValidationError(_("An answer references a question outside this assessment."))
	now = timezone.now()
	expired = bool(attempt.deadline_at and now > attempt.deadline_at)
	score = Decimal("0")
	for position, item in enumerate(items, 1):
		option = None
		if selected.get(item.pk) is not None:
			option = QuestionOption.objects.filter(
				pk=selected[item.pk], question_revision_id=item.question_revision_id,
			).first()
			if option is None:
				raise ValidationError(_("Selected option does not belong to this question revision."))
		if expired:
			option = None
		correct = bool(option and option.is_correct)
		awarded = item.points if correct else Decimal("0")
		score += awarded
		AttemptAnswer.objects.create(
			attempt=attempt,
			assessment_question=item,
			selected_option=option,
			presented_position=position,
			answered_at=now if option else None,
			points_possible=item.points,
			points_awarded=awarded,
			is_correct=correct,
		)
	attempt.status = AssessmentAttempt.Status.EXPIRED if expired else AssessmentAttempt.Status.SUBMITTED
	attempt.submitted_at = now
	attempt.score_points = score
	attempt.passed = bool(
		not expired
		and score * 100 >= attempt.maximum_points * attempt.pass_percentage_snapshot
	)
	attempt.save()
	record_event(
		request.user,
		"assessments.attempt.submitted" if attempt.status == AssessmentAttempt.Status.SUBMITTED else "assessments.attempt.expired",
		attempt,
		before={"status": AssessmentAttempt.Status.IN_PROGRESS},
		after={
			"assignment_id": assignment.pk,
			"assessment_id": attempt.assessment_id,
			"attempt_number": attempt.attempt_number,
			"status": attempt.status,
			"score_points": str(attempt.score_points),
			"maximum_points": str(attempt.maximum_points),
			"passed": attempt.passed,
		},
	)
	if attempt.passed:
		_try_complete_assignment(assignment, actor=request.user)
	return attempt


@login_required
@never_cache
def submit_attempt(request, pk):
	if request.method != "POST":
		raise Http404
	if _owned_attempt(request, pk).assessment.is_revised_final:
		try:
			payload = _exam_json(request, fields={"revision"})
			attempt = exam_services.submit_attempt(request.user, pk, **payload)
		except exam_services.ExamConflict as exc:
			return JsonResponse({"error": exc.messages[0]}, status=409)
		except ValidationError as exc:
			return JsonResponse({"error": exc.messages[0]}, status=400)
		return JsonResponse(_exam_state_payload(attempt))
	try:
		attempt = _submit_attempt_operation(request, pk, _posted_answers(request))
		return redirect("assessments:attempt-detail", pk=attempt.pk)
	except AssessmentConflict as exc:
		return JsonResponse({"error": str(exc)}, status=409)
	except (ValidationError, IntegrityError, InvalidOperation, ValueError) as exc:
		if "text/html" in request.headers.get("Accept", "") and request.content_type != "application/json":
			attempt = get_object_or_404(
				AssessmentAttempt.objects.select_related("assessment", "assignment__employee"),
				pk=pk, assignment__employee__user=request.user, assignment__employee__is_active=True,
			)
			if attempt.status == AssessmentAttempt.Status.IN_PROGRESS:
				return _render_attempt(request, attempt, error=str(exc), status=400)
		return JsonResponse({"error": str(exc)}, status=400)


class ExamGradeForm(forms.Form):
	marks = forms.DecimalField(label=gettext_lazy("Awarded marks"), min_value=0, max_digits=8, decimal_places=2)
	remarks = forms.CharField(
		label=gettext_lazy("Evaluator remarks"), required=False, max_length=MAX_RESPONSE_LENGTH,
		widget=forms.Textarea(attrs={"rows": 3}),
	)

	def __init__(self, answer, data=None):
		super().__init__(data, prefix=f"grade-{answer.pk}")
		self.fields["marks"] = forms.DecimalField(
			label=_("Awarded marks"), min_value=0, max_value=answer.points_possible, max_digits=8, decimal_places=2,
		)
		if not answer.response_text:
			self.initial["marks"] = 0


def _review_queryset(request):
	if not request.user.has_perm(exam_services.EVALUATE_DESCRIPTIVE):
		raise PermissionDenied
	return exam_services.reviewable_attempts(request.user).select_related(
		"assessment", "assignment__employee", "assignment__training_version",
	)


@login_required
@never_cache
@require_GET
def exam_review_list(request):
	reviewed = request.GET.get("status") == "recorded"
	queryset = _review_queryset(request)
	if reviewed:
		queryset = queryset.exclude(status=AssessmentAttempt.Status.PENDING_REVIEW)
	else:
		queryset = queryset.filter(status=AssessmentAttempt.Status.PENDING_REVIEW)
	page = Paginator(queryset.order_by("-submitted_at", "-pk"), 25).get_page(request.GET.get("page"))
	return render(request, "assessments/exam_review_list.html", {"page": page, "reviewed": reviewed})


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def exam_review(request, pk):
	attempt = get_object_or_404(_review_queryset(request), pk=pk)
	written = attempt.answers.filter(
		assessment_question__question_revision__question_type__in=(
			QuestionRevision.QuestionType.BEHAVIORAL, QuestionRevision.QuestionType.DESCRIPTIVE,
		),
	).select_related("assessment_question__question_revision").order_by("presented_position")
	pending = attempt.status == AssessmentAttempt.Status.PENDING_REVIEW
	can_grade = pending and attempt.assignment.employee.is_active and attempt.assignment.status in (
		TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS,
	)
	content_language = attempt.content_language
	translation = (
		approved_hindi_content(attempt.assignment.training_version) or {} if content_language == "hi" else {}
	)
	rows = []
	data = request.POST if request.method == "POST" else None
	for answer in written:
		item = answer.assessment_question
		descriptive = item.question_revision.question_type == QuestionRevision.QuestionType.DESCRIPTIVE
		rows.append({
			"answer": answer,
			"item": item,
			"prompt": translation.get(f"question.{item.pk}.prompt", item.question_revision.prompt),
			"criteria": translation.get(f"question.{item.pk}.evaluation_criteria", item.evaluation_criteria),
			"grade": ExamGradeForm(answer, data) if can_grade and descriptive else None,
			"descriptive": descriptive,
		})
	error = ""
	status = 200
	if data is not None:
		if not can_grade:
			return JsonResponse({"error": "This examination no longer accepts evaluation."}, status=409)
		grades = [(row["answer"].pk, row["grade"]) for row in rows if row["grade"] is not None]
		valid = [form.is_valid() for _, form in grades]
		if all(valid):
			try:
				exam_services.finalize_review(request.user, pk, grades={
					answer_id: form.cleaned_data for answer_id, form in grades
				})
			except exam_services.ExamConflict as exc:
				error, status = exc.messages[0], 409
			except ValidationError as exc:
				error, status = exc.messages[0], 400
			else:
				return redirect("assessments:exam-review", pk=pk)
		else:
			error, status = _("Correct the marks or remarks before finalizing."), 400
	return render(request, "assessments/exam_review.html", {
		"attempt": attempt, "rows": rows, "can_grade": can_grade, "error": error,
		"content_language": content_language,
		"review_heading": translation.get(f"assessment.{attempt.assessment_id}.title", attempt.assessment.title),
	}, status=status)
