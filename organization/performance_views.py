"""Website screens for performance evaluations and training needs."""

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from training.permissions import assignable_employees
from training.models import Training, TrainingVersion
from organization.models import JobRole
from .models import Employee

from . import performance_services as services
from .performance_forms import (
    CompetencyForm,
    CompetencyTargetForm,
    EvaluationCreateForm,
    EvaluationObservationsForm,
    ObservationForm,
    RatingLevelForm,
    RatingScaleForm,
    TrainingMappingForm,
    TrainingNeedReviewForm,
)
from .performance_models import PerformanceEvaluation, TrainingNeed
from .performance_models import (
    Competency, JobRoleCompetencyTarget, RatingLevel, RatingScale,
    TrainingCompetencyMapping,
)


CONFIG_SECTIONS = {
    "rating-scales": (_("Rating scales"), RatingScaleForm, (), ("name", "pk")),
    "rating-levels": (_("Rating levels"), RatingLevelForm, ("scale",), ("scale__name", "value", "pk")),
    "competencies": (_("Competencies"), CompetencyForm, (), ("name", "pk")),
    "role-targets": (
        _("Job-role targets"), CompetencyTargetForm, ("job_role", "competency", "expected_level__scale"),
        ("job_role__name", "competency__name", "pk"),
    ),
    "training-mappings": (
        _("Training mappings"), TrainingMappingForm, ("training", "competency"), ("training__catalog_title", "pk"),
    ),
}


def require_permission(request, permission):
    if not request.user.has_perm(permission):
        raise PermissionDenied


def add_validation_error(form, error):
    if hasattr(error, "error_dict"):
        for field, errors in error.error_dict.items():
            for err in errors:
                form.add_error(field if field in form.fields else None, err)
    else:
        form.add_error(None, error)


def _page(request, queryset):
    return Paginator(queryset, 30).get_page(request.GET.get("page"))


def _configuration_readiness():
    active_scales = RatingScale.objects.filter(is_active=True)
    active_levels = RatingLevel.objects.filter(scale__is_active=True)
    active_competencies = Competency.objects.filter(is_active=True)
    active_targets = JobRoleCompetencyTarget.objects.filter(
        is_active=True,
        job_role__is_active=True,
        competency__is_active=True,
        expected_level__scale__is_active=True,
    )
    published_training = TrainingVersion.objects.filter(
        status=TrainingVersion.Status.PUBLISHED,
        training__is_active=True,
    ).values("training_id").distinct()
    active_mappings = TrainingCompetencyMapping.objects.filter(
        is_active=True,
        competency__is_active=True,
        training__is_active=True,
        training__versions__status=TrainingVersion.Status.PUBLISHED,
    ).distinct()
    return [
        {
            "key": "rating-scales",
            "label": _("Rating scales"),
            "complete": active_scales.exists(),
            "count": active_scales.count(),
        },
        {
            "key": "rating-levels",
            "label": _("Rating levels"),
            "complete": active_levels.exists(),
            "count": active_levels.count(),
        },
        {
            "key": "competencies",
            "label": _("Competencies"),
            "complete": active_competencies.exists(),
            "count": active_competencies.count(),
        },
        {
            "key": "role-targets",
            "label": _("Job-role competency targets"),
            "complete": active_targets.exists(),
            "count": active_targets.count(),
        },
        {
            "key": "training-mappings",
            "label": _("Training mappings"),
            "complete": published_training.exists() and active_mappings.exists(),
            "count": active_mappings.count(),
        },
    ]


@never_cache
@login_required
@require_safe
def evaluation_list(request):
    require_permission(request, services.VIEW_EVALUATIONS)
    queryset = services.visible_evaluations(request.user).select_related("employee").order_by("-period_end", "-pk")
    return render(request, "organization/performance/evaluation_list.html", {"page_obj": _page(request, queryset)})


@never_cache
@login_required
@require_http_methods(["GET", "POST", "HEAD"])
def evaluation_create(request):
    require_permission(request, services.VIEW_EVALUATIONS)
    require_permission(request, services.EVALUATE)
    data = request.POST if request.method == "POST" else None
    employee_id = (request.GET if data is None else data).get("employee", "")
    employee = None
    if employee_id.isascii() and employee_id.isdigit() and len(employee_id) <= 19:
        employee = services.evaluation_employees(request.user).filter(pk=int(employee_id)).first()
    form = EvaluationCreateForm(data, actor=request.user, employee=employee, initial={"employee": employee})
    missing_targets = []
    if employee is not None:
        missing_targets = list(JobRoleCompetencyTarget.objects.filter(
            job_role_id=employee.job_role_id,
            is_active=True,
            competency__is_active=True,
            expected_level__scale__is_active=True,
        ).values_list("pk", flat=True)[:1])
    if data is not None and form.is_valid():
        try:
            fields = form.cleaned_data
            evaluation = services.create_evaluation(
                request.user, employee_id=fields["employee"].pk,
                period_start=fields["period_start"], period_end=fields["period_end"],
                reviewer_id=fields["reviewer"].pk if fields["reviewer"] else None, remarks=fields["remarks"],
            )
        except ValidationError as error:
            add_validation_error(form, error)
        else:
            return redirect("organization:performance-evaluation", pk=evaluation.pk)
    return render(request, "organization/performance/evaluation_create.html", {
        "form": form,
        "selected_employee": employee,
        "missing_targets": not missing_targets,
        "readiness": _configuration_readiness(),
    })


@never_cache
@login_required
@require_http_methods(["GET", "POST", "HEAD"])
def evaluation_detail(request, pk):
    require_permission(request, services.VIEW_EVALUATIONS)
    evaluation = get_object_or_404(
        services.visible_evaluations(request.user).select_related("employee", "evaluator", "reviewer"), pk=pk,
    )
    may_author = (
        evaluation.evaluator_id == request.user.pk
        and request.user.has_perm(services.EVALUATE)
    )
    can_edit = evaluation.status == PerformanceEvaluation.Status.DRAFT and may_author
    data = request.POST if request.method == "POST" else None
    if data is not None and not may_author:
        raise PermissionDenied

    form_active = can_edit or (data is not None and may_author)
    rows = []
    for item in evaluation.items.order_by("pk"):
        observed_label = item.observed_label or "Not yet rated"
        rows.append({
            "item": item,
            "observed_label": observed_label,
            "form": ObservationForm(data, item=item) if form_active else None,
        })
    form = (
        EvaluationObservationsForm(
            data,
            initial={
                "remarks": evaluation.remarks,
                "action": "save",
                "draft_revision": evaluation.draft_revision,
            },
        )
        if form_active
        else None
    )
    status_code = 200
    draft_conflict = False
    if data is not None:
        evaluation_valid = form.is_valid()
        observation_checks = [row["form"].is_valid() for row in rows]
        observations_valid = all(observation_checks)
        if evaluation_valid and observations_valid:
            try:
                services.save_observations(
                    request.user,
                    evaluation.pk,
                    observations={row["item"].pk: row["form"].cleaned_data for row in rows},
                    remarks=form.cleaned_data["remarks"],
                    expected_revision=form.cleaned_data["draft_revision"],
                    finalize=form.cleaned_data["action"] == "finalize",
                )
            except services.DraftConflictError as error:
                add_validation_error(form, error)
                status_code = 409
                draft_conflict = True
            except ValidationError as error:
                add_validation_error(form, error)
            else:
                return redirect("organization:performance-evaluation", pk=evaluation.pk)

    return render(
        request,
        "organization/performance/evaluation_detail.html",
        {
            "evaluation": evaluation,
            "form": form,
            "rows": rows,
            "needs": services.visible_training_needs(request.user).filter(
                evaluation_item__evaluation=evaluation,
            ).select_related("training", "evaluation_item").order_by("pk"),
            "can_edit": can_edit,
            "draft_conflict": draft_conflict,
            "readiness": _configuration_readiness(),
        },
        status=status_code,
    )


@never_cache
@login_required
@require_safe
def training_need_list(request):
    require_permission(request, services.VIEW_EVALUATIONS)
    queryset = services.visible_training_needs(request.user).select_related(
        "training", "evaluation_item__evaluation__employee",
    ).order_by("-pk")
    status = request.GET.get("status", "")
    if status in TrainingNeed.Status.values:
        queryset = queryset.filter(status=status)
    else:
        status = ""
    readiness_flags = services.needs_readiness_summary(request.user)
    return render(request, "organization/performance/need_list.html", {
        "page_obj": _page(request, queryset),
        "statuses": TrainingNeed.Status.choices,
        "selected_status": status,
        "page_query": f"status={status}" if status else "",
        **readiness_flags,
        "readiness": _configuration_readiness(),
    })


@never_cache
@login_required
@require_http_methods(["GET", "POST", "HEAD"])
def training_need_detail(request, pk):
    require_permission(request, services.VIEW_EVALUATIONS)
    need = get_object_or_404(services.visible_training_needs(request.user).select_related(
        "training", "evaluation_item__evaluation__employee", "reviewed_by", "assignment__training_version",
    ), pk=pk)
    evaluation = need.evaluation_item.evaluation
    may_review = (
        evaluation.evaluator_id != request.user.pk
        and evaluation.employee.user_id != request.user.pk
        and request.user.has_perm(services.REVIEW)
        and (
            request.user.has_perm(services.VIEW_COMPANY)
            or evaluation.reviewer_id == request.user.pk
        )
    )
    data = request.POST if request.method == "POST" else None
    pending = need.status == TrainingNeed.Status.PENDING
    can_repeat = need.reviewed_by_id == request.user.pk
    if data is not None and not (may_review and (pending or can_repeat)):
        raise PermissionDenied

    can_assign = assignable_employees(request.user).filter(pk=evaluation.employee_id).exists()
    if may_review and (pending or data is not None):
        form = TrainingNeedReviewForm(data)
        if pending and not can_assign:
            form.fields["action"].choices = (("reject", _("Reject")),)
            form.fields.pop("due_date")
    else:
        form = None
    if data is not None and form.is_valid():
        try:
            services.review_training_need(
                request.user, need.pk, approve=form.cleaned_data["action"] == "approve",
                remarks=form.cleaned_data["remarks"], due_date=form.cleaned_data.get("due_date"),
            )
        except ValidationError as error:
            add_validation_error(form, error)
        else:
            return redirect("organization:performance-need", pk=need.pk)
    return render(request, "organization/performance/need_detail.html", {
        "need": need, "form": form if pending else None,
        "review_error": form.non_field_errors() if form is not None and not pending else None,
        "show_assignment_link": can_assign,
        "evaluation_item": need.evaluation_item,
        "may_review": may_review,
    })


@never_cache
@login_required
@require_safe
def configuration_index(request, section="rating-scales"):
    require_permission(request, services.CONFIGURE)
    if section not in CONFIG_SECTIONS:
        raise Http404
    title, form_class, related, ordering = CONFIG_SECTIONS[section]
    records = form_class._meta.model.objects.select_related(*related).order_by(*ordering)
    return render(request, "organization/performance/configuration_index.html", {
        "tabs": [(slug, config[0]) for slug, config in CONFIG_SECTIONS.items()],
        "section": section,
        "title": title,
        "page_obj": _page(request, records),
        "readiness": _configuration_readiness(),
    })


@never_cache
@login_required
@require_http_methods(["GET", "POST", "HEAD"])
def configuration_edit(request, section, pk=None):
    require_permission(request, services.CONFIGURE)
    if section not in CONFIG_SECTIONS:
        raise Http404
    title, form_class, _, _ = CONFIG_SECTIONS[section]
    record = get_object_or_404(form_class._meta.model, pk=pk) if pk is not None else None
    data = request.POST if request.method == "POST" else None
    form = form_class(data, instance=record)
    if data is not None and form.is_valid():
        try:
            services.save_configuration(request.user, form)
        except ValidationError as error:
            add_validation_error(form, error)
        else:
            return redirect("organization:performance-configuration-section", section=section)
    return render(request, "organization/performance/configuration_edit.html", {
        "section": section,
        "title": title,
        "form": form,
        "is_edit": record is not None,
    })
