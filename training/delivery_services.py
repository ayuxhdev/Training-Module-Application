"""Scoped calendar, trainer directory, practical checklist and feedback operations."""

from collections import Counter
from datetime import date, datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.utils import timezone
from django.utils.translation import get_language, gettext as _

from accounts.lifecycle_authorization import require_lifecycle_permission, share_locked_first
from accounts.website_access import website_account_is_eligible
from audit.services import record_event
from config.model_utils import require
from organization.development_access import lock_employee_scope, scoped_employees
from organization.models import Employee

from .delivery_models import (
    PracticalChecklistCriterion, TrainerProfile, TrainingFeedbackQuestion, TrainingFeedbackSubmission,
)
from .localization import approved_hindi_content
from .models import PhysicalTrainingParticipant, PhysicalTrainingSession, TrainingAssignment, TrainingVersion
from .physical_models import lock_physical_assignment


CALENDAR_COMPANY = "training.view_company_training_calendar"
DIRECTORY_MANAGE = "training.manage_trainer_directory"
DIRECTORY_COMPANY = "training.view_company_trainer_directory"
CHECKLIST_CONFIGURE = "training.configure_practical_checklists"
FEEDBACK_CONFIGURE = "training.configure_training_feedback"
FEEDBACK_REVIEW = "training.review_training_feedback"
FEEDBACK_COMPANY = "training.view_company_training_feedback"
TRAINER_PERMISSIONS = ("training.record_physical_attendance", "training.record_practical_evaluation")
EVENT_LIMIT = 200
VERSION_QUESTION_LIMIT = 40


def _localized_prompt(question):
    return question.prompt_hi or question.prompt if get_language() == "hi" else question.prompt


def question_payload(question):
    return {
        "id": question.pk, "prompt": _localized_prompt(question),
        "kind": question.kind, "required": question.required,
        "maximum_rating": question.maximum_rating,
        "minimum_rating": getattr(question, "minimum_rating", None),
    }


def calendar_events(actor, *, start, end, employee_id=None, department_id=None,
                    trainer_id=None, training_id=None, status=""):
    """Merge visible events. Stable IDs and ISO dates support website and API use."""
    if not website_account_is_eligible(actor):
        raise PermissionDenied
    require(type(start) is date and type(end) is date, _("Choose a supported calendar date."))
    require(start.year >= 1000 and end.year < date.max.year, _("Choose a supported calendar date."))
    require(timedelta() <= end - start <= timedelta(days=92), _("Choose a calendar range of at most 93 days."))
    from organization.competency_services import visible_followups

    zone = timezone.get_current_timezone()
    range_start = datetime.combine(start, time.min, zone)
    range_end = datetime.combine(end + timedelta(days=1), time.min, zone)
    employees = scoped_employees(actor, CALENDAR_COMPANY)
    if employee_id is not None:
        employees = employees.filter(pk=employee_id)
    if department_id is not None:
        employees = employees.filter(department_id=department_id)

    explicit_employee_filter = employee_id is not None or department_id is not None
    sessions = calendar_sessions(actor, employees, employee_filter=explicit_employee_filter).filter(
        scheduled_at__gte=range_start, scheduled_at__lt=range_end,
    )

    deadlines = TrainingAssignment.objects.filter(
        employee__in=employees, due_at__gte=range_start, due_at__lt=range_end,
    )
    followups = visible_followups(actor).filter(scheduled_for__range=(start, end))
    if explicit_employee_filter:
        followups = followups.filter(employee__in=employees)
    if trainer_id is not None:
        sessions = sessions.filter(trainer_id=trainer_id)
        deadlines = deadlines.filter(physical_participations__session__trainer_id=trainer_id).distinct()
        followups = followups.none()
    if training_id is not None:
        sessions = sessions.filter(training_version__training_id=training_id)
        deadlines = deadlines.filter(training_version__training_id=training_id)
        followups = followups.filter(assignment__training_version__training_id=training_id)
    if status:
        sessions = sessions.filter(status=status)
        deadlines = deadlines.filter(status=status)
        followups = followups.filter(status=status)

    events = []
    hindi_requested = get_language() == "hi"
    for kind, rows, title_field, start_field in (
        ("session", sessions, "training_version__title", "scheduled_at"),
        ("deadline", deadlines, "training_version__title", "due_at"),
        ("followup", followups, "title", "scheduled_for"),
    ):
        fields = ("pk", title_field, start_field, "status")
        if hindi_requested and kind != "followup":
            fields += ("training_version_id",)
        for pk, title, starts_at, event_status, *version in rows.order_by(start_field, "pk").values_list(
            *fields,
        )[:EVENT_LIMIT + 1]:
            display_day = timezone.localtime(starts_at, zone) if isinstance(starts_at, datetime) else starts_at
            events.append({
                "kind": kind, "id": pk, "title": title, "starts_at": display_day.isoformat(), "status": event_status,
                "_version": version[0] if version else None,
            })
    events.sort(key=lambda event: (event["starts_at"], event["kind"], event["id"]))
    page = events[:EVENT_LIMIT]
    titles = {}
    if hindi_requested:
        version_ids = {event["_version"] for event in page if event["_version"] is not None}
        versions = TrainingVersion.objects.filter(pk__in=version_ids).select_related("hindi_translation")
        for version in versions:
            approved = approved_hindi_content(version)
            if approved:
                titles[version.pk] = approved["version.title"]
    for event in page:
        event["title"] = titles.get(event.pop("_version"), event["title"])
    return {"events": page, "truncated": len(events) > EVENT_LIMIT}


def calendar_sessions(actor, employees, *, employee_filter=False):
    sessions = PhysicalTrainingSession.objects.all()
    if not website_account_is_eligible(actor):
        return sessions.none()
    if actor.has_perm(CALENDAR_COMPANY) and not employee_filter:
        return sessions
    scope = Q(participants__assignment__employee__in=employees)
    if not employee_filter and any(actor.has_perm(permission) for permission in TRAINER_PERMISSIONS):
        scope |= Q(trainer_id=actor.pk)
    return sessions.filter(scope).distinct()


def session_conflicts(session):
    """Previews only. Callers authorize management of the subject session and receive a count."""
    if session.status != session.Status.SCHEDULED:
        return 0
    participants = session.participants.values("assignment__employee_id")
    others = PhysicalTrainingSession.objects.exclude(pk=session.pk).filter(status=session.Status.SCHEDULED)
    others = others.filter(
        Q(trainer_id=session.trainer_id) | Q(participants__assignment__employee_id__in=participants),
    )
    end = session.ends_at or session.scheduled_at
    if session.ends_at is None:
        starts_in_range = Q(scheduled_at=session.scheduled_at)
        spans_start = Q(scheduled_at__lte=session.scheduled_at, ends_at__gt=session.scheduled_at)
        overlap = starts_in_range | spans_start
    else:
        overlap = Q(scheduled_at__lt=end) & (
            Q(ends_at__gt=session.scheduled_at)
            | Q(ends_at__isnull=True, scheduled_at__gte=session.scheduled_at)
        )
    return others.filter(overlap).values("pk").distinct().count()


def trainer_candidates():
    users = get_user_model().objects
    codenames = [permission.split(".", 1)[1] for permission in TRAINER_PERMISSIONS]
    active_trainers = users.filter(is_active=True).filter(
        Q(is_superuser=True)
        | Q(user_permissions__content_type__app_label="training", user_permissions__codename__in=codenames)
        | Q(groups__permissions__content_type__app_label="training", groups__permissions__codename__in=codenames),
    )
    return Employee.objects.filter(is_active=True, user__in=active_trainers).order_by("display_name", "pk")


def visible_trainers(actor):
    return TrainerProfile.objects.filter(
        employee__in=trainer_candidates().filter(pk__in=scoped_employees(actor, DIRECTORY_COMPANY)),
        is_listed=True,
    ).select_related("employee__department").prefetch_related("competencies").order_by("employee__display_name", "pk")


@transaction.atomic
def save_trainer_profile(actor, employee_id, *, specializations, availability, is_listed, competency_ids):
    actor, employee = lock_employee_scope(actor, employee_id, DIRECTORY_MANAGE, DIRECTORY_COMPANY, own=True)
    if not trainer_candidates().filter(pk=employee.pk).exists():
        raise ValidationError(_("Choose an active employee with trainer or evaluator permission."))
    from organization.performance_models import Competency

    competencies = list(Competency.objects.filter(pk__in=competency_ids, is_active=True))
    require({item.pk for item in competencies} == set(competency_ids), _("Choose active competencies."))
    profile = TrainerProfile.objects.select_for_update().filter(employee=employee).first()
    if profile is None:
        profile = TrainerProfile(employee=employee)
    profile.specializations = specializations
    profile.availability = availability
    profile.is_listed = is_listed
    profile.save()
    profile.competencies.set(competencies)
    record_event(actor, "training.trainer_profile.saved", profile, after={
        "employee_id": employee.pk, "is_listed": is_listed, "competency_ids": sorted(competency_ids),
    })
    return profile


def question_configuration(mode):
    if mode == "checklists":
        return PracticalChecklistCriterion, CHECKLIST_CONFIGURE
    if mode == "feedback":
        return TrainingFeedbackQuestion, FEEDBACK_CONFIGURE
    raise Http404


@transaction.atomic
def save_version_question(actor, *, mode, version_id, question_id=None, **fields):
    model, permission = question_configuration(mode)
    version = TrainingVersion.objects.select_for_update().filter(pk=version_id).first()
    if version is None:
        raise Http404
    actor = require_lifecycle_permission(actor, permission, using=version._state.db)
    if not website_account_is_eligible(actor):
        raise PermissionDenied
    questions = model.objects.filter(training_version=version)
    if question_id is None:
        require(questions.count() < VERSION_QUESTION_LIMIT, _("This version has reached its question limit."))
        question = model(training_version=version)
    else:
        question = questions.select_for_update().filter(pk=question_id).first()
        if question is None:
            raise Http404
    for field, value in fields.items():
        if field not in {"position", "prompt", "prompt_hi", "required", "kind", "maximum_rating", "minimum_rating"}:
            raise ValidationError(_("An unsupported question field was provided."))
        setattr(question, field, value)
    question.save()
    record_event(actor, "training.delivery_question.saved", question, after={
        "training_version_id": version.pk, "position": question.position, "kind": question.kind,
        "required": question.required,
    })
    return question


def _own_feedback_assignment(actor, assignment_id):
    if not website_account_is_eligible(actor):
        raise Http404
    assignment = TrainingAssignment.objects.select_related("training_version", "employee").filter(
        pk=assignment_id, employee__user_id=actor.pk, employee__is_active=True, status=TrainingAssignment.Status.COMPLETED,
    ).first()
    if assignment is None:
        raise Http404
    return assignment


def feedback_questions(actor, assignment_id):
    assignment = _own_feedback_assignment(actor, assignment_id)
    questions = [question_payload(question) for question in assignment.training_version.feedback_questions.all()]
    return {
        "assignment_id": assignment.pk, "submitted": TrainingFeedbackSubmission.objects.filter(assignment=assignment).exists(),
        "questions": questions,
    }


def feedback_question_count(actor, assignment_id):
    return _own_feedback_assignment(actor, assignment_id).training_version.feedback_questions.count()


@transaction.atomic
def submit_training_feedback(actor, assignment_id, *, answers):
    ref = _own_feedback_assignment(actor, assignment_id)
    assignment = lock_physical_assignment(ref.pk, ref._state.db)
    if not (assignment.employee.is_active and assignment.employee.user_id == actor.pk
            and assignment.status == assignment.Status.COMPLETED):
        raise Http404
    current = share_locked_first(get_user_model().objects.using(ref._state.db).filter(pk=actor.pk, is_active=True))
    if current is None:
        raise PermissionDenied
    existing = TrainingFeedbackSubmission.objects.filter(assignment=assignment).first()
    if existing:
        require(existing.answers == answers, _("Feedback has already been submitted."))
        return existing
    feedback = TrainingFeedbackSubmission.objects.create(assignment=assignment, answers=answers, submitted_by=current)
    record_event(current, "training.feedback.submitted", feedback, after={"assignment_id": assignment.pk})
    return feedback


def visible_feedback(actor):
    if not website_account_is_eligible(actor) or not actor.has_perm(FEEDBACK_REVIEW):
        raise PermissionDenied
    return TrainingFeedbackSubmission.objects.filter(
        assignment__employee__in=scoped_employees(actor, FEEDBACK_COMPANY),
    ).exclude(assignment__employee__user_id=actor.pk)


def feedback_aggregates(actor, version_id):
    """Aggregate ratings and written response totals without exposing employee data."""
    return summarize_feedback(visible_feedback(actor).filter(assignment__training_version_id=version_id))


def summarize_feedback(submissions):
    """Summarize an already authorized feedback queryset."""
    counters = {}
    total = 0
    for answers in submissions.values_list("answers", flat=True).iterator(chunk_size=200):
        total += 1
        for question_id, value in answers.items():
            counters.setdefault(question_id, Counter())[str(value) if type(value) is int else "written"] += 1
    return {"submission_count": total, "responses": {key: dict(values) for key, values in counters.items()}}


def practical_checklist(actor, participant_id):
    from .physical_services import RECORD_PRACTICAL_EVALUATION, manageable_physical_sessions

    if not website_account_is_eligible(actor) or not actor.has_perm(RECORD_PRACTICAL_EVALUATION):
        raise PermissionDenied
    participant = PhysicalTrainingParticipant.objects.select_related(
        "session__training_version", "assignment__employee", "practical_evaluation",
    ).filter(
        pk=participant_id, session__in=manageable_physical_sessions(actor),
        assignment__employee__is_active=True,
        session__training_version__practical_maximum_marks__isnull=False,
    ).exclude(assignment__employee__user_id=actor.pk).first()
    if participant is None:
        raise Http404
    evaluation = getattr(participant, "practical_evaluation", None)
    return {
        "participant_id": participant.pk,
        "criteria": [question_payload(item) for item in participant.session.training_version.practical_checklist.all()],
        "answers": evaluation.checklist_answers if evaluation else {},
        "remarks": evaluation.remarks if evaluation else "",
        "marks_obtained": None if not evaluation or evaluation.marks_obtained is None else str(evaluation.marks_obtained),
        "status": evaluation.status if evaluation else "PENDING",
    }
