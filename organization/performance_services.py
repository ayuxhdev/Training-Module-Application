"""Scoped evaluation, deterministic recommendation and atomic review services."""

import json
from hashlib import sha256

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _

from accounts.lifecycle_authorization import require_lifecycle_permission, share_locked_first
from accounts.website_access import website_account_is_eligible
from audit.services import audit_snapshot, record_event
from training.assignment_errors import is_mysql_unique_constraint_conflict
from training.forms import TrainingAssignmentForm
from training.models import Training, TrainingAssignment, TrainingVersion, latest_published_version_for_versions
from training.permissions import (
    COMPANY_ASSIGNMENT_PERMISSION,
    TEAM_ASSIGNMENT_PERMISSION,
    assignable_employees,
    can_assign_company_training,
    can_assign_team_training,
)

from .models import Employee, JobRole
from .performance_models import (
    Competency, EvaluationCompetency, JobRoleCompetencyTarget, PerformanceEvaluation,
    RatingLevel, RatingScale, TrainingCompetencyMapping, TrainingNeed,
)
from .scopes import employee_scope

VIEW_EVALUATIONS = "organization.view_performanceevaluation"
EVALUATE = "organization.evaluate_employees"
REVIEW = "organization.review_training_needs"
VIEW_COMPANY = "organization.view_company_performance"
CONFIGURE = "organization.configure_performance"
CONFIGURATION_MODELS = (RatingScale, RatingLevel, Competency, JobRoleCompetencyTarget, TrainingCompetencyMapping)
CONFIGURATION_UNIQUE_KEYS = {
    RatingScale: "name",
    RatingLevel: "perf_unique_rating_value",
    Competency: "name",
    JobRoleCompetencyTarget: "perf_unique_role_target",
    TrainingCompetencyMapping: "perf_unique_training_mapping",
}


def _may_view(actor):
    return website_account_is_eligible(actor) and actor.has_perm(VIEW_EVALUATIONS)


def _scoped_employees(actor):
    if actor.has_perm(VIEW_COMPANY):
        return Employee.objects.exclude(user=actor)
    return employee_scope(actor).exclude(user=actor)


def evaluation_employees(actor):
    if not _may_view(actor) or not actor.has_perm(EVALUATE):
        return Employee.objects.none()
    return _scoped_employees(actor).filter(is_active=True)


def visible_evaluations(actor):
    if not _may_view(actor):
        return PerformanceEvaluation.objects.none()
    evaluations = PerformanceEvaluation.objects.filter(employee__in=_scoped_employees(actor))
    if actor.has_perm(VIEW_COMPANY):
        return evaluations
    # A reporting change must not expose another evaluator's history to
    # the incoming manager. A named reviewer still needs current scope.
    return evaluations.filter(Q(evaluator=actor) | Q(reviewer=actor, status=PerformanceEvaluation.Status.FINALIZED))


def visible_training_needs(actor):
    return TrainingNeed.objects.filter(evaluation_item__evaluation__in=visible_evaluations(actor))


def needs_readiness_summary(actor):
    no_finalized = not PerformanceEvaluation.objects.filter(
        pk__in=visible_evaluations(actor).filter(
            status=PerformanceEvaluation.Status.FINALIZED,
        ).values("pk"),
    ).exists()
    no_mappings = not TrainingCompetencyMapping.objects.filter(is_active=True).exists()
    no_published_training = not TrainingVersion.objects.filter(
        status=TrainingVersion.Status.PUBLISHED,
        training__is_active=True,
    ).exists()
    return {
        "no_finalized_evaluations": no_finalized,
        "no_active_mappings": no_mappings,
        "no_published_training": no_published_training,
    }


class DraftConflictError(ValidationError):
    """Raised when an evaluation draft revision no longer matches the stored record."""


def _scope_contains(actor, employee):
    return employee.user_id != actor.pk and _scoped_employees(actor).filter(pk=employee.pk).exists()


def eligible_reviewers(actor, employee=None):
    """Return only reviewers with present access to at least one eligible subject."""
    users = get_user_model().objects
    subjects = evaluation_employees(actor)
    if employee is not None:
        subjects = subjects.filter(pk=employee.pk)
    subject_ids = set(subjects.values_list("pk", flat=True))
    if not subject_ids:
        return users.none()

    # Candidate discovery alone grants no authority. Verify each user's
    # current effective permissions and reporting scope.
    permission = VIEW_EVALUATIONS.split(".", 1)[1]
    candidates = users.filter(is_active=True).exclude(pk=actor.pk).filter(
        Q(is_superuser=True)
        | Q(user_permissions__content_type__app_label="organization", user_permissions__codename=permission)
        | Q(groups__permissions__content_type__app_label="organization", groups__permissions__codename=permission)
    ).distinct()
    ids = [
        reviewer.pk for reviewer in candidates
        if _may_view(reviewer) and reviewer.has_perm(REVIEW)
        and _scoped_employees(reviewer).filter(pk__in=subject_ids).exists()
    ]
    return users.filter(pk__in=ids).order_by(get_user_model().USERNAME_FIELD, "pk")


def _lock_hierarchy():
    # Supported reporting-line and linked-account mutations use this
    # Employee order before touching User or Group.
    list(Employee.objects.order_by("pk").select_for_update().values_list("pk", flat=True))


def _lock_actor(actor, permission):
    using = Employee.objects.db
    current = require_lifecycle_permission(actor, permission, using=using)
    if not website_account_is_eligible(current):
        raise PermissionDenied
    return current


def _require_subject_authority(current, employee):
    using = employee._state.db
    require_lifecycle_permission(current, VIEW_EVALUATIONS, using=using)
    if employee.user_id == current.pk:
        raise PermissionDenied
    if current.has_perm(VIEW_COMPANY):
        require_lifecycle_permission(current, VIEW_COMPANY, using=using)
        return
    group = share_locked_first(current.groups.filter(name="Manager"))
    if group is None or not _scope_contains(current, employee):
        raise PermissionDenied


def _criteria_snapshot(employee):
    # A single SQL query takes a consistent view of all active targets and
    # the levels of each target's scale. Drafts retain those original choices.
    rows = JobRoleCompetencyTarget.objects.filter(
        job_role_id=employee.job_role_id, job_role__is_active=True, is_active=True,
        competency__is_active=True, expected_level__scale__is_active=True,
    ).values_list(
        "competency_id", "competency__name", "competency__description",
        "expected_level__scale_id", "expected_level__scale__name",
        "expected_level__value", "expected_level__label",
        "expected_level__scale__levels__value", "expected_level__scale__levels__label",
    ).order_by("competency_id", "expected_level__scale__levels__value")
    criteria = {}
    for competency_id, name, description, scale_id, scale_name, expected, expected_label, value, label in rows:
        criterion = criteria.setdefault(competency_id, {
            "competency_id": competency_id,
            "competency_name_snapshot": name,
            "competency_description_snapshot": description,
            "scale_id_snapshot": scale_id,
            "scale_name_snapshot": scale_name,
            "expected_value": expected,
            "expected_label": expected_label,
            "rating_options": [],
        })
        criterion["rating_options"].append({"value": value, "label": label})
    return criteria.values()


@transaction.atomic
def create_evaluation(actor, *, employee_id, period_start, period_end, reviewer_id=None, remarks=""):
    if not _may_view(actor) or not actor.has_perm(EVALUATE):
        raise PermissionDenied
    _lock_hierarchy()
    employee = Employee.objects.filter(pk=employee_id, is_active=True).first()
    if employee is None:
        raise PermissionDenied
    role = share_locked_first(JobRole.objects.filter(pk=employee.job_role_id))
    if role is None:
        raise ValidationError(_("The employee's job role is no longer available."))
    if reviewer_id is not None:
        if reviewer_id in {actor.pk, employee.user_id}:
            raise ValidationError(_("Choose a different authorized reviewer."))
        # Keep User lock order consistent when two people nominate each other.
        locked_users = {}
        for user_id in sorted((actor.pk, reviewer_id)):
            locked_users[user_id] = share_locked_first(get_user_model().objects.filter(pk=user_id))
        reviewer = locked_users[reviewer_id]
        if reviewer is None:
            raise ValidationError(_("Choose an available reviewer."))
        reviewer = _lock_actor(reviewer, REVIEW)
        _require_subject_authority(reviewer, employee)
    current = _lock_actor(actor, EVALUATE)
    _require_subject_authority(current, employee)
    criteria = _criteria_snapshot(employee)
    if not criteria:
        raise ValidationError(_("Configure active competency targets for the employee's job role first."))
    evaluation = PerformanceEvaluation.objects.create(
        employee=employee, evaluator=current, reviewer_id=reviewer_id, period_start=period_start,
        period_end=period_end, remarks=remarks, job_role_name_snapshot=role.name,
    )
    for criterion in criteria:
        EvaluationCompetency.objects.create(evaluation=evaluation, **criterion)
    record_event(current, "organization.performanceevaluation.created", evaluation,
                 after={"employee_id": employee.pk, "reviewer_id": reviewer_id})
    return evaluation


def _create_training_needs(evaluation, items):
    gaps = {item.competency_id: item for item in items if item.gap}
    mappings = TrainingCompetencyMapping.objects.filter(
        competency_id__in=gaps, is_active=True, training__is_active=True,
    ).order_by("competency_id", "training_id").values_list("competency_id", "training_id")
    for competency_id, training_id in mappings:
        item = gaps[competency_id]
        # Refresh cached relation so TrainingNeed.clean sees the saved FINALIZED state.
        item.evaluation = evaluation
        TrainingNeed.objects.create(
            evaluation_item=item, training_id=training_id,
            reason=f"{item.competency_name_snapshot}: observed {item.observed_label} ({item.observed_value}), "
                   f"expected {item.expected_label} ({item.expected_value}).",
        )


def _matches_finalized_submission(evaluation, items, *, observations, remarks):
    if evaluation.remarks != remarks:
        return False
    for item in items:
        submitted = observations.get(item.pk)
        if submitted is None:
            continue
        if (
            submitted["observed_value"] != item.observed_value
            or submitted["evidence"] != item.evidence
            or submitted["remarks"] != item.remarks
        ):
            return False
    return True


@transaction.atomic
def save_observations(actor, evaluation_id, *, observations, remarks, expected_revision, finalize=False):
    if not _may_view(actor) or not actor.has_perm(EVALUATE):
        raise PermissionDenied
    _lock_hierarchy()
    evaluation = PerformanceEvaluation.objects.select_for_update().filter(pk=evaluation_id, evaluator=actor).first()
    if evaluation is None:
        raise PermissionDenied
    current = _lock_actor(actor, EVALUATE)
    employee = evaluation.employee
    _require_subject_authority(current, employee)
    if type(expected_revision) is not int or expected_revision < 1:
        raise ValidationError(_("Reload the evaluation draft before saving."))
    items = list(evaluation.items.select_for_update().order_by("pk"))
    if not set(observations).issubset({item.pk for item in items}):
        raise ValidationError(_("An observation did not belong to this evaluation."))
    if evaluation.status == PerformanceEvaluation.Status.FINALIZED:
        if finalize:
            if (
                expected_revision == evaluation.draft_revision - 1
                and _matches_finalized_submission(evaluation, items, observations=observations, remarks=remarks)
            ):
                return evaluation
            raise DraftConflictError(
                _("This evaluation has changed since you loaded it. Reload the current evaluation before trying again.")
            )
        if expected_revision != evaluation.draft_revision:
            raise DraftConflictError(
                _("This evaluation has changed since you loaded it. Reload the current evaluation before trying again.")
            )
        raise ValidationError(_("Finalized evaluations cannot be edited."))
    if expected_revision != evaluation.draft_revision:
        raise DraftConflictError(
            _("This evaluation draft changed since you opened it. Reload the current evaluation before saving.")
        )
    if not employee.is_active:
        raise ValidationError(_("Only active employees can be evaluated."))
    for item in items:
        if item.pk in observations:
            values = observations[item.pk]
            item.observed_value = values["observed_value"]
            item.evidence = values["evidence"]
            item.remarks = values["remarks"]
            item.save()
    evaluation.remarks = remarks
    evaluation.draft_revision += 1
    if finalize:
        evaluation.status = PerformanceEvaluation.Status.FINALIZED
        evaluation.finalized_at = timezone.now()
    evaluation.save()
    if finalize:
        _create_training_needs(evaluation, items)
    record_event(current, "organization.performanceevaluation.finalized" if finalize
                 else "organization.performanceevaluation.updated", evaluation,
                 after={"status": evaluation.status, "draft_revision": evaluation.draft_revision})
    return evaluation


def _lock_assignment_authority(actor, employee, training_id, evaluation):
    # Match the manual assignment operation's order before holding User:
    # Employee -> TrainingVersion -> Training -> JobRole -> User.
    versions = TrainingVersion.objects.filter(training_id=training_id).order_by("pk")
    linked = TrainingNeed.objects.filter(
        evaluation_item__evaluation=evaluation, training_id=training_id, status=TrainingNeed.Status.APPROVED,
    ).values_list("assignment_id", "assignment__training_version_id").order_by("pk").first()
    try:
        with transaction.atomic():
            # The builder takes Training before TrainingVersion. Never wait
            # while holding the opposite side of that lock order.
            locked_versions = list(versions.select_for_update(nowait=True))
            training = Training.objects.select_for_update(nowait=True).get(pk=training_id)
    except OperationalError as exc:
        if not exc.args or exc.args[0] != 3572:  # MySQL ER_LOCK_NOWAIT
            raise
        raise ValidationError(_("Training is being edited. Reload and retry.")) from exc
    if not training.is_active:
        raise ValidationError(_("This training is no longer active."))
    if [item.pk for item in locked_versions] != list(versions.values_list("pk", flat=True)):
        raise ValidationError(_("The available versions changed. Reload and retry."))
    assignment_id = linked[0] if linked else None
    if linked:
        version = next((item for item in locked_versions if item.pk == linked[1]), None)
    else:
        version = latest_published_version_for_versions(locked_versions)
    if version is None:
        raise ValidationError(_("Publish an eligible version of the recommended training first."))
    if share_locked_first(JobRole.objects.filter(pk=employee.job_role_id)) is None:
        raise ValidationError(_("The employee's job role is no longer available."))
    # The assignment form takes an exclusive User lock. Take it before
    # permission checks to avoid a shared-to-exclusive upgrade.
    current = get_user_model().objects.select_for_update().filter(pk=actor.pk).first()
    if not website_account_is_eligible(current):
        raise PermissionDenied
    if can_assign_company_training(current):
        permission = COMPANY_ASSIGNMENT_PERMISSION
    elif can_assign_team_training(current):
        permission = TEAM_ASSIGNMENT_PERMISSION
        if share_locked_first(current.groups.filter(name="Manager")) is None:
            raise PermissionDenied
    else:
        raise PermissionDenied
    require_lifecycle_permission(current, permission, using=employee._state.db)
    if not assignable_employees(current).filter(pk=employee.pk).exists():
        raise PermissionDenied
    if assignment_id is not None:
        assignment = TrainingAssignment.objects.select_for_update().get(pk=assignment_id)
        if assignment.status == TrainingAssignment.Status.CANCELLED:
            raise ValidationError(_("The existing training need assignment was cancelled."))
        return version, assignment
    return version, None


@transaction.atomic
def review_training_need(actor, need_id, *, approve, remarks="", due_date=None):
    if not _may_view(actor) or not actor.has_perm(REVIEW):
        raise PermissionDenied
    if type(approve) is not bool:
        raise ValidationError(_("Choose whether to approve or reject this training need."))
    desired_status = TrainingNeed.Status.APPROVED if approve else TrainingNeed.Status.REJECTED
    _lock_hierarchy()
    # Lock the evaluation before its recommendation, without locking
    # joined User or Training rows in a database-dependent order.
    evaluation_id = TrainingNeed.objects.filter(pk=need_id).values_list("evaluation_item__evaluation_id", flat=True).first()
    if evaluation_id is None:
        raise PermissionDenied
    evaluation = PerformanceEvaluation.objects.select_for_update().get(pk=evaluation_id)
    employee = evaluation.employee
    if (
        not _scope_contains(actor, employee) or evaluation.evaluator_id == actor.pk
        or (not actor.has_perm(VIEW_COMPANY) and evaluation.reviewer_id != actor.pk)
    ):
        raise PermissionDenied
    need = TrainingNeed.objects.select_for_update().get(pk=need_id)
    assignment = None
    version = None
    if approve and need.status == TrainingNeed.Status.PENDING:
        if not employee.is_active:
            raise ValidationError(_("Only active employees can receive a training assignment."))
        version, assignment = _lock_assignment_authority(actor, employee, need.training_id, evaluation)

    current = _lock_actor(actor, REVIEW)
    _require_subject_authority(current, employee)
    if evaluation.evaluator_id == current.pk or (
        not current.has_perm(VIEW_COMPANY) and evaluation.reviewer_id != current.pk
    ):
        raise PermissionDenied
    if need.status != TrainingNeed.Status.PENDING:
        if need.status == desired_status and need.reviewed_by_id == current.pk:
            return need
        raise ValidationError(_("This training need already has a recorded decision."))
    if not approve:
        if not remarks.strip():
            raise ValidationError({"remarks": _("Enter a reason for rejecting this training need.")})
        if due_date is not None:
            raise ValidationError({"due_date": _("A rejected training need has no assignment deadline.")})
    else:
        if assignment is None:
            form = TrainingAssignmentForm(user=current, data={
                "employee": employee.pk, "training_version": version.pk, "due_date": due_date,
            })
            if not form.is_valid():
                raise ValidationError(form.errors.as_data())
            assignment = form.save(assigned_by=current)
            record_event(current, "training.trainingassignment.created", assignment, after=audit_snapshot(assignment))
        elif due_date is not None and (
            assignment.due_at is None or due_date != timezone.localtime(assignment.due_at).date()
        ):
            raise ValidationError(_("This training need shares an existing assignment. Leave the due date blank to use it."))
    need.status = desired_status
    need.reviewed_by = current
    need.reviewed_at = timezone.now()
    need.review_remarks = remarks
    need.assignment = assignment
    need.save()
    record_event(current, "organization.trainingneed.reviewed", need, after={
        "status": need.status, "assignment_id": need.assignment_id,
    })
    return need


class ConfigurationConflictError(DraftConflictError):
    """Raised when a performance configuration record changed before saving."""


def configuration_version_token(record):
    values = {}
    for field in record._meta.concrete_fields:
        if field.name == "created_at":
            continue
        value = getattr(record, field.attname)
        values[field.attname] = value.isoformat() if hasattr(value, "isoformat") else value
    return sha256(json.dumps(values, sort_keys=True).encode("utf-8")).hexdigest()[:24]


@transaction.atomic
def save_configuration(actor, form, *, expected_token=None):
    if not website_account_is_eligible(actor) or not actor.has_perm(CONFIGURE):
        raise PermissionDenied
    model = form._meta.model
    if model not in CONFIGURATION_MODELS or not form.is_valid():
        raise ValidationError(_("Choose valid performance configuration values."))
    instance = form.save(commit=False)
    # Lock referenced catalog rows before authorization so an assignment
    # or catalog edit cannot invert the Training / User order.
    if model is TrainingCompetencyMapping:
        share_locked_first(Training.objects.filter(pk=instance.training_id))
    locked = model.objects.select_for_update().get(pk=instance.pk) if instance.pk is not None else None
    current = _lock_actor(actor, CONFIGURE)
    if expected_token is not None and locked is not None and configuration_version_token(locked) != expected_token:
        raise ConfigurationConflictError(_("This configuration record changed since you opened it. Reload before saving."))
    try:
        instance.save()
    except IntegrityError as exc:
        if not is_mysql_unique_constraint_conflict(exc, model, CONFIGURATION_UNIQUE_KEYS[model]):
            raise
        raise ConfigurationConflictError(_("This configuration record already exists.")) from exc
    record_event(current, "organization.performance_configuration.saved", instance)
    return instance
