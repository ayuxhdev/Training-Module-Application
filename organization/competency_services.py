"""Scoped competency projections and audited employee development operations."""

from collections import defaultdict
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import OuterRef, Q, Subquery
from django.utils import timezone
from django.utils.translation import gettext as _

from accounts.lifecycle_authorization import require_lifecycle_permission
from accounts.website_access import website_account_is_eligible
from audit.services import record_event
from config.model_utils import require
from training.models import TrainingAssignment

from .competency_models import DevelopmentFollowUp, TrainingCompetencyObservation
from .development_access import lock_employee_scope, lock_reporting_hierarchy, scoped_employees
from .models import Employee
from .performance_models import (
    Competency, EvaluationCompetency, JobRoleCompetencyTarget, PerformanceEvaluation, RatingLevel,
    TrainingCompetencyMapping,
)
from .performance_services import EVALUATE, VIEW_EVALUATIONS, visible_evaluations

VIEW = "organization.view_competency_development"
COMPANY = "organization.view_company_competency_development"
PLAN = "organization.manage_development_followups"
REVIEW = "organization.review_development_followups"


class ObservationConflictError(ValidationError):
    """Raised when a competing observation revision already exists."""


def _scope(actor, *permissions, own=True):
    active = Employee.objects.filter(is_active=True)
    if not website_account_is_eligible(actor):
        return active.none()
    if any(actor.has_perm(permission) for permission in permissions):
        return scoped_employees(actor, COMPANY, own=own)
    return active.filter(user_id=actor.pk) if own else active.none()


def matrix_employees(actor, *, department_id=None, job_role_id=None, employee_id=None):
    employees = _scope(actor, VIEW)
    for field, value in (
        ("department_id", department_id), ("job_role_id", job_role_id), ("pk", employee_id),
    ):
        if value is not None:
            employees = employees.filter(**{field: value})
    return employees.order_by("display_name", "pk")


def _visible_ratings(actor, employee_ids):
    allowed = Q(evaluation__employee__user_id=actor.pk)
    if actor.has_perm(VIEW):
        allowed |= Q(evaluation__in=visible_evaluations(actor))
    return EvaluationCompetency.objects.filter(
        allowed,
        evaluation__employee_id__in=employee_ids,
        evaluation__status=PerformanceEvaluation.Status.FINALIZED,
        observed_value__isnull=False,
    )


def competency_history(actor, *, employee_id, competency_id):
    employees = matrix_employees(actor, employee_id=employee_id)
    return _visible_ratings(actor, employees.values("pk")).filter(
        competency_id=competency_id,
    ).select_related("evaluation__employee").order_by("-evaluation__period_end", "-pk")


def rating_payload(actor, item):
    """Private evaluator notes remain subject to existing performance permissions."""
    employee = item.evaluation.employee
    return {
        "evaluation_id": item.evaluation_id,
        "evaluated_on": item.evaluation.period_end.isoformat(),
        "competency": item.competency_name_snapshot,
        "scale": item.scale_name_snapshot,
        "observed_level": item.observed_label,
        "observed_value": item.observed_value,
        "expected_level": item.expected_label,
        "expected_value": item.expected_value,
        "evidence": item.evidence if employee.user_id != actor.pk else "",
    }


def _current_gap(target, observed, options):
    if target is None:
        return "NO_TARGET", None
    if observed is None:
        return "NO_EVIDENCE", None
    if observed.scale_id_snapshot != target.expected_level.scale_id or observed.rating_options != options:
        return "INCOMPARABLE", None
    gap = max(0, target.expected_level.value - observed.observed_value)
    return ("GAP" if gap else "MET"), gap


def competency_matrix(
    actor, *, department_id=None, job_role_id=None, employee_id=None,
    competency_id=None, gap_status=None, employee_ids=None,
):
    employees = matrix_employees(actor, department_id=department_id, job_role_id=job_role_id, employee_id=employee_id)
    if employee_ids is not None:
        employees = employees.filter(pk__in=employee_ids)
    employees = list(employees.select_related("department", "job_role"))
    if not employees:
        return []
    targets = JobRoleCompetencyTarget.objects.filter(
        job_role_id__in={employee.job_role_id for employee in employees}, job_role__is_active=True, is_active=True,
        competency__is_active=True, expected_level__scale__is_active=True,
    ).select_related("competency", "expected_level")
    latest = _visible_ratings(actor, [employee.pk for employee in employees])
    if competency_id is not None:
        targets = targets.filter(competency_id=competency_id)
        latest = latest.filter(competency_id=competency_id)
    newest = latest.filter(
        evaluation__employee_id=OuterRef("evaluation__employee_id"), competency_id=OuterRef("competency_id"),
    ).order_by("-evaluation__period_end", "-evaluation__finalized_at", "-pk")
    observations = defaultdict(dict)
    for item in latest.filter(pk=Subquery(newest.values("pk")[:1])).select_related("evaluation__employee"):
        observations[item.evaluation.employee_id][item.competency_id] = item
    by_role = defaultdict(dict)
    scale_ids = set()
    for target in targets:
        by_role[target.job_role_id][target.competency_id] = target
        scale_ids.add(target.expected_level.scale_id)
    options = defaultdict(list)
    levels = RatingLevel.objects.filter(scale_id__in=scale_ids).order_by("scale_id", "value")
    for scale_id, value, label in levels.values_list("scale_id", "value", "label"):
        options[scale_id].append({"value": value, "label": label})
    relevant = defaultdict(list)
    competency_ids = {pk for entries in [*by_role.values(), *observations.values()] for pk in entries}
    mappings = TrainingCompetencyMapping.objects.filter(
        competency_id__in=competency_ids, is_active=True, training__is_active=True,
        training__versions__status="PUBLISHED",
    ).values_list("competency_id", "training_id", "training__catalog_title").order_by(
        "training__catalog_title", "training_id",
    ).distinct()
    for competency_pk, training_id, title in mappings:
        relevant[competency_pk].append({"id": training_id, "title": title})

    rows = []
    for employee in employees:
        employee_targets = by_role[employee.job_role_id]
        ratings = observations[employee.pk]
        for pk in employee_targets.keys() | ratings.keys():
            target = employee_targets.get(pk)
            observed = ratings.get(pk)
            status, gap = _current_gap(target, observed, options[target.expected_level.scale_id] if target else ())
            if gap_status and status != gap_status:
                continue
            rows.append({
                "employee_id": employee.pk,
                "employee": employee.display_name,
                "department": employee.department.name,
                "job_role": employee.job_role.name,
                "competency_id": pk,
                "competency": target.competency.name if target else observed.competency_name_snapshot,
                "expected_value": target.expected_level.value if target else None,
                "expected_level": target.expected_level.label if target else None,
                "observed": rating_payload(actor, observed) if observed else None,
                "status": status,
                "gap": gap,
                "recommended_training": relevant[pk] if status == "GAP" else [],
            })
    return sorted(rows, key=lambda row: (row["employee"].casefold(), row["competency"].casefold(), row["competency_id"]))


def visible_training_observations(actor):
    queryset = TrainingCompetencyObservation.objects.filter(assignment__employee__in=_scope(actor, VIEW))
    visibility = Q(assignment__employee__user_id=actor.pk)
    if actor.has_perm(VIEW):
        visibility |= Q(evaluator_id=actor.pk)
        if actor.has_perm(COMPANY):
            visibility |= Q()
            return queryset
    return queryset.filter(visibility)


def observation_payload(actor, observation):
    employee = observation.assignment.employee
    return {
        "id": observation.pk,
        "assignment_id": observation.assignment_id,
        "training": observation.assignment.training_version.title,
        "employee_id": employee.pk,
        "employee": employee.display_name,
        "competency": observation.competency_name_snapshot,
        "competency_id": observation.competency_id,
        "phase": observation.phase,
        "evaluated_on": observation.evaluated_on.isoformat(),
        "observed_value": observation.observed_value,
        "observed_level": observation.observed_label,
        "expected_level": observation.expected_label,
        "scale": observation.scale_name_snapshot,
        "revision": observation.revision,
        "evaluator": observation.evaluator.get_username() if employee.user_id != actor.pk else "",
        "observations": observation.observations if employee.user_id != actor.pk else "",
    }


def training_comparison(actor, observation):
    if not visible_training_observations(actor).filter(pk=observation.pk).exists():
        raise PermissionDenied
    current = visible_training_observations(actor).filter(
        assignment_id=observation.assignment_id, competency_id=observation.competency_id,
        correction__isnull=True,
    ).select_related("assignment__employee", "assignment__training_version", "evaluator")
    by_phase = {item.phase: item for item in current}
    baseline = by_phase.get(TrainingCompetencyObservation.Phase.BASELINE)
    post = by_phase.get(TrainingCompetencyObservation.Phase.POST)
    comparable = bool(baseline and post and baseline.scale_id == post.scale_id and baseline.rating_options == post.rating_options)
    return {
        "baseline": observation_payload(actor, baseline) if baseline else None,
        "post": observation_payload(actor, post) if post else None,
        "comparable": comparable,
        "change": post.observed_value - baseline.observed_value if comparable else None,
    }


def evaluable_assignments(actor):
    if not actor.has_perms((EVALUATE, VIEW_EVALUATIONS, VIEW)):
        return TrainingAssignment.objects.none()
    return TrainingAssignment.objects.filter(
        employee__in=_scope(actor, VIEW, own=False),
    ).exclude(status=TrainingAssignment.Status.CANCELLED)


def _training_rating_snapshot(assignment, competency_id):
    rows = JobRoleCompetencyTarget.objects.filter(
        job_role_id=assignment.job_role_at_assignment_id, competency_id=competency_id, is_active=True,
        competency__is_active=True, expected_level__scale__is_active=True,
    ).order_by("expected_level__scale__levels__value").values_list(
        "competency__name", "expected_level__scale_id", "expected_level__scale__name",
        "expected_level__value", "expected_level__label",
        "expected_level__scale__levels__value", "expected_level__scale__levels__label",
    )
    entries = list(rows)
    require(bool(entries), _("Configure a rating target for this competency and the assignment job role."))
    name, scale, scale_name, expected, expected_label, _rating_value, _rating_label = entries[0]
    return {
        "competency_name_snapshot": name,
        "scale_id": scale,
        "scale_name_snapshot": scale_name,
        "expected_value": expected,
        "expected_label": expected_label,
        "rating_options": [{"value": row[5], "label": row[6]} for row in entries],
    }


@transaction.atomic
def record_training_observation(
    actor, *, assignment_id, competency_id, phase, rating, evaluated_on, observations="", corrects_id=None,
):
    assignment_ref = evaluable_assignments(actor).filter(pk=assignment_id).values("employee_id").first()
    if assignment_ref is None:
        raise PermissionDenied
    using = Employee.objects.db
    lock_reporting_hierarchy(using=using)
    assignment = TrainingAssignment.objects.select_for_update().filter(pk=assignment_id).first()
    if assignment is None or assignment.status == assignment.Status.CANCELLED:
        raise PermissionDenied
    current, _employee = lock_employee_scope(actor, assignment.employee_id, EVALUATE, COMPANY)
    require_lifecycle_permission(current, VIEW, using=using)
    require_lifecycle_permission(current, VIEW_EVALUATIONS, using=using)

    phase_choices = TrainingCompetencyObservation.Phase
    require(phase in phase_choices.values, _("Choose baseline or after training."))
    require(type(evaluated_on) is date and evaluated_on <= timezone.localdate(), _("Enter a valid evaluation date."))
    require(type(rating) is int, _("Choose a valid proficiency level."))
    if phase == phase_choices.BASELINE:
        require(
            assignment.started_at is None or evaluated_on < timezone.localdate(assignment.started_at),
            _("Record the baseline before training starts."),
        )
    else:
        require(
            assignment.completed_at is not None and evaluated_on >= timezone.localdate(assignment.completed_at),
            _("Record the post-training evaluation on or after assignment completion."),
        )
    latest = TrainingCompetencyObservation.objects.select_for_update().filter(
        assignment=assignment, competency_id=competency_id, phase=phase,
    ).order_by("-revision").first()
    if latest and latest.pk != corrects_id:
        if (
            latest.corrects_id == corrects_id and latest.evaluator_id == current.pk
            and latest.observed_value == rating and latest.evaluated_on == evaluated_on
            and latest.observations == observations
        ):
            return latest
        raise ObservationConflictError(_("An evaluation is already recorded. Open its latest revision to correct it."))
    if latest:
        if not visible_training_observations(current).filter(pk=latest.pk).exists():
            raise PermissionDenied
        snapshot = {
            field: getattr(latest, field) for field in (
                "competency_name_snapshot", "scale_id", "scale_name_snapshot",
                "expected_value", "expected_label", "rating_options",
            )
        }
    else:
        require(corrects_id is None, _("Choose the latest revision to correct."))
        snapshot = _training_rating_snapshot(assignment, competency_id)
    require(
        rating in {option["value"] for option in snapshot["rating_options"]},
        _("Choose a level from the recorded rating scale."),
    )
    observation = TrainingCompetencyObservation.objects.create(
        assignment=assignment, competency_id=competency_id, phase=phase, evaluated_on=evaluated_on,
        evaluator=current, observed_value=rating, observations=observations, corrects=latest,
        revision=latest.revision + 1 if latest else 1, **snapshot,
    )
    record_event(
        current, "organization.trainingcompetencyobservation.recorded", observation,
        after={"assignment_id": assignment.pk, "phase": phase, "corrects_id": corrects_id},
    )
    return observation


def visible_followups(actor):
    return DevelopmentFollowUp.objects.filter(employee__in=_scope(actor, VIEW, PLAN, REVIEW))


def followup_payload(actor, item):
    is_subject = item.employee.user_id == actor.pk
    return {
        "id": item.pk,
        "employee_id": item.employee_id,
        "employee": item.employee.display_name,
        "title": item.title,
        "objective": item.objective,
        "competency": item.competency.name if item.competency_id else None,
        "assignment_id": item.assignment_id,
        "reviewer": item.reviewer.get_username(),
        "scheduled_for": item.scheduled_for.isoformat(),
        "status": item.status,
        "observations": item.observations if not is_subject else "",
        "recommendation": item.recommendation,
        "may_complete": (
            not is_subject and item.status == item.Status.PENDING and item.reviewer_id == actor.pk and actor.has_perm(REVIEW)
        ),
        "may_cancel": not is_subject and item.status == item.Status.PENDING and actor.has_perm(PLAN),
    }


def followup_subjects(actor):
    return _scope(actor, PLAN, own=False) if actor.has_perm(PLAN) else Employee.objects.none()


def followup_reviewers(actor, employee):
    users = get_user_model().objects
    if employee is None or not followup_subjects(actor).filter(pk=employee.pk).exists():
        return users.none()
    codename = REVIEW.split(".", 1)[1]
    candidates = users.filter(is_active=True).exclude(pk=employee.user_id).filter(
        Q(is_superuser=True)
        | Q(user_permissions__content_type__app_label="organization", user_permissions__codename=codename)
        | Q(groups__permissions__content_type__app_label="organization", groups__permissions__codename=codename)
    ).distinct()
    eligible = [
        user.pk for user in candidates
        if user.has_perm(REVIEW) and scoped_employees(user, COMPANY, own=False).filter(pk=employee.pk).exists()
    ]
    return users.filter(pk__in=eligible).order_by(get_user_model().USERNAME_FIELD, "pk")


@transaction.atomic
def create_followup(
    actor, *, employee_id, title, objective, reviewer_id, scheduled_for=None,
    competency_id=None, assignment_id=None, interval_days=None,
):
    current, employee = lock_employee_scope(actor, employee_id, PLAN, COMPANY)
    reviewer_probe = get_user_model().objects.filter(pk=reviewer_id, is_active=True).first()
    require(reviewer_probe is not None, _("Choose an authorized reviewer."))
    reviewer, _employee = lock_employee_scope(reviewer_probe, employee_id, REVIEW, COMPANY)
    today = timezone.localdate()
    if interval_days is not None:
        require(
            type(interval_days) is int and 1 <= interval_days <= 3650 and scheduled_for is None,
            _("Enter a review date or a delay between 1 and 3650 days."),
        )
        scheduled_for = today + timedelta(days=interval_days)
    require(type(scheduled_for) is date and scheduled_for >= today, _("Choose a review date today or later."))
    require(bool(title.strip() and objective.strip()), _("Enter a subject and objective."))
    if assignment_id is not None:
        require(
            TrainingAssignment.objects.filter(pk=assignment_id, employee=employee).exclude(
                status=TrainingAssignment.Status.CANCELLED,
            ).exists(),
            _("Choose an assignment that belongs to this employee."),
        )
    if competency_id is not None:
        require(Competency.objects.filter(pk=competency_id, is_active=True).exists(), _("Choose an active competency."))
    followup = DevelopmentFollowUp.objects.create(
        employee=employee, title=title, objective=objective, created_by=current, reviewer=reviewer,
        scheduled_for=scheduled_for, competency_id=competency_id, assignment_id=assignment_id, interval_days=interval_days,
    )
    from notifications.services import create_development_followup_notification

    create_development_followup_notification(followup)
    record_event(
        current, "organization.developmentfollowup.created", followup,
        after={"employee_id": employee.pk, "reviewer_id": reviewer.pk, "scheduled_for": scheduled_for.isoformat()},
    )
    return followup


@transaction.atomic
def resolve_followup(actor, pk, *, action, observations="", recommendation=""):
    destinations = {"complete": DevelopmentFollowUp.Status.COMPLETED, "cancel": DevelopmentFollowUp.Status.CANCELLED}
    require(action in destinations, _("Choose whether to complete or cancel the follow-up."))
    reference = visible_followups(actor).filter(pk=pk).values("employee_id").first()
    if reference is None:
        raise PermissionDenied
    current, employee = lock_employee_scope(actor, reference["employee_id"], REVIEW if action == "complete" else PLAN, COMPANY)
    followup = DevelopmentFollowUp.objects.select_for_update().get(pk=pk, employee=employee)
    if action == "complete" and followup.reviewer_id != current.pk:
        raise PermissionDenied
    if followup.status != followup.Status.PENDING:
        if followup.status == destinations[action] and followup.resolved_by_id == current.pk:
            return followup
        raise ValidationError(_("This follow-up already has a recorded outcome."))
    require(bool(observations.strip()), _("Record review observations or a cancellation reason."))
    followup.status = destinations[action]
    followup.observations = observations
    followup.recommendation = recommendation
    followup.resolved_at = timezone.now()
    followup.resolved_by = current
    followup.save()
    record_event(
        current, "organization.developmentfollowup.resolved", followup,
        before={"status": followup.Status.PENDING}, after={"status": followup.status},
    )
    return followup
