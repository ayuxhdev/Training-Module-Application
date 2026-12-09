from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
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
from .physical_forms import (
    PhysicalAttendanceForm, PhysicalParticipantForm, PhysicalSessionForm,
    PracticalEvaluationForm, SessionStatusForm,
)
from .physical_services import (
    MANAGE_PHYSICAL_SESSIONS, RECORD_PHYSICAL_ATTENDANCE, RECORD_PRACTICAL_EVALUATION,
    add_physical_participant, create_physical_session, manageable_physical_sessions,
    record_physical_attendance, save_practical_evaluation, set_physical_session_status,
    update_physical_session,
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


def _form_page(request, form, *, title, session=None, participant=None, status=200):
    return render(request, "training/physical_form.html", {
        "form": form, "title": title, "session": session, "participant": participant,
    }, status=status)


def _invalid(request, form, error, **context):
    for message in error.messages:
        form.add_error(None, message)
    return _form_page(request, form, status=400, **context)


@login_required
@never_cache
@require_GET
def session_list(request):
    _authorized(request, MANAGE_PHYSICAL_SESSIONS, RECORD_PHYSICAL_ATTENDANCE, RECORD_PRACTICAL_EVALUATION)
    sessions = manageable_physical_sessions(request.user).select_related("training_version__training", "trainer")
    return render(request, "training/physical_session_list.html", {
        "page": Paginator(sessions, 30).get_page(request.GET.get("page")),
    })


@login_required
@never_cache
@require_GET
def session_detail(request, pk):
    session = _session(request, pk)
    participants = session.participants.select_related(
        "assignment__employee", "practical_evaluation",
    ).order_by("assignment__employee__display_name", "pk")
    return render(request, "training/physical_session_detail.html", {
        "session": session,
        "page": Paginator(participants, 30).get_page(request.GET.get("page")),
        "status_form": SessionStatusForm(),
        "session_started": session.scheduled_at <= timezone.now(),
        "conflicts": session_conflicts(session) if request.user.has_perm(MANAGE_PHYSICAL_SESSIONS) else 0,
        "open_statuses": (TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS),
    })


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def session_create(request):
    _authorized(request, MANAGE_PHYSICAL_SESSIONS)
    form = PhysicalSessionForm(request.POST if request.method == "POST" else None)
    context = {"title": _("Schedule physical training")}
    if request.method == "POST":
        if form.is_valid():
            try:
                session = create_physical_session(request.user, form.cleaned_data["version"].pk, **form.session_values)
            except ValidationError as error:
                return _invalid(request, form, error, **context)
            messages.success(request, _("Physical session scheduled."))
            return redirect("training:physical-session-detail", pk=session.pk)
        return _form_page(request, form, status=400, **context)
    return _form_page(request, form, **context)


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
    context = {"title": _("Add participant"), "session": session}
    if request.method == "POST":
        if form.is_valid():
            try:
                add_physical_participant(request.user, pk, assignment_id=form.cleaned_data["assignment"].pk)
            except ValidationError as error:
                return _invalid(request, form, error, **context)
            messages.success(request, _("Participant added."))
            return redirect("training:physical-session-detail", pk=pk)
        return _form_page(request, form, status=400, **context)
    return _form_page(request, form, **context)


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
