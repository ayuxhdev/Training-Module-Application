"""Website integration for development plans, training requests and paths."""

from django import forms as django_forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import get_language, gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from training.prerequisites import configure_prerequisite

from . import development_forms as forms
from . import development_services as services
from .development_models import DevelopmentPlan, LearningPath, TrainingPrerequisite, TrainingRequest
from .performance_views import add_validation_error


FORM_METHODS = ("GET", "HEAD", "POST")
TEMPLATES = "organization/development/"


def _permit(request, permission):
    if not services._can_use(request.user, permission):
        raise PermissionDenied


def _page(request, queryset, *, filter_employee=False):
    employee = request.GET.get("employee", "")
    if filter_employee and employee:
        if not employee.isascii() or not employee.isdecimal() or len(employee) > 18:
            raise Http404
        queryset = queryset.filter(employee_id=int(employee))
    return Paginator(queryset, 25).get_page(request.GET.get("page"))


def _form(request, form, title, submit, back):
    if request.method == "POST" and form.is_valid():
        try:
            return submit(form.cleaned_data)
        except ValidationError as error:
            add_validation_error(form, error)
    return render(request, TEMPLATES + "form.html", {"title": title, "form": form, "back": back})


def _id(fields, name):
    value = fields.get(name)
    return value.pk if value is not None else None


@never_cache
@login_required
@require_safe
def index(request):
    if (
        request.user.has_perm(services.MANAGE) or request.user.has_perm(services.REVIEW_PLAN)
        or request.user.has_perm(services.COMPANY) or services.visible_plans(request.user).exists()
    ):
        return redirect("development:plan-list")
    if (
        services.request_subjects(request.user).exists() or request.user.has_perm(services.NOMINATE)
        or request.user.has_perm(services.REVIEW_REQUEST) or services.visible_requests(request.user).exists()
    ):
        return redirect("development:request-list")
    if (
        request.user.has_perm(services.CONFIGURE) or request.user.has_perm(services.ENROLL)
        or services.visible_paths(request.user).exists()
    ):
        return redirect("development:path-list")
    if request.user.has_perms(("organization.view_competency_development",)):
        return redirect("competency:matrix")
    if (
        request.user.has_perm("organization.manage_development_followups")
        or request.user.has_perm("organization.review_development_followups")
    ):
        return redirect("competency:followups")
    raise PermissionDenied


@never_cache
@login_required
@require_safe
def plan_list(request):
    return render(request, TEMPLATES + "plans.html", {
        "page_obj": _page(request, services.visible_plans(request.user), filter_employee=True),
        "can_create": services.plan_subjects(request.user).exists(),
    })


@never_cache
@login_required
@require_http_methods(FORM_METHODS)
def plan_create(request):
    _permit(request, services.MANAGE)
    form = forms.PlanCreateForm(
        request.POST if request.method == "POST" else None,
        actor=request.user, initial={"employee": request.GET.get("employee", "")},
    )

    def save(fields):
        plan = services.create_plan(
            request.user, employee_id=fields["employee"].pk, reviewer_id=fields["reviewer"].pk, title=fields["title"],
            objectives=fields["objectives"], period_start=fields["period_start"], period_end=fields["period_end"],
        )
        return redirect("development:plan-detail", pk=plan.pk)

    return _form(request, form, _("New development plan"), save, "development:plan-list")


def _plan_privileges(user, plan):
    company = user.has_perm(services.COMPANY)
    return {
        "can_manage": user.has_perm(services.MANAGE) and (user.pk == plan.owner_id or company) and user.pk != plan.employee.user_id,
        "can_review": user.has_perm(services.REVIEW_PLAN) and (user.pk == plan.reviewer_id or company)
        and user.pk not in (plan.owner_id, plan.employee.user_id),
    }


@never_cache
@login_required
@require_safe
def plan_detail(request, pk):
    plan = get_object_or_404(services.visible_plans(request.user), pk=pk)
    flags = _plan_privileges(request.user, plan)
    actions = []
    if flags["can_manage"]:
        actions.extend({
            DevelopmentPlan.Status.DRAFT: [("submit", _("Send for review"))],
            DevelopmentPlan.Status.APPROVED: [("activate", _("Activate"))],
            DevelopmentPlan.Status.ACTIVE: [("complete", _("Complete plan"))],
        }.get(plan.status, []))
    if flags["can_review"]:
        if plan.status == DevelopmentPlan.Status.REVIEW:
            actions.extend((("approve", _("Approve")), ("return", _("Return to draft"))))
        if plan.status not in (DevelopmentPlan.Status.CANCELLED, DevelopmentPlan.Status.COMPLETED):
            actions.append(("cancel", _("Cancel plan")))
    return render(request, TEMPLATES + "plan_detail.html", {
        "plan": plan, "milestones": plan.milestones.select_related("assignment", "training", "competency"),
        "transition_form": forms.PlanTransitionForm(), "actions": actions, **flags,
    })


@never_cache
@login_required
@require_http_methods(FORM_METHODS)
def plan_edit(request, pk):
    plan = get_object_or_404(services.visible_plans(request.user), pk=pk)
    if not _plan_privileges(request.user, plan)["can_manage"] or plan.status != DevelopmentPlan.Status.DRAFT:
        raise PermissionDenied
    form = forms.PlanDraftForm(request.POST if request.method == "POST" else None, initial={
        "title": plan.title, "objectives": plan.objectives,
    })

    def save(fields):
        services.edit_plan(request.user, pk, **fields)
        return redirect("development:plan-detail", pk=pk)

    return _form(request, form, _("Edit development plan"), save, "development:plan-list")


@never_cache
@login_required
@require_http_methods(FORM_METHODS)
def plan_transition(request, pk, action):
    plan = get_object_or_404(services.visible_plans(request.user), pk=pk)
    flags = _plan_privileges(request.user, plan)
    if action in ("submit", "activate", "complete") and not flags["can_manage"]:
        raise PermissionDenied
    if action in ("return", "approve", "cancel") and not flags["can_review"]:
        raise PermissionDenied
    if action not in ("submit", "activate", "complete", "return", "approve", "cancel"):
        raise Http404
    form_class = forms.PlanTransitionForm if action in ("approve", "return", "cancel") else django_forms.Form
    form = form_class(request.POST if request.method == "POST" else None)

    def submit(fields):
        services.transition_plan(request.user, pk, action, notes=fields.get("notes", ""))
        return redirect("development:plan-detail", pk=pk)

    return _form(request, form, _("Update development plan status"), submit, "development:plan-list")


@never_cache
@login_required
@require_http_methods(FORM_METHODS)
def milestone_edit(request, pk, milestone_id=None):
    plan = get_object_or_404(services.visible_plans(request.user), pk=pk)
    if not _plan_privileges(request.user, plan)["can_manage"] or plan.status != DevelopmentPlan.Status.DRAFT:
        raise PermissionDenied
    row = get_object_or_404(plan.milestones, pk=milestone_id) if milestone_id else None
    initial = {
        "title": row.title, "activity": row.activity, "target_date": row.target_date,
        "competency": row.competency_id, "training": row.training_id, "training_need": row.training_need_id,
    } if row else {}
    form = forms.MilestoneDraftForm(
        request.POST if request.method == "POST" else None, actor=request.user, plan=plan, initial=initial,
    )

    def save(fields):
        services.save_milestone(
            request.user, pk, milestone_id=milestone_id, title=fields["title"], activity=fields["activity"],
            target_date=fields["target_date"], competency_id=_id(fields, "competency"), training_id=_id(fields, "training"),
            training_need_id=_id(fields, "training_need"),
        )
        return redirect("development:plan-detail", pk=pk)

    return _form(request, form, _("Edit milestone") if row else _("Add milestone"), save, "development:plan-list")


@never_cache
@login_required
@require_http_methods(FORM_METHODS)
def milestone_remove(request, pk, milestone_id):
    plan = get_object_or_404(services.visible_plans(request.user), pk=pk)
    if not _plan_privileges(request.user, plan)["can_manage"] or plan.status != DevelopmentPlan.Status.DRAFT:
        raise PermissionDenied
    get_object_or_404(plan.milestones, pk=milestone_id)
    form = django_forms.Form(request.POST if request.method == "POST" else None)

    def remove(fields):
        services.remove_milestone(request.user, pk, milestone_id)
        return redirect("development:plan-detail", pk=pk)

    return _form(request, form, _("Remove milestone"), remove, "development:plan-list")


@never_cache
@login_required
@require_http_methods(FORM_METHODS)
def milestone_progress(request, pk, milestone_id):
    plan = get_object_or_404(services.visible_plans(request.user), pk=pk)
    if not _plan_privileges(request.user, plan)["can_manage"] or plan.status != DevelopmentPlan.Status.ACTIVE:
        raise PermissionDenied
    milestone = get_object_or_404(plan.milestones, pk=milestone_id)
    form = forms.MilestoneProgressForm(
        request.POST if request.method == "POST" else None, plan=plan, milestone=milestone,
        initial={"status": milestone.status, "notes": milestone.progress_notes, "assignment": milestone.assignment_id},
    )

    def save(fields):
        services.update_milestone_progress(
            request.user, pk, milestone_id, status=fields["status"], notes=fields["notes"],
            assignment_id=_id(fields, "assignment"),
        )
        return redirect("development:plan-detail", pk=pk)

    return _form(request, form, _("Record milestone progress"), save, "development:plan-list")


@never_cache
@login_required
@require_safe
def request_list(request):
    return render(request, TEMPLATES + "requests.html", {
        "page_obj": _page(request, services.visible_requests(request.user), filter_employee=True),
        "can_submit": services.request_subjects(request.user).exists(),
    })


@never_cache
@login_required
@require_http_methods(FORM_METHODS)
def request_create(request):
    if not services.request_subjects(request.user).exists():
        raise PermissionDenied
    form = forms.TrainingRequestForm(request.POST if request.method == "POST" else None, actor=request.user)

    def save(fields):
        item = services.submit_request(
            request.user, employee_id=fields["employee"].pk, training_id=_id(fields, "training"),
            requested_title=fields["requested_title"], justification=fields["justification"],
            competency_id=_id(fields, "competency"), milestone_id=_id(fields, "milestone"),
        )
        return redirect("development:request-detail", pk=item.pk)

    return _form(request, form, _("Request or nominate training"), save, "development:request-list")


def _reviewable(user, item):
    return (
        user.has_perm(services.REVIEW_REQUEST) and user.pk not in (item.requested_by_id, item.employee.user_id)
        and item.status in (TrainingRequest.Status.PENDING, TrainingRequest.Status.WAITING)
    )


@never_cache
@login_required
@require_safe
def request_detail(request, pk):
    item = get_object_or_404(services.visible_requests(request.user), pk=pk)
    return render(request, TEMPLATES + "request_detail.html", {"item": item, "can_review": _reviewable(request.user, item)})


@never_cache
@login_required
@require_http_methods(FORM_METHODS)
def request_review(request, pk):
    item = get_object_or_404(services.visible_requests(request.user), pk=pk)
    retrying_own_decision = (
        request.method == "POST" and request.user.has_perm(services.REVIEW_REQUEST)
        and item.reviewer_id == request.user.pk and request.user.pk not in (item.requested_by_id, item.employee.user_id)
    )
    if not _reviewable(request.user, item) and not retrying_own_decision:
        raise PermissionDenied
    form = forms.RequestDecisionForm(request.POST if request.method == "POST" else None, item=item)

    def submit(fields):
        services.review_request(
            request.user, pk, approve=fields["decision"] == "approve", training_id=_id(fields, "training"),
            due_date=fields["due_date"], reason=fields["reason"],
        )
        return redirect("development:request-detail", pk=pk)

    return _form(request, form, _("Review training request"), submit, "development:request-list")


@never_cache
@login_required
@require_safe
def path_list(request):
    return render(request, TEMPLATES + "paths.html", {"page_obj": _page(request, services.visible_paths(request.user))})


@never_cache
@login_required
@require_safe
def path_detail(request, pk):
    path = get_object_or_404(services.visible_paths(request.user), pk=pk)
    language = get_language()
    use_hindi = language == "hi" and path.title_hi
    enrollments = services.visible_enrollments(request.user).filter(path=path)
    return render(request, TEMPLATES + "path_detail.html", {
        "path": path, "title": path.title_hi if use_hindi else path.title,
        "description": path.description_hi if use_hindi else path.description,
        "steps": path.steps.select_related("training_version"),
        "can_enroll": path.status == LearningPath.Status.PUBLISHED and services.enrollment_subjects(request.user).exists(),
        "enrollment_page": _page(request, enrollments),
    })


@never_cache
@login_required
@require_safe
def enrollment_detail(request, pk):
    enrollment = get_object_or_404(services.visible_enrollments(request.user), pk=pk)
    return render(request, TEMPLATES + "enrollment.html", {
        "enrollment": enrollment, "progress": services.path_progress(enrollment, get_language()),
    })


@never_cache
@login_required
@require_http_methods(FORM_METHODS)
def path_edit(request, pk=None):
    _permit(request, services.CONFIGURE)
    path = get_object_or_404(LearningPath, pk=pk, status=LearningPath.Status.DRAFT) if pk else None
    initial = {
        "title": path.title, "description": path.description, "title_hi": path.title_hi,
        "description_hi": path.description_hi, "eligible_role": path.eligible_role_id,
    } if path else {}
    form = forms.LearningPathForm(request.POST if request.method == "POST" else None, path=path, initial=initial)

    def save(fields):
        result = services.save_path(
            request.user, path_id=pk, title=fields["title"], description=fields["description"], title_hi=fields["title_hi"],
            description_hi=fields["description_hi"], eligible_role_id=_id(fields, "eligible_role"),
            previous_revision_id=_id(fields, "previous_revision"),
        )
        return redirect("development:path-detail", pk=result.pk)

    return _form(request, form, _("Edit learning path") if path else _("New learning path"), save, "development:path-list")


@never_cache
@login_required
@require_http_methods(FORM_METHODS)
def path_step(request, pk, step_id=None):
    _permit(request, services.CONFIGURE)
    path = get_object_or_404(LearningPath, pk=pk, status=LearningPath.Status.DRAFT)
    step = get_object_or_404(path.steps, pk=step_id) if step_id else None
    form = forms.LearningStepForm(request.POST if request.method == "POST" else None, initial={
        "position": step.position, "training_version": step.training_version_id, "is_required": step.is_required,
    } if step else {})

    def save(fields):
        services.save_path_step(
            request.user, pk, step_id=step_id, training_version_id=fields["training_version"].pk,
            position=fields["position"], is_required=fields["is_required"],
        )
        return redirect("development:path-detail", pk=pk)

    return _form(request, form, _("Edit learning step") if step else _("Add learning step"), save, "development:path-list")


@never_cache
@login_required
@require_http_methods(FORM_METHODS)
def path_step_remove(request, pk, step_id):
    _permit(request, services.CONFIGURE)
    path = get_object_or_404(LearningPath, pk=pk, status=LearningPath.Status.DRAFT)
    get_object_or_404(path.steps, pk=step_id)
    form = django_forms.Form(request.POST if request.method == "POST" else None)

    def remove(fields):
        services.remove_path_step(request.user, pk, step_id)
        return redirect("development:path-detail", pk=pk)

    return _form(request, form, _("Remove learning step"), remove, "development:path-list")


@never_cache
@login_required
@require_http_methods(FORM_METHODS)
def path_transition(request, pk, action):
    _permit(request, services.CONFIGURE)
    if action not in ("publish", "retire"):
        raise Http404
    get_object_or_404(LearningPath, pk=pk)
    form = django_forms.Form(request.POST if request.method == "POST" else None)

    def submit(fields):
        services.transition_path(request.user, pk, publish=action == "publish")
        return redirect("development:path-detail", pk=pk)

    title = _("Publish learning path") if action == "publish" else _("Retire learning path")
    return _form(request, form, title, submit, "development:path-list")


@never_cache
@login_required
@require_http_methods(FORM_METHODS)
def path_enroll(request, pk):
    _permit(request, services.ENROLL)
    path = get_object_or_404(services.visible_paths(request.user), pk=pk, status=LearningPath.Status.PUBLISHED)
    form = forms.LearningEnrollmentForm(
        request.POST if request.method == "POST" else None, actor=request.user, path=path,
    )

    def save(fields):
        enrollment = services.enroll_path(request.user, pk, fields["employee"].pk)
        return redirect("development:enrollment-detail", pk=enrollment.pk)

    return _form(request, form, _("Enroll in learning path"), save, "development:path-list")


@never_cache
@login_required
@require_http_methods(FORM_METHODS)
def prerequisite_list(request):
    _permit(request, services.CONFIGURE)
    form = forms.PrerequisiteForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        fields = form.cleaned_data
        try:
            configure_prerequisite(request.user, fields["training"].pk, fields["required_training"].pk)
        except ValidationError as error:
            add_validation_error(form, error)
        else:
            return redirect("development:prerequisite-list")
    queryset = TrainingPrerequisite.objects.select_related("training", "required_training")
    return render(request, TEMPLATES + "prerequisites.html", {"form": form, "page_obj": _page(request, queryset)})


@never_cache
@login_required
@require_POST
def prerequisite_disable(request, pk):
    _permit(request, services.CONFIGURE)
    edge = get_object_or_404(TrainingPrerequisite, pk=pk)
    try:
        configure_prerequisite(request.user, edge.training_id, edge.required_training_id, active=False)
    except ValidationError as error:
        form = forms.PrerequisiteForm()
        message = error.messages[0]
        queryset = TrainingPrerequisite.objects.select_related("training", "required_training")
        return render(request, TEMPLATES + "prerequisites.html", {
            "form": form, "page_obj": _page(request, queryset), "notice": message,
        }, status=400)
    return redirect("development:prerequisite-list")
