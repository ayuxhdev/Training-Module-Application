from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, JsonResponse
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from accounts.website_access import website_account_is_eligible

from .delivery_forms import response_values
from .delivery_services import session_conflicts
from .models import TrainingAssignment
from .physical_models import PhysicalTrainingParticipant, PracticalEvaluation
from .physical_forms import (
    PhysicalAttendanceForm, PhysicalParticipantForm, PhysicalSessionForm,
    PracticalEvaluationForm, SessionStatusForm, physical_session_version_queryset,
)
from .physical_services import (
    MANAGE_PHYSICAL_SESSIONS, RECORD_PHYSICAL_ATTENDANCE, RECORD_PRACTICAL_EVALUATION,
    add_physical_participant, create_physical_session, manageable_physical_sessions,
    eligible_physical_trainers, record_physical_attendance, save_practical_evaluation, set_physical_session_status,
    update_physical_session, TrainerEligibilityError,
)


def _authorized(request, *permissions):
    if not website_account_is_eligible(request.user) or not any(
        request.user.has_perm(permission) for permission in permissions
    ):
        raise PermissionDenied


def _session(request, pk):
    return get_object_or_404(
        manageable_physical_sessions(request.user).select_related("training_version__training", "trainer"), pk=pk,
    )


def _participant(request, pk, participant_pk, permission):
    _authorized(request, permission)
    session = _session(request, pk)
    participant = get_object_or_404(
        session.participants.select_related("assignment__employee", "practical_evaluation"), pk=participant_pk,
    )
    if participant.assignment.employee.user_id == request.user.pk:
        raise PermissionDenied
    return participant


def _form_page(
    request, form, *, title, session=None, participant=None, eligible_participant_count=None, status=200,
):
    version = getattr(session, "training_version", None)
    if version is None:
        version_id = form.data.get(form.add_prefix("version")) if form.is_bound else form.initial.get("version")
        if hasattr(version_id, "pk"):
            version = version_id
        elif version_id:
            version = physical_session_version_queryset().filter(pk=version_id).first()
    context = {
        "form": form, "title": title, "session": session, "participant": participant,
        "selected_version": version,
        "attendance_required": bool(version and version.attendance_required),
        "practical_required": bool(version and version.requires_practical_evaluation),
    }
    if eligible_participant_count is not None:
        context["eligible_participant_count"] = eligible_participant_count
    if version and version.requires_practical_evaluation:
        context["practical_maximum"] = version.practical_maximum_marks
        context["practical_passing"] = version.practical_passing_marks
    return render(request, "training/physical_form.html", context, status=status)


def _invalid(request, form, error, **context):
    for message in error.messages:
        form.add_error(None, message)
    return _form_page(request, form, status=400, **context)


def _trainer_invalid(request, form, error, **context):
    for message in error.messages:
        form.add_error("trainer", message)
    return _form_page(request, form, status=400, **context)


@login_required
@never_cache
@require_GET
def session_list(request):
    _authorized(request, MANAGE_PHYSICAL_SESSIONS, RECORD_PHYSICAL_ATTENDANCE, RECORD_PRACTICAL_EVALUATION)
    sessions = manageable_physical_sessions(request.user).select_related("training_version__training", "trainer")
    version_id = request.GET.get("version")
    if version_id:
        try:
            version_id = int(version_id)
        except (TypeError, ValueError):
            raise Http404
        version = get_object_or_404(physical_session_version_queryset(), pk=version_id)
        sessions = sessions.filter(training_version=version)
        session_filter_version = version
    else:
        session_filter_version = None
    return render(request, "training/physical_session_list.html", {
        "page": Paginator(sessions, 30).get_page(request.GET.get("page")),
        "session_filter_version": session_filter_version,
    })


@login_required
@never_cache
@require_GET
def trainer_options(request):
    _authorized(request, MANAGE_PHYSICAL_SESSIONS)
    try:
        version_id = int(request.GET.get("version_id", ""))
    except (TypeError, ValueError):
        return JsonResponse({"detail": _("Choose a valid training version.")}, status=400)
    version = physical_session_version_queryset().filter(pk=version_id).first()
    if version is None:
        return JsonResponse({"detail": _("Choose a published or retired physical training version.")}, status=400)
    trainers = eligible_physical_trainers(version).values_list("pk", "username")
    return JsonResponse({
        "results": [{"id": user_id, "label": username} for user_id, username in trainers],
    })


@login_required
@never_cache
@require_GET
def session_detail(request, pk):
    session = _session(request, pk)
    participants = session.participants.select_related(
        "assignment__employee", "practical_evaluation",
    ).order_by("assignment__employee__display_name", "pk")
    attendance_outstanding = (
        participants.filter(attendance=PhysicalTrainingParticipant.Attendance.NOT_RECORDED).count()
        if session.training_version.attendance_required else 0
    )
    practical_outstanding = (
        participants.exclude(practical_evaluation__status=PracticalEvaluation.Status.FINALIZED).count()
        if session.training_version.requires_practical_evaluation else 0
    )
    completed_participant_count = sum(
        1 for participant in participants
        if (
            (not session.training_version.attendance_required or participant.attendance == PhysicalTrainingParticipant.Attendance.PRESENT)
            and (
                not session.training_version.requires_practical_evaluation
                or (
                    hasattr(participant, "practical_evaluation")
                    and participant.practical_evaluation.status == PracticalEvaluation.Status.FINALIZED
                    and participant.practical_evaluation.passed
                )
            )
        )
    )
    return render(request, "training/physical_session_detail.html", {
        "session": session,
        "page": Paginator(participants, 30).get_page(request.GET.get("page")),
        "status_form": SessionStatusForm(),
        "session_started": session.scheduled_at <= timezone.now(),
        "conflicts": session_conflicts(session) if request.user.has_perm(MANAGE_PHYSICAL_SESSIONS) else 0,
        "open_statuses": (TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS),
        "participant_count": participants.count(),
        "attendance_outstanding": attendance_outstanding,
        "practical_outstanding": practical_outstanding,
        "completed_participant_count": completed_participant_count,
    })


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def session_create(request):
    _authorized(request, MANAGE_PHYSICAL_SESSIONS)
    initial = None
    version_id = request.GET.get("version")
    if version_id:
        try:
            version_id = int(version_id)
        except (TypeError, ValueError):
            raise Http404
        version = get_object_or_404(physical_session_version_queryset(), pk=version_id)
        initial = {"version": version}
    form = PhysicalSessionForm(
        request.POST if request.method == "POST" else None,
        initial=initial,
    )
    title = _("Schedule physical training")
    if request.method == "POST":
        if form.is_valid():
            try:
                session = create_physical_session(request.user, form.cleaned_data["version"].pk, **form.session_values)
            except TrainerEligibilityError as error:
                return _trainer_invalid(request, form, error, title=title)
            except ValidationError as error:
                return _invalid(request, form, error, title=title)
            messages.success(request, _("Physical session scheduled."))
            return redirect("training:physical-session-detail", pk=session.pk)
        return _form_page(request, form, title=title, status=400)
    return _form_page(request, form, title=title)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def session_edit(request, pk):
    _authorized(request, MANAGE_PHYSICAL_SESSIONS)
    session = _session(request, pk)
    form = PhysicalSessionForm(request.POST if request.method == "POST" else None, session=session)
    context = {"title": _("Edit physical session"), "session": session}
    if request.method == "POST":
        if form.is_valid():
            try:
                update_physical_session(request.user, pk, **form.session_values)
            except TrainerEligibilityError as error:
                return _trainer_invalid(request, form, error, **context)
            except ValidationError as error:
                return _invalid(request, form, error, **context)
            messages.success(request, _("Physical session updated."))
            return redirect("training:physical-session-detail", pk=pk)
        return _form_page(request, form, status=400, **context)
    return _form_page(request, form, **context)


@login_required
@never_cache
@require_POST
def session_status(request, pk):
    _authorized(request, MANAGE_PHYSICAL_SESSIONS)
    session = _session(request, pk)
    form = SessionStatusForm(request.POST)
    if not form.is_valid():
        return _form_page(request, form, title=_("Change session status"), session=session, status=400)
    try:
        set_physical_session_status(request.user, pk, status=form.cleaned_data["status"])
    except ValidationError as error:
        for message in error.messages:
            messages.error(request, message)
    else:
        messages.success(request, _("Session status saved."))
    return redirect("training:physical-session-detail", pk=pk)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def participant_add(request, pk):
    _authorized(request, MANAGE_PHYSICAL_SESSIONS)
    session = _session(request, pk)
    form = PhysicalParticipantForm(
        request.POST if request.method == "POST" else None, session=session, actor=request.user,
    )
    eligible_count = form.fields["assignment"].queryset.count()
    title = _("Add participant")
    if request.method == "POST":
        if form.is_valid():
            try:
                add_physical_participant(request.user, pk, assignment_id=form.cleaned_data["assignment"].pk)
            except ValidationError as error:
                return _invalid(
                    request, form, error, title=title, session=session,
                    eligible_participant_count=eligible_count,
                )
            messages.success(request, _("Participant added."))
            return redirect("training:physical-session-detail", pk=pk)
        return _form_page(
            request, form, title=title, session=session,
            eligible_participant_count=eligible_count, status=400,
        )
    return _form_page(request, form, title=title, session=session, eligible_participant_count=eligible_count)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def participant_attendance(request, pk, participant_pk):
    participant = _participant(request, pk, participant_pk, RECORD_PHYSICAL_ATTENDANCE)
    form = PhysicalAttendanceForm(
        request.POST if request.method == "POST" else None,
        initial={"attendance": participant.attendance},
    )
    context = {"title": _("Record attendance"), "session": participant.session, "participant": participant}
    if request.method == "POST":
        if form.is_valid():
            try:
                record_physical_attendance(request.user, participant_pk, attendance=form.cleaned_data["attendance"])
            except ValidationError as error:
                return _invalid(request, form, error, **context)
            messages.success(request, _("Attendance saved."))
            return redirect("training:physical-session-detail", pk=pk)
        return _form_page(request, form, status=400, **context)
    return _form_page(request, form, **context)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def participant_evaluation(request, pk, participant_pk):
    participant = _participant(request, pk, participant_pk, RECORD_PRACTICAL_EVALUATION)
    if not participant.session.training_version.requires_practical_evaluation:
        raise PermissionDenied
    form = PracticalEvaluationForm(request.POST if request.method == "POST" else None, participant=participant)
    context = {"title": _("Practical evaluation"), "session": participant.session, "participant": participant}
    if request.method == "POST":
        if form.is_valid():
            try:
                save_practical_evaluation(
                    request.user, participant_pk, marks_obtained=form.cleaned_data["marks_obtained"],
                    remarks=form.cleaned_data["remarks"], finalize=form.cleaned_data["action"] == "finalized",
                    checklist_answers=response_values(form),
                )
            except ValidationError as error:
                return _invalid(request, form, error, **context)
            messages.success(request, _("Practical evaluation saved."))
            return redirect("training:physical-session-detail", pk=pk)
        return _form_page(request, form, status=400, **context)
    return _form_page(request, form, **context)
