"""Website entry points for the competency matrix and development workflows."""

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from . import competency_services as services
from .competency_forms import (
    FollowUpForm, FollowUpOutcomeForm, FollowUpSubjectForm, GAP_LABELS, MatrixFilterForm,
    ObservationTargetForm, TrainingObservationForm,
)
from .performance_views import add_validation_error


def _page(request, rows):
    query = request.GET.copy()
    query.pop("page", None)
    return Paginator(rows, 25).get_page(request.GET.get("page")), query.urlencode()


def _query_id(request, key):
    value = request.GET.get(key)
    if value is None:
        return None
    if not value.isascii() or not value.isdigit() or len(value) > 19:
        raise ValidationError(_("Choose a valid record."))
    number = int(value)
    if not 0 < number < 2**63:
        raise ValidationError(_("Choose a valid record."))
    return number


@never_cache
@login_required
@require_safe
def matrix(request):
    form = MatrixFilterForm(request.GET, actor=request.user)
    employee_rows = services.matrix_employees(request.user).none()
    filters = {}
    if form.is_valid():
        filters = {
            key + "_id": form.cleaned_data[key].pk
            for key in ("department", "job_role", "employee", "competency") if form.cleaned_data[key]
        }
        employee_rows = services.matrix_employees(
            request.user, **{key: value for key, value in filters.items() if key != "competency_id"},
        )
    page_obj, query = _page(request, employee_rows)
    rows = services.competency_matrix(
        request.user, **filters, employee_ids=[employee.pk for employee in page_obj.object_list],
        gap_status=form.cleaned_data.get("gap_status"),
    )
    for row in rows:
        row["status_label"] = GAP_LABELS[row["status"]]
    return render(request, "organization/competency/matrix.html", {
        "form": form, "rows": rows, "page_obj": page_obj, "page_query": query,
    })


@never_cache
@login_required
@require_safe
def history(request, employee_pk, competency_pk):
    employee = get_object_or_404(services.matrix_employees(request.user), pk=employee_pk)
    ratings = services.competency_history(request.user, employee_id=employee.pk, competency_id=competency_pk)
    page_obj, query = _page(request, ratings)
    return render(request, "organization/competency/history.html", {
        "employee": employee, "ratings": [services.rating_payload(request.user, row) for row in page_obj.object_list],
        "page_obj": page_obj, "page_query": query,
    })


@never_cache
@login_required
@require_safe
def observations(request):
    records = services.visible_training_observations(request.user).select_related(
        "assignment__employee", "assignment__training_version", "evaluator",
    )
    page_obj, query = _page(request, records)
    return render(request, "organization/competency/observations.html", {
        "records": page_obj.object_list, "page_obj": page_obj, "page_query": query,
        "can_record": request.user.has_perms((services.VIEW, services.VIEW_EVALUATIONS, services.EVALUATE)),
    })


@never_cache
@login_required
@require_safe
def observation_detail(request, pk):
    observation = get_object_or_404(
        services.visible_training_observations(request.user).select_related(
            "assignment__employee", "assignment__training_version", "evaluator",
        ), pk=pk,
    )
    return render(request, "organization/competency/observation_detail.html", {
        "record": services.observation_payload(request.user, observation),
        "phase_label": observation.get_phase_display(),
        "comparison": services.training_comparison(request.user, observation),
        "can_correct": services.evaluable_assignments(request.user).filter(pk=observation.assignment_id).exists()
        and not hasattr(observation, "correction"),
    })


@never_cache
@login_required
@require_http_methods(["GET", "POST", "HEAD"])
def observation_create(request):
    if not request.user.has_perms((services.VIEW, services.VIEW_EVALUATIONS, services.EVALUATE)):
        raise PermissionDenied
    chooser = ObservationTargetForm(request.GET or None, actor=request.user)
    form = error = assignment = competency = correction = None
    try:
        correction_id = _query_id(request, "corrects")
        if correction_id is not None:
            correction = get_object_or_404(
                services.visible_training_observations(request.user).filter(
                    assignment__in=services.evaluable_assignments(request.user), correction__isnull=True,
                ).select_related("assignment", "competency"), pk=correction_id,
            )
            assignment, competency = correction.assignment, correction.competency
        elif chooser.is_bound and chooser.is_valid():
            assignment, competency = chooser.cleaned_data["assignment"], chooser.cleaned_data["competency"]
        if assignment:
            snapshot = correction.rating_options if correction else services._training_rating_snapshot(
                assignment, competency.pk,
            )["rating_options"]
            form = TrainingObservationForm(
                request.POST if request.method == "POST" else None, rating_options=snapshot, correction=correction,
            )
            if request.method == "POST" and form.is_valid():
                try:
                    record = services.record_training_observation(
                        request.user, assignment_id=assignment.pk, competency_id=competency.pk,
                        corrects_id=correction.pk if correction else None, **form.cleaned_data,
                    )
                except ValidationError as exc:
                    add_validation_error(form, exc)
                else:
                    return redirect("competency:observation-detail", pk=record.pk)
    except ValidationError as exc:
        error = exc.messages[0]
    return render(request, "organization/competency/edit.html", {
        "title": _("Record training evaluation"), "chooser": None if correction else chooser,
        "form": form, "error": error, "subject": competency,
    })


@never_cache
@login_required
@require_safe
def followups(request):
    items = services.visible_followups(request.user).select_related("employee", "reviewer")
    try:
        employee_id = _query_id(request, "employee")
    except ValidationError:
        items = items.none()
    else:
        if employee_id is not None:
            items = items.filter(employee_id=employee_id)
    page_obj, query = _page(request, items)
    return render(request, "organization/competency/followups.html", {
        "items": page_obj.object_list, "page_obj": page_obj, "page_query": query,
        "can_plan": request.user.has_perm(services.PLAN),
    })


@never_cache
@login_required
@require_http_methods(["GET", "POST", "HEAD"])
def followup_create(request):
    if not request.user.has_perm(services.PLAN):
        raise PermissionDenied
    chooser = FollowUpSubjectForm(request.GET or None, actor=request.user)
    form = employee = None
    if chooser.is_bound and chooser.is_valid():
        employee = chooser.cleaned_data["employee"]
        form = FollowUpForm(request.POST if request.method == "POST" else None, actor=request.user, employee=employee)
        if request.method == "POST" and form.is_valid():
            fields = form.cleaned_data.copy()
            reviewer_id = fields.pop("reviewer").pk
            competency = fields.pop("competency")
            assignment = fields.pop("assignment")
            try:
                item = services.create_followup(
                    request.user, employee_id=employee.pk, reviewer_id=reviewer_id,
                    competency_id=competency.pk if competency else None, assignment_id=assignment.pk if assignment else None,
                    **fields,
                )
            except ValidationError as exc:
                add_validation_error(form, exc)
            else:
                return redirect("competency:followup-detail", pk=item.pk)
    return render(request, "organization/competency/edit.html", {
        "title": _("Plan a follow-up"), "chooser": chooser, "form": form, "subject": employee,
    })


@never_cache
@login_required
@require_http_methods(["GET", "POST", "HEAD"])
def followup_detail(request, pk):
    item = get_object_or_404(
        services.visible_followups(request.user).select_related("employee", "reviewer", "competency"), pk=pk,
    )
    values = services.followup_payload(request.user, item)
    form = None
    if values["may_complete"] or values["may_cancel"]:
        form = FollowUpOutcomeForm(
            request.POST if request.method == "POST" else None, may_complete=values["may_complete"],
            may_cancel=values["may_cancel"],
        )
        if request.method == "POST" and form.is_valid():
            try:
                services.resolve_followup(request.user, item.pk, **form.cleaned_data)
            except ValidationError as exc:
                add_validation_error(form, exc)
            else:
                return redirect("competency:followup-detail", pk=item.pk)
    elif request.method == "POST":
        raise PermissionDenied
    return render(request, "organization/competency/followup_detail.html", {
        "record": values, "status_label": item.get_status_display(), "form": form,
    })
