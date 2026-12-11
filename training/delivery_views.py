"""Website entry points for training operations."""

from calendar import Calendar
from datetime import date, datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.forms import modelform_factory
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_noop
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from accounts.website_access import website_account_is_eligible
from organization.development_access import scoped_employees

from .delivery_forms import CalendarFilters, FeedbackForm, TrainerProfileForm, VersionQuestionForm, draft_versions, response_values
from .delivery_models import TrainerProfile
from .delivery_services import (
    DIRECTORY_COMPANY, DIRECTORY_MANAGE, calendar_events, feedback_aggregates, feedback_questions,
    question_configuration, save_trainer_profile, save_version_question, submit_training_feedback,
    visible_feedback, visible_trainers,
)
from .models import PhysicalTrainingSession, TrainingVersion


EVENT_LABELS = {
    "session": gettext_noop("Training session"),
    "deadline": gettext_noop("Assignment deadline"),
    "followup": gettext_noop("Development follow-up"),
}
STATUS_LABELS = {
    "SCHEDULED": gettext_noop("Scheduled"),
    "ASSIGNED": gettext_noop("Assigned"),
    "PENDING": gettext_noop("Pending"),
    "IN_PROGRESS": gettext_noop("In progress"),
    "COMPLETED": gettext_noop("Completed"),
    "CANCELLED": gettext_noop("Cancelled"),
}


def _require(actor, permission):
    if not website_account_is_eligible(actor) or not actor.has_perm(permission):
        raise PermissionDenied


def _add_errors(form, error):
    for message in error.messages:
        form.add_error(None, message)


@login_required
@never_cache
@require_GET
def calendar(request):
    form = CalendarFilters(request.GET, actor=request.user)
    events = []
    weeks = []
    truncated = False
    if form.is_valid():
        filters = form.cleaned_data
        try:
            result = calendar_events(
                request.user, start=filters["start"], end=filters["end"], status=filters["status"],
                **{f"{key}_id": filters[key].pk if filters[key] else None
                   for key in ("employee", "department", "training")},
                trainer_id=filters["trainer"].user_id if filters["trainer"] else None,
            )
        except ValidationError as error:
            _add_errors(form, error)
        else:
            truncated = result["truncated"]
            by_day = {}
            for event in result["events"]:
                value = event["starts_at"]
                event["date"] = datetime.fromisoformat(value) if "T" in value else date.fromisoformat(value)
                event["datetime"] = "T" in value
                event["kind_label"] = _(EVENT_LABELS[event["kind"]])
                event["status_label"] = _(STATUS_LABELS.get(event["status"], event["status"]))
                by_day.setdefault(date.fromisoformat(value[:10]), []).append(event)
                events.append(event)
            if filters["view"] == "month":
                start = filters["start"]
                weeks = [
                    [{"date": day, "events": by_day.get(day, []), "in_month": day.month == start.month} for day in week]
                    for week in Calendar().monthdatescalendar(start.year, start.month)
                ]
    return render(request, "training/delivery/calendar.html", {
        "form": form, "events": events, "weeks": weeks, "truncated": truncated,
        "month": form.cleaned_data.get("start") if hasattr(form, "cleaned_data") else None,
    }, status=400 if form.errors else 200)


@login_required
@never_cache
@require_GET
def trainers(request):
    if not website_account_is_eligible(request.user):
        raise PermissionDenied
    profiles = visible_trainers(request.user)
    if request.user.has_perm(DIRECTORY_MANAGE):
        # Editors need to be able to find profiles that have been deliberately unlisted.
        profiles = TrainerProfile.objects.filter(
            employee__in=scoped_employees(request.user, DIRECTORY_COMPANY),
        ).select_related("employee__department").prefetch_related("competencies").order_by("employee__display_name", "pk")
    page = Paginator(profiles, 24).get_page(request.GET.get("page"))
    trainer_ids = [profile.employee.user_id for profile in page]
    upcoming = {}
    for session in PhysicalTrainingSession.objects.filter(
        trainer_id__in=trainer_ids, scheduled_at__gte=timezone.now(), status=PhysicalTrainingSession.Status.SCHEDULED,
        trainer__employee__is_active=True, trainer__is_active=True,
    ).select_related("training_version").order_by("scheduled_at", "pk")[:200]:
        upcoming.setdefault(session.trainer_id, []).append(session)
    for profile in page:
        profile.upcoming_sessions = upcoming.get(profile.employee.user_id, [])
    return render(request, "training/delivery/trainers.html", {"page": page})


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def trainer_form(request, pk=None):
    _require(request.user, DIRECTORY_MANAGE)
    profile = None
    if pk is not None:
        profile = get_object_or_404(
            TrainerProfile.objects.filter(employee__in=scoped_employees(request.user, DIRECTORY_COMPANY)), pk=pk,
        )
    form = TrainerProfileForm(request.POST if request.method == "POST" else None, actor=request.user, profile=profile)
    title = _("Trainer profile")
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            save_trainer_profile(
                request.user, data["employee"].pk, specializations=data["specializations"],
                availability=data["availability"], is_listed=data["is_listed"],
                competency_ids=tuple(item.pk for item in data["competencies"]),
            )
        except ValidationError as error:
            _add_errors(form, error)
        else:
            messages.success(request, _("Trainer profile saved."))
            return redirect("delivery:trainers")
    return render(request, "training/delivery/form.html", {"form": form, "title": title},
                  status=400 if request.method == "POST" else 200)


@login_required
@never_cache
@require_GET
def configuration(request, mode):
    model, permission = question_configuration(mode)
    _require(request.user, permission)
    title = _("Practical checklists") if mode == "checklists" else _("Feedback questions")
    allowed = draft_versions(mode)
    version = _configuration_version(request, mode)
    if version is not None:
        allowed = allowed.filter(pk=version.pk)
    questions = model.objects.filter(training_version__in=allowed).select_related("training_version__training")
    page = Paginator(questions.order_by("training_version__title", "position", "pk"), 40).get_page(request.GET.get("page"))
    return render(request, "training/delivery/configuration.html", {
        "page": page, "title": title, "mode": mode, "configuration_version": version,
    })


def _configuration_version(request, mode):
    value = request.GET.get("version")
    if value is None:
        return None
    if len(value) > 19 or not value.isascii() or not value.isdecimal() or not 0 < int(value) < 2**63:
        raise Http404
    return get_object_or_404(draft_versions(mode), pk=int(value))


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def question_form(request, mode, pk=None):
    model, permission = question_configuration(mode)
    _require(request.user, permission)
    version = _configuration_version(request, mode)
    item = None
    if pk is not None:
        items = model.objects.filter(training_version__in=draft_versions(mode))
        if version is not None:
            items = items.filter(training_version=version)
        item = get_object_or_404(items, pk=pk)
    fields = ["training_version", "position", "prompt", "prompt_hi", "kind", "required", "maximum_rating"]
    if mode == "checklists":
        fields.append("minimum_rating")
    form_type = modelform_factory(model, form=VersionQuestionForm, fields=fields)
    form = form_type(request.POST if request.method == "POST" else None, mode=mode, instance=item)
    if version is not None:
        form.initial["training_version"] = version.pk
        form.fields["training_version"].disabled = True
    title = _("Checklist criterion") if mode == "checklists" else _("Feedback question")
    if request.method == "POST" and form.is_valid():
        data = {key: value for key, value in form.cleaned_data.items() if key != "training_version"}
        try:
            save_version_question(
                request.user, mode=mode, version_id=form.cleaned_data["training_version"].pk, question_id=pk, **data,
            )
        except ValidationError as error:
            _add_errors(form, error)
        else:
            messages.success(request, _("Question saved."))
            if version is not None:
                return redirect(f"{reverse('delivery:configuration', kwargs={'mode': mode})}?version={version.pk}")
            return redirect("delivery:configuration", mode=mode)
    return render(request, "training/delivery/form.html", {
        "form": form, "title": title, "configuration_version": version, "configuration_mode": mode,
    },
                  status=400 if request.method == "POST" else 200)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def feedback_submit(request, assignment_id):
    details = feedback_questions(request.user, assignment_id)
    title = _("Training feedback")
    if details["submitted"] or not details["questions"]:
        return render(request, "training/delivery/feedback_submit.html", {"title": title, "details": details})
    form = FeedbackForm(request.POST if request.method == "POST" else None, questions=details["questions"])
    if request.method == "POST" and form.is_valid():
        try:
            submit_training_feedback(request.user, assignment_id, answers=response_values(form))
        except ValidationError as error:
            _add_errors(form, error)
        else:
            return redirect("delivery:feedback-submit", assignment_id=assignment_id)
    return render(request, "training/delivery/feedback_submit.html", {
        "title": title, "details": details, "form": form,
    }, status=400 if request.method == "POST" else 200)


@login_required
@never_cache
@require_GET
def feedback_review(request):
    submissions = visible_feedback(request.user).select_related("assignment__employee", "assignment__training_version")
    versions = TrainingVersion.objects.filter(
        pk__in=submissions.order_by().values("assignment__training_version_id").distinct(),
    ).order_by("title", "pk")
    version_id = request.GET.get("version")
    version = None
    aggregate = None
    summaries = []
    questions = {}
    if version_id:
        if not version_id.isdecimal() or len(version_id) > 19:
            raise Http404
        version = get_object_or_404(versions, pk=int(version_id))
        aggregate = feedback_aggregates(request.user, version.pk)
        questions = {str(question.pk): question for question in version.feedback_questions.all()}
        summaries = [
            (questions[question_id], [(label, count) for label, count in values.items()])
            for question_id, values in aggregate["responses"].items() if question_id in questions
        ]
        submissions = submissions.filter(assignment__training_version=version)
    page = Paginator(submissions, 24).get_page(request.GET.get("page"))
    return render(request, "training/delivery/feedback_review.html", {
        "versions": versions, "version": version, "aggregate": aggregate,
        "summaries": summaries, "page": page,
    })


@login_required
@never_cache
@require_GET
def feedback_detail(request, pk):
    submission = get_object_or_404(visible_feedback(request.user).select_related(
        "assignment__employee", "assignment__training_version",
    ), pk=pk)
    rows = [
        (question, submission.answers[str(question.pk)])
        for question in submission.assignment.training_version.feedback_questions.all()
        if str(question.pk) in submission.answers
    ]
    return render(request, "training/delivery/feedback_detail.html", {"submission": submission, "rows": rows})
