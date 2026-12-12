"""Scoped, transactional physical training operations."""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _

from accounts.lifecycle_authorization import require_lifecycle_permission
from accounts.website_access import website_account_is_eligible
from audit.services import record_event

from .models import PhysicalTrainingParticipant, PhysicalTrainingSession, PracticalEvaluation, TrainingVersion
from .physical_models import lock_physical_assignment


MANAGE_PHYSICAL_SESSIONS = "training.manage_physical_sessions"
RECORD_PHYSICAL_ATTENDANCE = "training.record_physical_attendance"
RECORD_PRACTICAL_EVALUATION = "training.record_practical_evaluation"


class TrainerEligibilityError(ValidationError):
    """A selected trainer no longer or never met this version's requirements."""


def required_physical_trainer_permissions(version):
    permissions = []
    if version.attendance_required:
        permissions.append(RECORD_PHYSICAL_ATTENDANCE)
    if version.requires_practical_evaluation:
        permissions.append(RECORD_PRACTICAL_EVALUATION)
    return tuple(permissions)


def eligible_physical_trainers(version, *, using=None):
    user_model = get_user_model()
    users = user_model.objects.using(using) if using else user_model.objects
    queryset = users.filter(is_active=True).exclude(employee__is_active=False)
    permissions = required_physical_trainer_permissions(version)
    if not permissions:
        return queryset.none()
    for permission in permissions:
        app_label, codename = permission.split(".", 1)
        queryset = queryset.filter(
            Q(is_superuser=True)
            | Q(user_permissions__content_type__app_label=app_label, user_permissions__codename=codename)
            | Q(groups__permissions__content_type__app_label=app_label, groups__permissions__codename=codename)
        )
    return queryset.distinct().order_by("username", "pk")


def manageable_physical_sessions(actor):
    sessions = PhysicalTrainingSession.objects.all()
    if not website_account_is_eligible(actor):
        return sessions.none()
    if actor.has_perm(MANAGE_PHYSICAL_SESSIONS):
        return sessions
    if actor.has_perm(RECORD_PHYSICAL_ATTENDANCE) or actor.has_perm(RECORD_PRACTICAL_EVALUATION):
        return sessions.filter(trainer_id=actor.pk)
    return sessions.none()


def qualifying_participation(assignment, *, participant_id=None, evidence_cutoff=None):
    version = assignment.training_version
    if not version.uses_physical_delivery or not (version.attendance_required or version.requires_practical_evaluation):
        return None
    participants = assignment.physical_participations.filter(
        session__training_version_id=assignment.training_version_id,
        session__status__in=(PhysicalTrainingSession.Status.SCHEDULED, PhysicalTrainingSession.Status.COMPLETED),
    )
    if participant_id is not None:
        participants = participants.filter(pk=participant_id)
    if version.attendance_required:
        participants = participants.filter(attendance=PhysicalTrainingParticipant.Attendance.PRESENT)
        if evidence_cutoff is not None:
            participants = participants.filter(attendance_recorded_at__lte=evidence_cutoff)
    if version.requires_practical_evaluation:
        if version.practical_passing_marks is None:
            return None
        participants = participants.filter(
            practical_evaluation__status=PracticalEvaluation.Status.FINALIZED,
            practical_evaluation__marks_obtained__gte=version.practical_passing_marks,
            practical_evaluation__marks_obtained__lte=version.practical_maximum_marks,
        ).filter(
            Q(practical_evaluation__checklist_passed=True)
            | Q(practical_evaluation__checklist_passed__isnull=True, session__training_version__practical_checklist__isnull=True),
        )
        if evidence_cutoff is not None:
            participants = participants.filter(practical_evaluation__evaluated_at__lte=evidence_cutoff)
    return participants.order_by("session__scheduled_at", "pk").first()


def learner_physical_status(assignment):
    """Return only participant-visible evidence for an already authorized assignment."""
    version = assignment.training_version
    if not version.uses_physical_delivery:
        return None
    participations = assignment.physical_participations.filter(
        session__training_version_id=assignment.training_version_id,
    ).select_related("session", "practical_evaluation").order_by("session__scheduled_at", "pk")
    sessions = []
    for participant in participations:
        session = participant.session
        evaluation = getattr(participant, "practical_evaluation", None)
        practical_status = None
        practical_passed = None
        if version.requires_practical_evaluation:
            practical_status = evaluation.status if evaluation else PracticalEvaluation.Status.PENDING
            if evaluation and evaluation.status == PracticalEvaluation.Status.FINALIZED:
                practical_passed = evaluation.passed
        sessions.append({
            "id": session.pk,
            "scheduled_at": session.scheduled_at,
            "location": session.location,
            "instructions": session.instructions,
            "status": session.status,
            "attendance": participant.attendance,
            "practical_status": practical_status,
            "practical_passed": practical_passed,
        })
    return {
        "attendance_required": version.attendance_required,
        "practical_required": version.requires_practical_evaluation,
        "physical_complete": qualifying_participation(assignment) is not None,
        "sessions": sessions,
    }


def _authorize(actor, permission, using, *, session=None):
    if not website_account_is_eligible(actor):
        raise PermissionDenied
    current = require_lifecycle_permission(actor, permission, using=using)
    if not website_account_is_eligible(current):
        raise PermissionDenied
    if session and current.pk != session.trainer_id:
        current = require_lifecycle_permission(current, MANAGE_PHYSICAL_SESSIONS, using=using)
    return current


def _require_trainer_permissions(version, trainer, using):
    if not website_account_is_eligible(trainer):
        raise TrainerEligibilityError(_("Choose an active trainer."))
    permissions = required_physical_trainer_permissions(version)
    if not permissions:
        raise TrainerEligibilityError(_("The training version has no attendance or practical evaluation requirement."))
    for permission in permissions:
        try:
            require_lifecycle_permission(trainer, permission, using=using)
        except PermissionDenied:
            raise TrainerEligibilityError(
                _("Choose a trainer with all permissions required by this training version.")
            ) from None


def _session_snapshot(session):
    return {
        "version_id": session.training_version_id,
        "scheduled_at": session.scheduled_at.isoformat(),
        "ends_at": session.ends_at.isoformat() if session.ends_at else None,
        "trainer_id": session.trainer_id,
        "status": session.status,
    }


def _lock_session(session_id):
    ref = PhysicalTrainingSession.objects.values("training_version_id").get(pk=session_id)
    TrainingVersion.objects.select_for_update().get(pk=ref["training_version_id"])
    return PhysicalTrainingSession.objects.select_for_update().get(pk=session_id)


@transaction.atomic
def create_physical_session(actor, version_id, *, scheduled_at, location, trainer_id, instructions="", remarks="", ends_at=None):
    version = TrainingVersion.objects.select_for_update().get(pk=version_id)
    using = version._state.db
    actor = _authorize(actor, MANAGE_PHYSICAL_SESSIONS, using)
    session = PhysicalTrainingSession(
        training_version=version, scheduled_at=scheduled_at, location=location,
        trainer_id=trainer_id, instructions=instructions, remarks=remarks, ends_at=ends_at,
    )
    _require_trainer_permissions(version, session.trainer, using)
    session.save(using=using)
    record_event(actor, "training.physical_session.created", session, after=_session_snapshot(session))
    return session


@transaction.atomic
def update_physical_session(actor, session_id, *, scheduled_at, location, trainer_id, instructions="", remarks="", ends_at=None):
    session = _lock_session(session_id)
    using = session._state.db
    actor = _authorize(actor, MANAGE_PHYSICAL_SESSIONS, using)
    before = _session_snapshot(session)
    session.scheduled_at = scheduled_at
    session.ends_at = ends_at
    session.location = location
    session.trainer_id = trainer_id
    session.instructions = instructions
    session.remarks = remarks
    _require_trainer_permissions(session.training_version, session.trainer, using)
    session.save(using=using)
    record_event(actor, "training.physical_session.updated", session, before=before, after=_session_snapshot(session))
    return session


@transaction.atomic
def set_physical_session_status(actor, session_id, *, status):
    session = _lock_session(session_id)
    using = session._state.db
    actor = _authorize(actor, MANAGE_PHYSICAL_SESSIONS, using)
    if session.status == status:
        return session
    if status not in (session.Status.COMPLETED, session.Status.CANCELLED):
        raise ValidationError(_("Choose Completed or Cancelled."))
    before = _session_snapshot(session)
    session.status = status
    session.save(using=using)
    record_event(actor, "training.physical_session.status_changed", session, before=before, after=_session_snapshot(session))
    return session


@transaction.atomic
def add_physical_participant(actor, session_id, *, assignment_id):
    session = PhysicalTrainingSession.objects.get(pk=session_id)
    assignment = lock_physical_assignment(assignment_id, session._state.db)
    if assignment.training_version_id != session.training_version_id:
        raise ValidationError(_("The assignment does not belong to this session's training version."))
    session = PhysicalTrainingSession.objects.select_for_update().get(pk=session_id)
    using = session._state.db
    actor = _authorize(actor, MANAGE_PHYSICAL_SESSIONS, using)
    employee = assignment.employee
    if not employee.is_active or employee.user_id == actor.pk:
        raise PermissionDenied
    participant = PhysicalTrainingParticipant.objects.filter(session=session, assignment=assignment).first()
    if participant is not None:
        return participant
    participant = PhysicalTrainingParticipant.objects.create(session=session, assignment=assignment)
    record_event(actor, "training.physical_participant.added", participant, after={"assignment_id": assignment_id})
    return participant


def _lock_participant(participant_id):
    ref = PhysicalTrainingParticipant.objects.get(pk=participant_id)
    ref.lock_parents(ref._state.db)
    return PhysicalTrainingParticipant.objects.select_for_update().get(pk=participant_id)


def _authorize_evidence(actor, participant, permission):
    session = participant.session
    assignment = participant.assignment
    actor = _authorize(actor, permission, participant._state.db, session=session)
    if not assignment.employee.is_active or assignment.employee.user_id == actor.pk:
        raise PermissionDenied
    return actor


@transaction.atomic
def record_physical_attendance(actor, participant_id, *, attendance):
    from .completion import reconcile_assignment

    participant = _lock_participant(participant_id)
    actor = _authorize_evidence(actor, participant, RECORD_PHYSICAL_ATTENDANCE)
    if attendance not in (participant.Attendance.PRESENT, participant.Attendance.ABSENT):
        raise ValidationError(_("Choose Present or Absent."))
    if participant.attendance == attendance:
        return participant
    before = {
        "attendance": participant.attendance,
        "recorded_by_id": participant.attendance_by_id,
        "recorded_at": participant.attendance_recorded_at.isoformat() if participant.attendance_recorded_at else None,
    }
    participant.attendance = attendance
    participant.attendance_by = actor
    participant.attendance_recorded_at = timezone.now()
    participant.save()
    record_event(actor, "training.physical_attendance.recorded", participant, before=before, after={
        "attendance": participant.attendance,
        "recorded_by_id": actor.pk,
        "recorded_at": participant.attendance_recorded_at.isoformat(),
    })
    reconcile_assignment(participant.assignment_id, actor=actor, physical_activity=True)
    return participant


def _evaluation_snapshot(evaluation):
    return {
        "status": evaluation.status,
        "marks_obtained": str(evaluation.marks_obtained) if evaluation.marks_obtained is not None else None,
        "evaluated_at": evaluation.evaluated_at.isoformat(),
        "evaluator_id": evaluation.evaluator_id,
        "checklist_passed": evaluation.checklist_passed,
    }


@transaction.atomic
def save_practical_evaluation(actor, participant_id, *, marks_obtained=None, remarks="", finalize=False, checklist_answers=None):
    from .completion import reconcile_assignment

    participant = _lock_participant(participant_id)
    actor = _authorize_evidence(actor, participant, RECORD_PRACTICAL_EVALUATION)
    evaluation = PracticalEvaluation.objects.select_for_update().filter(participant=participant).first()
    before = _evaluation_snapshot(evaluation) if evaluation else None
    status = PracticalEvaluation.Status.FINALIZED if finalize else PracticalEvaluation.Status.PENDING
    if evaluation is None:
        evaluation = PracticalEvaluation(participant=participant)
    elif (evaluation.status, evaluation.marks_obtained, evaluation.remarks) == (status, marks_obtained, remarks) and (
        checklist_answers is None or evaluation.checklist_answers == checklist_answers
    ):
        return evaluation
    remarks_changed = evaluation.remarks != remarks
    checklist_changed = checklist_answers is not None and evaluation.checklist_answers != checklist_answers
    if checklist_answers is not None:
        evaluation.checklist_answers = checklist_answers
    evaluation.status = status
    evaluation.marks_obtained = marks_obtained
    evaluation.remarks = remarks
    evaluation.evaluator = actor
    evaluation.evaluated_at = timezone.now()
    evaluation.save()
    record_event(
        actor, "training.practical_evaluation.recorded", evaluation,
        before=before, after={**_evaluation_snapshot(evaluation), "remarks_changed": remarks_changed,
                              "checklist_changed": checklist_changed},
    )
    reconcile_assignment(participant.assignment_id, actor=actor, physical_activity=True)
    return evaluation
