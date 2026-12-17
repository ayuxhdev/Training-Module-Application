"""Scoped, transactional workforce development workflows."""

import json
from hashlib import sha256

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext as _

from accounts.lifecycle_authorization import require_lifecycle_permission, share_locked_first
from accounts.website_access import website_account_is_eligible
from audit.services import audit_snapshot, record_event
from training.assignment_errors import is_mysql_unique_constraint_conflict
from training.forms import TrainingAssignmentForm
from training.localization import approved_hindi_content
from training.models import Training, TrainingAssignment, TrainingVersion, latest_published_version_for_versions
from training.permissions import COMPANY_ASSIGNMENT_PERMISSION, TEAM_ASSIGNMENT_PERMISSION, assignable_employees
from training.prerequisites import lock_prerequisite_catalog

from .development_access import lock_employee_scope, lock_reporting_hierarchy, scoped_employees
from .development_models import (
    DevelopmentMilestone, DevelopmentPlan, LearningPath, LearningPathEnrollment, LearningPathStep, TrainingRequest,
)
from .models import Employee, JobRole
from .performance_models import Competency, TrainingNeed
from .performance_services import visible_training_needs


COMPANY = "organization.view_company_development"
MANAGE = "organization.manage_development_plans"
REVIEW_PLAN = "organization.review_development_plans"
NOMINATE = "organization.nominate_training"
REVIEW_REQUEST = "organization.review_training_requests"
CONFIGURE = "organization.configure_learning_paths"
ENROLL = "organization.enroll_learning_paths"


class StaleDevelopmentError(ValidationError):
    """Raised when a development plan or learning path changed before saving."""


def plan_version_token(plan):
    payload = {
        "id": plan.pk,
        "status": plan.status,
        "title": plan.title,
        "objectives": plan.objectives,
        "review_notes": plan.review_notes,
        "updated_at": plan.updated_at.isoformat() if plan.updated_at else "",
        "milestones": [
            [
                pk, status, title, activity, target_date.isoformat(), progress_notes,
                competency_id, training_id, training_need_id, assignment_id, updated_at.isoformat() if updated_at else "",
            ]
            for pk, status, title, activity, target_date, progress_notes,
            competency_id, training_id, training_need_id, assignment_id, updated_at in plan.milestones.order_by("pk").values_list(
                "pk", "status", "title", "activity", "target_date", "progress_notes",
                "competency_id", "training_id", "training_need_id", "assignment_id", "updated_at",
            )
        ],
    }
    return sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:24]


def path_version_token(path):
    payload = {
        "id": path.pk,
        "status": path.status,
        "title": path.title,
        "description": path.description,
        "title_hi": path.title_hi,
        "description_hi": path.description_hi,
        "eligible_role_id": path.eligible_role_id,
        "updated_at": path.updated_at.isoformat() if path.updated_at else "",
        "steps": [
            [pk, position, is_required, training_version_id, updated_at.isoformat() if updated_at else ""]
            for pk, position, is_required, training_version_id, updated_at in path.steps.order_by(
                "position", "pk",
            ).values_list("pk", "position", "is_required", "training_version_id", "updated_at")
        ],
    }
    return sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:24]


def _can_use(actor, permission):
    return website_account_is_eligible(actor) and actor.has_perm(permission)


def _require_actor(actor, permission, *, using):
    if not _can_use(actor, permission):
        raise PermissionDenied
    current = require_lifecycle_permission(actor, permission, using=using)
    if not website_account_is_eligible(current):
        raise PermissionDenied
    return current


def _staff_scope(actor, *permissions):
    if any(_can_use(actor, permission) for permission in permissions):
        return scoped_employees(actor, COMPANY, own=False)
    return Employee.objects.none()


def _self(actor):
    if not website_account_is_eligible(actor):
        return Employee.objects.none()
    return Employee.objects.filter(user_id=actor.pk, is_active=True)


def plan_subjects(actor):
    return _staff_scope(actor, MANAGE)


def request_subjects(actor):
    return _self(actor) | _staff_scope(actor, NOMINATE)


def enrollment_subjects(actor):
    return _staff_scope(actor, ENROLL)


def visible_plans(actor):
    personal = Q(employee__in=_self(actor)) & ~Q(status=DevelopmentPlan.Status.DRAFT)
    staff = Q(employee__in=_staff_scope(actor, MANAGE, REVIEW_PLAN))
    if not _can_use(actor, COMPANY):
        staff &= Q(owner_id=actor.pk) | Q(reviewer_id=actor.pk)
    return DevelopmentPlan.objects.filter(personal | staff).select_related("employee", "owner", "reviewer")


def visible_requests(actor):
    staff = Q(employee__in=_staff_scope(actor, NOMINATE, REVIEW_REQUEST))
    if not _can_use(actor, REVIEW_REQUEST):
        staff &= Q(requested_by_id=actor.pk)
    return TrainingRequest.objects.filter(
        Q(employee__in=_self(actor)) | staff,
    ).select_related("employee", "training", "requested_by", "reviewer")


def visible_enrollments(actor):
    employees = _self(actor) | enrollment_subjects(actor)
    return LearningPathEnrollment.objects.filter(employee__in=employees).select_related("employee", "path")


def visible_paths(actor):
    if _can_use(actor, CONFIGURE):
        return LearningPath.objects.all()
    personal = Q(pk__in=visible_enrollments(actor).values("path_id"))
    if _can_use(actor, ENROLL):
        subjects = enrollment_subjects(actor)
        if subjects.exists():
            personal |= Q(status=LearningPath.Status.PUBLISHED) & (
                Q(eligible_role__isnull=True) | Q(eligible_role__in=subjects.values("job_role_id"))
            )
    return LearningPath.objects.filter(personal)


def eligible_reviewers(actor, employee=None):
    users = get_user_model().objects
    subjects = plan_subjects(actor)
    if employee is not None:
        subjects = subjects.filter(pk=employee.pk)
    subject_ids = list(subjects.values_list("pk", flat=True))
    if not subject_ids:
        return users.none()
    candidates = users.filter(is_active=True).exclude(pk=actor.pk).filter(
        Q(is_superuser=True)
        | Q(user_permissions__content_type__app_label="organization", user_permissions__codename="review_development_plans")
        | Q(groups__permissions__content_type__app_label="organization", groups__permissions__codename="review_development_plans")
    ).distinct()
    ids = [
        reviewer.pk for reviewer in candidates
        if _staff_scope(reviewer, REVIEW_PLAN).filter(pk__in=subject_ids).exists()
    ]
    return users.filter(pk__in=ids).order_by(get_user_model().USERNAME_FIELD, "pk")


@transaction.atomic
def create_plan(actor, *, employee_id, reviewer_id, title, objectives, period_start, period_end):
    current, employee = lock_employee_scope(actor, employee_id, MANAGE, COMPANY)
    if not eligible_reviewers(current, employee).filter(pk=reviewer_id).exists():
        raise ValidationError({"reviewer": _("Choose a different authorized reviewer for this employee.")})
    plan = DevelopmentPlan.objects.create(
        employee=employee, owner=current, reviewer_id=reviewer_id, title=title, objectives=objectives,
        period_start=period_start, period_end=period_end,
    )
    record_event(current, "organization.developmentplan.created", plan, after={"employee_id": employee.pk})
    return plan


def _lock_visible_plan(actor, plan_id, permission):
    ref = get_object_or_404(visible_plans(actor).select_related(None).only("employee_id"), pk=plan_id)
    current, employee = lock_employee_scope(actor, ref.employee_id, permission, COMPANY)
    plan = get_object_or_404(DevelopmentPlan.objects.select_for_update(), pk=plan_id, employee=employee)
    if permission == MANAGE and current.pk != plan.owner_id and not current.has_perm(COMPANY):
        raise PermissionDenied
    if permission != MANAGE and current.pk != plan.reviewer_id and not current.has_perm(COMPANY):
        raise PermissionDenied
    return current, plan


@transaction.atomic
def edit_plan(actor, plan_id, *, title, objectives, expected_token=None):
    current, plan = _lock_visible_plan(actor, plan_id, MANAGE)
    if expected_token is not None and plan_version_token(plan) != expected_token:
        raise StaleDevelopmentError(_("This development plan changed since you opened it. Reload before saving."))
    if plan.status != DevelopmentPlan.Status.DRAFT:
        raise ValidationError(_("Only draft development plans can be edited."))
    if (plan.title, plan.objectives) != (title, objectives):
        plan.title, plan.objectives = title, objectives
        plan.save()
        record_event(current, "organization.developmentplan.updated", plan, after={"status": plan.status})
    return plan


_PLAN_ACTIONS = {
    "submit": (DevelopmentPlan.Status.DRAFT, DevelopmentPlan.Status.REVIEW, MANAGE),
    "return": (DevelopmentPlan.Status.REVIEW, DevelopmentPlan.Status.DRAFT, REVIEW_PLAN),
    "approve": (DevelopmentPlan.Status.REVIEW, DevelopmentPlan.Status.APPROVED, REVIEW_PLAN),
    "activate": (DevelopmentPlan.Status.APPROVED, DevelopmentPlan.Status.ACTIVE, MANAGE),
    "complete": (DevelopmentPlan.Status.ACTIVE, DevelopmentPlan.Status.COMPLETED, MANAGE),
}


@transaction.atomic
def transition_plan(actor, plan_id, action, *, notes="", expected_token=None):
    if action == "cancel":
        source, target, permission = None, DevelopmentPlan.Status.CANCELLED, REVIEW_PLAN
    else:
        try:
            source, target, permission = _PLAN_ACTIONS[action]
        except KeyError:
            raise ValidationError(_("Choose a valid development plan action.")) from None
    current, plan = _lock_visible_plan(actor, plan_id, permission)
    if permission == REVIEW_PLAN and (
        current.pk == plan.owner_id
        or (current.pk != plan.reviewer_id and not current.has_perm(COMPANY))
    ):
        raise PermissionDenied
    if expected_token is not None and plan_version_token(plan) != expected_token:
        raise StaleDevelopmentError(_("This development plan changed since you opened it. Reload before saving."))
    if plan.status == target:
        return plan
    if source is not None and plan.status != source:
        raise ValidationError(_("This development plan cannot move to the selected status."))
    if target == DevelopmentPlan.Status.REVIEW and not plan.milestones.exists():
        raise ValidationError(_("Add a milestone before requesting review."))
    if target == DevelopmentPlan.Status.COMPLETED and plan.milestones.exclude(status=DevelopmentMilestone.Status.COMPLETED).exists():
        raise ValidationError(_("Complete the plan milestones first."))
    if action in ("return", "cancel") and not notes.strip():
        raise ValidationError(_("Enter the reason for this decision."))
    before = plan.status
    plan.status = target
    if action in ("approve", "return") and notes:
        plan.review_notes = notes
    plan.save()
    record_event(current, "organization.developmentplan.transitioned", plan, before={"status": before},
                 after={"status": target}, reason=notes if action in ("return", "cancel") else "")
    return plan


def _eligible_need(actor, plan, need_id):
    if need_id is None:
        return None
    need = visible_training_needs(actor).filter(pk=need_id, evaluation_item__evaluation__employee_id=plan.employee_id).first()
    if need is None:
        raise ValidationError({"training_need": _("Choose an authorized training recommendation for this employee.")})
    return need


@transaction.atomic
def save_milestone(actor, plan_id, *, title, activity, target_date, competency_id=None, training_id=None,
                   training_need_id=None, milestone_id=None, expected_token=None):
    current, plan = _lock_visible_plan(actor, plan_id, MANAGE)
    if expected_token is not None and plan_version_token(plan) != expected_token:
        raise StaleDevelopmentError(_("This development plan changed since you opened it. Reload before saving."))
    if plan.status != DevelopmentPlan.Status.DRAFT:
        raise ValidationError(_("Only draft development plans can be edited."))
    need = _eligible_need(current, plan, training_need_id)
    if need and training_id not in (None, need.training_id):
        raise ValidationError({"training": _("Choose the training associated with the selected recommendation.")})
    row = (get_object_or_404(DevelopmentMilestone.objects.select_for_update(), pk=milestone_id, plan=plan)
           if milestone_id else DevelopmentMilestone(plan=plan))
    row.title, row.activity, row.target_date = title, activity, target_date
    row.competency_id, row.training_need, row.training_id = (
        competency_id, need, need.training_id if need else training_id,
    )
    row.save()
    record_event(current, "organization.developmentmilestone.saved", row, after={"plan_id": plan.pk})
    return row


@transaction.atomic
def remove_milestone(actor, plan_id, milestone_id, *, expected_token=None):
    current, plan = _lock_visible_plan(actor, plan_id, MANAGE)
    if expected_token is not None and plan_version_token(plan) != expected_token:
        raise StaleDevelopmentError(_("This development plan changed since you opened it. Reload before saving."))
    row = get_object_or_404(DevelopmentMilestone.objects.select_for_update(), pk=milestone_id, plan=plan)
    if TrainingRequest.objects.filter(milestone=row).exists():
        raise ValidationError(_("A milestone referenced by a training request cannot be removed."))
    row.validate_delete()
    record_event(current, "organization.developmentmilestone.removed", row, before={"plan_id": plan.pk})
    row.delete()


@transaction.atomic
def update_milestone_progress(actor, plan_id, milestone_id, *, status, notes="", assignment_id=None, expected_token=None):
    current, plan = _lock_visible_plan(actor, plan_id, MANAGE)
    if expected_token is not None and plan_version_token(plan) != expected_token:
        raise StaleDevelopmentError(_("This development plan changed since you opened it. Reload before saving."))
    if plan.status != DevelopmentPlan.Status.ACTIVE:
        raise ValidationError(_("Record milestone progress only for an active plan."))
    row = get_object_or_404(DevelopmentMilestone.objects.select_for_update(), pk=milestone_id, plan=plan)
    before = {"status": row.status, "assignment_id": row.assignment_id}
    if status not in DevelopmentMilestone.Status.values:
        raise ValidationError({"status": _("Choose a valid milestone status.")})
    row.status, row.progress_notes, row.assignment_id = status, notes, assignment_id
    row.save()
    record_event(current, "organization.developmentmilestone.progressed", row, before=before,
                 after={"status": row.status, "assignment_id": row.assignment_id})
    return row


def request_key(training_id, title):
    normalized = f"training:{training_id}" if training_id else "title:" + " ".join(title.casefold().split())
    return sha256(normalized.encode("utf-8")).hexdigest()


@transaction.atomic
def submit_request(actor, *, employee_id, justification, training_id=None, requested_title="",
                   competency_id=None, milestone_id=None):
    is_personal = _self(actor).filter(pk=employee_id).exists()
    current, employee = lock_employee_scope(actor, employee_id, None if is_personal else NOMINATE, COMPANY, own=is_personal)
    if training_id is not None and not Training.objects.filter(
        pk=training_id, is_active=True, versions__status=TrainingVersion.Status.PUBLISHED,
    ).exists():
        raise ValidationError({"training": _("Choose an active, published training version.")})
    if competency_id is not None and not Competency.objects.filter(pk=competency_id, is_active=True).exists():
        raise ValidationError({"competency": _("Choose an active competency.")})
    if milestone_id is not None and not DevelopmentMilestone.objects.filter(
        pk=milestone_id, plan__in=visible_plans(current).filter(employee=employee),
    ).exists():
        raise ValidationError({"milestone": _("Choose an authorized milestone for this employee.")})
    key = request_key(training_id, requested_title)
    repeat = TrainingRequest.objects.select_for_update().filter(employee=employee, open_key=key).first()
    if repeat:
        if repeat.requested_by_id == current.pk and (
            repeat.justification, repeat.competency_id, repeat.milestone_id,
        ) == (justification, competency_id, milestone_id):
            return repeat
        raise ValidationError(_("An active request for this training already exists."))
    item = TrainingRequest.objects.create(
        employee=employee, requested_by=current, training_id=training_id, requested_title=requested_title,
        justification=justification, competency_id=competency_id, milestone_id=milestone_id, open_key=key,
    )
    record_event(current, "organization.trainingrequest.submitted", item, after={
        "employee_id": employee.pk, "training_id": training_id,
    })
    return item


def _lock_assignment_training(training_id, *, using):
    versions = list(TrainingVersion.objects.using(using).select_for_update().filter(
        training_id=training_id,
    ).order_by("pk"))
    if not versions:
        return None
    training = lock_prerequisite_catalog(training_id, using=using)
    if not training.is_active:
        return None
    fresh_ids = list(training.versions.order_by("pk").values_list("pk", flat=True))
    if fresh_ids != [version.pk for version in versions]:
        raise ValidationError(_("The available versions changed. Reload and try again."))
    return latest_published_version_for_versions(versions)


def _resulting_assignment(actor, employee, version, due_date):
    if not assignable_employees(actor).filter(pk=employee.pk).exists():
        raise PermissionDenied
    permission = COMPANY_ASSIGNMENT_PERMISSION if actor.has_perm(COMPANY_ASSIGNMENT_PERMISSION) else TEAM_ASSIGNMENT_PERMISSION
    require_lifecycle_permission(actor, permission, using=employee._state.db)
    assignment = TrainingAssignment.objects.select_for_update().filter(
        employee=employee, training_version=version,
    ).first()
    if assignment:
        if assignment.status == TrainingAssignment.Status.CANCELLED:
            raise ValidationError(_("A cancelled assignment cannot fulfil this request."))
        if due_date is not None and (assignment.due_at is None or timezone.localdate(assignment.due_at) != due_date):
            raise ValidationError({"due_date": _("Leave the date blank to use the existing assignment deadline.")})
        return assignment
    form = TrainingAssignmentForm(user=actor, data={
        "employee": employee.pk, "training_version": version.pk, "due_date": due_date,
    })
    if not form.is_valid():
        raise ValidationError(form.errors.as_data())
    assignment = form.save(assigned_by=actor)
    record_event(actor, "training.trainingassignment.created", assignment, after=audit_snapshot(assignment))
    return assignment


@transaction.atomic
def review_request(actor, request_id, *, approve, reason, training_id=None, due_date=None):
    if not _can_use(actor, REVIEW_REQUEST):
        raise PermissionDenied
    if type(approve) is not bool or not reason.strip():
        raise ValidationError({"reason": _("Choose a decision and enter the reason.")})
    ref = get_object_or_404(visible_requests(actor).select_related(None).only("employee_id"), pk=request_id)
    using = ref._state.db
    lock_reporting_hierarchy(using=using)
    item = get_object_or_404(TrainingRequest.objects.select_for_update(), pk=request_id)
    if item.requested_by_id == actor.pk or item.employee.user_id == actor.pk:
        raise PermissionDenied
    resolved = item.status in (TrainingRequest.Status.APPROVED, TrainingRequest.Status.REJECTED)
    if training_id is not None and item.training_id not in (None, training_id):
        raise ValidationError({"training": _("An existing course request must use the requested course.")})
    if not approve and (due_date is not None or training_id is not None):
        raise ValidationError(_("A rejected request cannot create an assignment."))
    resolved_training_id = item.training_id or training_id
    version = _lock_assignment_training(resolved_training_id, using=using) if approve and not resolved and resolved_training_id else None
    if not resolved and training_id is not None and item.training_id is None and version is None:
        raise ValidationError({"training": _("Choose an active, published training version.")})
    if version is not None:
        # Existing form saves lock JobRole then User before their final writes.
        share_locked_first(JobRole.objects.using(using).filter(pk=item.employee.job_role_id))
        get_user_model().objects.using(using).select_for_update().get(pk=actor.pk)
    current, employee = lock_employee_scope(actor, item.employee_id, REVIEW_REQUEST, COMPANY)
    if item.requested_by_id == current.pk:
        raise PermissionDenied
    if resolved:
        desired = TrainingRequest.Status.APPROVED if approve else TrainingRequest.Status.REJECTED
        if (item.reviewer_id == current.pk and item.status == desired and item.reason == reason
                and (due_date is None or item.assignment_id and item.assignment.due_at
                     and timezone.localdate(item.assignment.due_at) == due_date)):
            return item
        raise ValidationError(_("This request already has a recorded decision."))
    if approve and version is None and due_date is not None:
        raise ValidationError({"due_date": _("Set a deadline only when the request can become an assignment.")})
    if approve and version is None and item.status == TrainingRequest.Status.WAITING and item.reviewer_id == current.pk and item.reason == reason:
        return item
    before = {"status": item.status}
    if not approve:
        item.status = TrainingRequest.Status.REJECTED
    elif version is None:
        item.status = TrainingRequest.Status.WAITING
    else:
        item.assignment = _resulting_assignment(current, employee, version, due_date)
        item.training_id = resolved_training_id
        item.status = TrainingRequest.Status.APPROVED
    if item.status != TrainingRequest.Status.WAITING:
        item.open_key = None
    item.reviewer, item.reviewed_at, item.reason = current, timezone.now(), reason
    item.save()
    record_event(current, "organization.trainingrequest.reviewed", item, before=before, after={
        "status": item.status, "assignment_id": item.assignment_id,
    })
    return item


@transaction.atomic
def save_path(actor, *, title, description="", title_hi="", description_hi="", eligible_role_id=None,
              previous_revision_id=None, path_id=None, expected_token=None):
    if not _can_use(actor, CONFIGURE):
        raise PermissionDenied
    path = get_object_or_404(LearningPath.objects.select_for_update(), pk=path_id) if path_id else LearningPath(
        previous_revision_id=previous_revision_id,
    )
    current = _require_actor(actor, CONFIGURE, using=LearningPath.objects.db)
    if path_id and expected_token is not None and path_version_token(path) != expected_token:
        raise StaleDevelopmentError(_("This learning path changed since you opened it. Reload before saving."))
    if path.status != LearningPath.Status.DRAFT:
        raise ValidationError(_("Only draft learning paths can be edited."))
    if not path_id:
        path.created_by = current
    path.title, path.description, path.title_hi, path.description_hi, path.eligible_role_id = (
        title, description, title_hi, description_hi, eligible_role_id,
    )
    try:
        path.save()
    except IntegrityError as exc:
        if path_id or not previous_revision_id or not is_mysql_unique_constraint_conflict(
            exc, LearningPath, "previous_revision_id",
        ):
            raise
        raise StaleDevelopmentError(_("This learning path already has a newer revision.")) from exc
    record_event(current, "organization.learningpath.saved", path, after={"status": path.status})
    return path


@transaction.atomic
def save_path_step(actor, path_id, *, training_version_id, position, is_required, step_id=None, expected_token=None):
    if not _can_use(actor, CONFIGURE):
        raise PermissionDenied
    path = get_object_or_404(LearningPath.objects.select_for_update(), pk=path_id)
    version = get_object_or_404(TrainingVersion.objects.select_for_update(), pk=training_version_id)
    lock_prerequisite_catalog(version.training_id, using=version._state.db)
    current = _require_actor(actor, CONFIGURE, using=path._state.db)
    if expected_token is not None and path_version_token(path) != expected_token:
        raise StaleDevelopmentError(_("This learning path changed since you opened it. Reload before saving."))
    step = (get_object_or_404(LearningPathStep.objects.select_for_update(), pk=step_id, path=path)
            if step_id else LearningPathStep(path=path))
    step.training_version, step.position, step.is_required = version, position, is_required
    step.save()
    record_event(current, "organization.learningpathstep.saved", step, after={"path_id": path.pk, "position": position})
    return step


@transaction.atomic
def remove_path_step(actor, path_id, step_id, *, expected_token=None):
    if not _can_use(actor, CONFIGURE):
        raise PermissionDenied
    path = get_object_or_404(LearningPath.objects.select_for_update(), pk=path_id)
    step = get_object_or_404(LearningPathStep.objects.select_for_update(), pk=step_id, path=path)
    current = _require_actor(actor, CONFIGURE, using=path._state.db)
    if expected_token is not None and path_version_token(path) != expected_token:
        raise StaleDevelopmentError(_("This learning path changed since you opened it. Reload before saving."))
    step.validate_delete()
    record_event(current, "organization.learningpathstep.removed", step, before={"path_id": path.pk})
    step.delete()


def _lock_step_versions(path):
    version_ids = list(path.steps.values_list("training_version_id", flat=True))
    versions = list(TrainingVersion.objects.filter(pk__in=version_ids).select_for_update().order_by("pk"))
    catalogs = {
        pk: lock_prerequisite_catalog(pk, using=path._state.db)
        for pk in sorted({version.training_id for version in versions})
    }
    if any(version.status != TrainingVersion.Status.PUBLISHED or not catalogs[version.training_id].is_active for version in versions):
        raise ValidationError(_("Every learning step needs active, published training."))


@transaction.atomic
def transition_path(actor, path_id, *, publish, expected_token=None):
    if not _can_use(actor, CONFIGURE):
        raise PermissionDenied
    path = get_object_or_404(LearningPath.objects.select_for_update(), pk=path_id)
    target = LearningPath.Status.PUBLISHED if publish else LearningPath.Status.RETIRED
    if publish and path.status == LearningPath.Status.DRAFT:
        _lock_step_versions(path)
    current = _require_actor(actor, CONFIGURE, using=path._state.db)
    if expected_token is not None and path_version_token(path) != expected_token:
        raise StaleDevelopmentError(_("This learning path changed since you opened it. Reload before saving."))
    if path.status == target:
        return path
    before = path.status
    path.status = target
    path.save()
    record_event(current, "organization.learningpath.transitioned", path, before={"status": before}, after={"status": target})
    return path


@transaction.atomic
def enroll_path(actor, path_id, employee_id):
    if not _can_use(actor, ENROLL):
        raise PermissionDenied
    using = LearningPathEnrollment.objects.db
    lock_reporting_hierarchy(using=using)
    path = get_object_or_404(visible_paths(actor).select_for_update(), pk=path_id)
    existing = LearningPathEnrollment.objects.filter(path=path, employee_id=employee_id).first()
    if existing is None:
        _lock_step_versions(path)
    current, employee = lock_employee_scope(actor, employee_id, ENROLL, COMPANY)
    if existing:
        return existing
    enrollment = LearningPathEnrollment.objects.create(
        path=path, employee=employee, role_at_enrollment_id=employee.job_role_id, enrolled_by=current,
    )
    record_event(current, "organization.learningpath.enrolled", enrollment, after={
        "path_id": path.pk, "employee_id": employee.pk, "role_id": employee.job_role_id,
    })
    return enrollment


def localized_path_description(path, language):
    if language == "hi" and path.description_hi.strip():
        return path.description_hi
    return path.description


def path_progress(enrollment, language="en"):
    path = enrollment.path
    steps = list(path.steps.select_related("training_version__hindi_translation").all())
    assignments = {
        row.training_version_id: row for row in TrainingAssignment.objects.filter(
            employee_id=enrollment.employee_id,
            training_version_id__in=[step.training_version_id for step in steps],
        ).exclude(status=TrainingAssignment.Status.CANCELLED)
    }
    required = completed = 0
    items = []
    for step in steps:
        assignment = assignments.get(step.training_version_id)
        # Keep the existing approved content projection for pinned versions.
        hindi = approved_hindi_content(step.training_version) if language == "hi" else None
        status = assignment.status if assignment else "NOT_ASSIGNED"
        required += step.is_required
        completed += step.is_required and status == TrainingAssignment.Status.COMPLETED
        items.append({
            "id": step.pk, "position": step.position, "required": step.is_required,
            "title": hindi["version.title"] if hindi else step.training_version.title,
            "training_version_id": step.training_version_id,
            "version_number": step.training_version.version_number,
            "assignment_id": assignment.pk if assignment else None, "status": status,
        })
    return {
        "id": enrollment.pk, "path_id": path.pk, "employee_id": enrollment.employee_id,
        "title": path.title_hi if language == "hi" and path.title_hi else path.title,
        "description": localized_path_description(path, language),
        "status": path.status, "required_count": required, "completed_count": completed, "steps": items,
    }


def plan_payload(plan, *, milestones=None):
    if milestones is None:
        milestones = plan.milestones.select_related("competency", "training")
    return {
        "id": plan.pk, "employee_id": plan.employee_id, "employee_name": plan.employee.display_name,
        "title": plan.title, "objectives": plan.objectives, "status": plan.status,
        "period_start": plan.period_start.isoformat(), "period_end": plan.period_end.isoformat(),
        "review_notes": plan.review_notes,
        "milestones": [
            {
                "id": row.pk, "title": row.title, "activity": row.activity, "status": row.status,
                "target_date": row.target_date.isoformat(), "progress_notes": row.progress_notes,
                "competency": row.competency.name if row.competency_id else None,
                "training": row.training.catalog_title if row.training_id else None,
                "assignment_id": row.assignment_id,
            } for row in milestones
        ],
    }


def request_payload(item):
    return {
        "id": item.pk, "employee_id": item.employee_id, "employee_name": item.employee.display_name,
        "title": item.training.catalog_title if item.training_id else item.requested_title,
        "training_id": item.training_id, "status": item.status, "justification": item.justification,
        "reason": item.reason, "assignment_id": item.assignment_id, "requested_by_id": item.requested_by_id,
        "reviewer_id": item.reviewer_id, "requested_at": item.created_at.isoformat(),
        "reviewed_at": item.reviewed_at.isoformat() if item.reviewed_at else None,
    }
