"""Management endpoints sharing the website's physical session authorization and services."""
import hashlib
import json

from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext as _
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from accounts.website_access import website_account_is_eligible
from training.delivery_services import session_conflicts
from training.models import PhysicalTrainingParticipant, PhysicalTrainingSession, TrainingAssignment
from training.physical_forms import PhysicalParticipantForm, physical_session_version_queryset
from training.physical_models import PhysicalSessionCreationReceipt
from training.physical_services import (
    MANAGE_PHYSICAL_SESSIONS, RECORD_PHYSICAL_ATTENDANCE, RECORD_PRACTICAL_EVALUATION,
    add_physical_participant, create_physical_session, eligible_physical_trainers,
    manageable_physical_sessions, record_physical_attendance, set_physical_session_status,
    update_physical_session,
)
from .development_views import DevelopmentAPIView, DevelopmentConflict
from .physical_session_serializers import (
    AttendanceInput, ParticipantSearch, ParticipantSelection, ScheduleSession, SessionFields,
    SessionPeriodQuery, SessionTransition, TrainerVersionQuery, assignment_payload,
    trainer_payload, version_payload,
)

READ_PERMISSIONS = (MANAGE_PHYSICAL_SESSIONS, RECORD_PHYSICAL_ATTENDANCE, RECORD_PRACTICAL_EVALUATION)
OPEN_ASSIGNMENTS = (TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS)


def validated(serializer, data):
    form = serializer(data=data)
    form.is_valid(raise_exception=True)
    return form.validated_data


def positive_id(value):
    if type(value) is not int or not 1 <= value <= 2**63 - 1:
        raise Http404
    return value


def iso(value):
    return value.isoformat() if value else None


class PhysicalSessionAPI(DevelopmentAPIView):
    def require(self, *permissions):
        if not website_account_is_eligible(self.request.user) or not any(
            self.request.user.has_perm(permission) for permission in permissions
        ):
            raise PermissionDenied

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        self.require(*READ_PERMISSIONS)

    def sessions(self):
        return manageable_physical_sessions(self.request.user).select_related("training_version__training", "trainer")

    def session(self, pk):
        return get_object_or_404(self.sessions(), pk=positive_id(pk))

    def summary(self, session):
        return {"id": session.pk, "version": version_payload(session.training_version),
                "trainer": trainer_payload(session.trainer), "status": session.status,
                "scheduled_at": iso(session.scheduled_at), "ends_at": iso(session.ends_at),
                "location": session.location}

    def detail(self, session):
        version = session.training_version
        managing = self.request.user.has_perm(MANAGE_PHYSICAL_SESSIONS)
        scheduled = session.status == PhysicalTrainingSession.Status.SCHEDULED
        started = session.scheduled_at <= timezone.now()
        participants = session.participants.all()
        evidence = participants.filter(~Q(attendance=PhysicalTrainingParticipant.Attendance.NOT_RECORDED)
                                       | Q(practical_evaluation__isnull=False)).exists()
        return {**self.summary(session), "instructions": session.instructions, "remarks": session.remarks,
                "attendance_required": version.attendance_required,
                "practical_required": version.requires_practical_evaluation,
                "participant_count": participants.count(),
                "attendance_outstanding": participants.filter(attendance="NOT_RECORDED").count()
                if version.attendance_required else 0,
                "practical_outstanding": participants.exclude(practical_evaluation__status="FINALIZED").count()
                if version.requires_practical_evaluation else 0,
                "overlap_count": session_conflicts(session) if managing else 0,
                "can_edit": managing and scheduled,
                "can_reschedule": managing and scheduled and not evidence,
                "can_cancel": managing and scheduled and not evidence,
                "can_complete": managing and scheduled and started,
                "can_add_participant": managing and scheduled}

    def participants(self, session):
        return session.participants.select_related("assignment__employee", "practical_evaluation").order_by(
            "assignment__employee__display_name", "pk",
        )

    def participant_payload(self, participant, session):
        actor = self.request.user
        assignment = participant.assignment
        evidence_allowed = (
            session.status != PhysicalTrainingSession.Status.CANCELLED and session.scheduled_at <= timezone.now()
            and assignment.training_version_id == session.training_version_id
            and assignment.status in OPEN_ASSIGNMENTS and assignment.employee.is_active
            and assignment.employee.user_id != actor.pk
        )
        evaluation = getattr(participant, "practical_evaluation", None)
        return {**assignment_payload(assignment), "id": participant.pk, "assignment_id": assignment.pk,
                "attendance": participant.attendance, "attendance_recorded_at": iso(participant.attendance_recorded_at),
                "practical_status": evaluation.status if evaluation else None,
                "can_record_attendance": evidence_allowed and actor.has_perm(RECORD_PHYSICAL_ATTENDANCE),
                "can_evaluate_practical": evidence_allowed and actor.has_perm(RECORD_PRACTICAL_EVALUATION)
                and session.training_version.requires_practical_evaluation}

    def save_session(self, data, *, pk=None):
        self.require(MANAGE_PHYSICAL_SESSIONS)
        if pk is not None:
            session = self.session(pk)
            version_id = session.training_version_id
            fields = validated(SessionFields, data)
        else:
            fields = validated(ScheduleSession, data)
            version_id = fields.pop("training_version_id")
        return self.operation(lambda: self.persist_session(version_id, fields, pk=pk))

    @transaction.atomic
    def persist_session(self, version_id, fields, *, pk):
        if pk is None:
            # The same version lock used by the website service serializes retries.
            version = get_object_or_404(
                physical_session_version_queryset().select_related(None).order_by().select_for_update(), pk=version_id,
            )
            request_id = fields.pop("request_id")
            fingerprint = hashlib.sha256(json.dumps([version_id, fields], sort_keys=True, default=str).encode()).hexdigest()
            receipts = PhysicalSessionCreationReceipt.objects.filter(actor=self.request.user, request_id=request_id)
            existing = receipts.first()
            if existing is not None:
                if existing.fingerprint != fingerprint:
                    raise DevelopmentConflict(_("This scheduling request was already used with different details."))
                return Response(self.detail(self.session(existing.session_id)))
        else:
            version = self.session(pk).training_version
        if not eligible_physical_trainers(version).filter(pk=fields["trainer_id"]).exists():
            raise serializers.ValidationError({"trainer_id": [_("Choose an active trainer authorized for this version.")]})
        if pk is not None:
            updated = update_physical_session(self.request.user, pk, **fields)
            return Response(self.detail(self.session(updated.pk)))
        created = create_physical_session(self.request.user, version_id, **fields)
        creation_receipt, inserted = PhysicalSessionCreationReceipt.objects.get_or_create(
            actor=self.request.user, request_id=request_id,
            defaults={"fingerprint": fingerprint, "session": created},
        )
        if not inserted:
            # A competing request used the same ID for a different version.
            # Raising rolls back the new session and its audit together.
            raise DevelopmentConflict(_("This scheduling request was already used. Reload the session list."))
        return Response(self.detail(self.session(created.pk)), status=status.HTTP_201_CREATED)


class PhysicalSessionListView(PhysicalSessionAPI):
    def get(self, request):
        period = validated(SessionPeriodQuery, {"period": request.query_params.get("period", "scheduled")})["period"]
        rows = self.sessions()
        scheduled = PhysicalTrainingSession.Status.SCHEDULED
        rows = (rows.filter(status=scheduled).order_by("scheduled_at", "pk") if period == "scheduled"
                else rows.exclude(status=scheduled).order_by("-scheduled_at", "-pk"))
        return self.page(rows, self.summary)

    def post(self, request):
        return self.save_session(request.data)


class PhysicalSessionDetailView(PhysicalSessionAPI):
    def get(self, request, pk):
        return Response(self.detail(self.session(pk)))

    def put(self, request, pk):
        return self.save_session(request.data, pk=pk)


class PhysicalSessionVersionsView(PhysicalSessionAPI):
    def get(self, request):
        self.require(MANAGE_PHYSICAL_SESSIONS)
        return self.page(physical_session_version_queryset(), version_payload)


class PhysicalSessionTrainersView(PhysicalSessionAPI):
    def get(self, request):
        self.require(MANAGE_PHYSICAL_SESSIONS)
        fields = validated(TrainerVersionQuery, {"training_version_id": request.query_params.get("training_version_id")})
        version = get_object_or_404(physical_session_version_queryset(), pk=fields["training_version_id"])
        return self.page(eligible_physical_trainers(version), trainer_payload)


class PhysicalSessionStatusView(PhysicalSessionAPI):
    def post(self, request, pk):
        self.require(MANAGE_PHYSICAL_SESSIONS)
        session = self.session(pk)
        fields = validated(SessionTransition, request.data)
        self.operation(lambda: set_physical_session_status(request.user, session.pk, **fields))
        return Response(self.detail(self.session(pk)))


class PhysicalSessionParticipantsView(PhysicalSessionAPI):
    def get(self, request, pk):
        session = self.session(pk)
        return self.page(self.participants(session), lambda item: self.participant_payload(item, session))

    def post(self, request, pk):
        self.require(MANAGE_PHYSICAL_SESSIONS)
        session = self.session(pk)
        fields = validated(ParticipantSelection, request.data)
        get_object_or_404(TrainingAssignment.objects.filter(training_version_id=session.training_version_id),
                          pk=fields["assignment_id"])
        participant = self.operation(lambda: add_physical_participant(request.user, session.pk, **fields))
        return Response(self.participant_payload(participant, self.session(pk)))


class PhysicalSessionEligibleAssignmentsView(PhysicalSessionAPI):
    def get(self, request, pk):
        self.require(MANAGE_PHYSICAL_SESSIONS)
        session = self.session(pk)
        search = validated(ParticipantSearch, {"search": request.query_params.get("search", "")})["search"]
        rows = PhysicalParticipantForm(session=session, actor=request.user).fields["assignment"].queryset
        if session.status != PhysicalTrainingSession.Status.SCHEDULED:
            rows = rows.none()
        if search:
            rows = rows.filter(Q(employee__display_name__icontains=search) | Q(employee__employee_code__icontains=search))
        return self.page(rows, assignment_payload)


class PhysicalSessionAttendanceView(PhysicalSessionAPI):
    def post(self, request, pk, participant_pk):
        self.require(RECORD_PHYSICAL_ATTENDANCE)
        session = self.session(pk)
        participant = get_object_or_404(self.participants(session), pk=positive_id(participant_pk))
        fields = validated(AttendanceInput, request.data)
        updated = self.operation(lambda: record_physical_attendance(request.user, participant.pk, **fields))
        return Response(self.participant_payload(updated, self.session(pk)))
