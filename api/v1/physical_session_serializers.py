"""Native physical session contract under /api/v1/management/physical-sessions/.

GET /?period=scheduled|history uses standard pagination. Scheduled includes
sessions still open for attendance, even after their start. POST / schedules
an exact version with request_id, training_version_id, trainer_id, scheduled_at,
ends_at (nullable), location, instructions and remarks. Repeating the same
request ID and fields returns the current session; changing its payload is 409.
GET /versions/ and /trainers/?training_version_id=N are paged selectors.
GET /<pk>/ reads the session and actions. PUT /<pk>/ replaces editable fields
without version or request ID. POST /<pk>/status/ takes status COMPLETED or
CANCELLED. GET /<pk>/participants/ reads the paged roster; POST adds assignment_id.
GET /<pk>/eligible-assignments/?search=... selects eligible pinned assignments.
POST /<pk>/participants/<participant_pk>/attendance/ takes attendance PRESENT
or ABSENT. Reads make no state changes. ISO-8601 times include UTC offsets.
"""
from collections.abc import Mapping
from datetime import timezone

from django.utils.translation import gettext_lazy as _
from rest_framework import serializers
from rest_framework.settings import api_settings

from training.models import PhysicalTrainingParticipant, PhysicalTrainingSession
from .development_serializers import identifier


class PhysicalSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, Mapping) and set(data) - self.fields.keys():
            raise serializers.ValidationError({
                api_settings.NON_FIELD_ERRORS_KEY: [_('The request contains unsupported fields.')],
            })
        return super().to_internal_value(data)


def validate_session_date(value):
    # MySQL stores Django's aware datetimes in UTC and rejects years below 1000.
    try:
        supported = value.astimezone(timezone.utc).year >= 1000
    except (OverflowError, ValueError):
        supported = False
    if not supported:
        raise serializers.ValidationError(_("Enter a supported session date."))


class SessionFields(PhysicalSerializer):
    trainer_id = identifier()
    scheduled_at = serializers.DateTimeField(validators=[validate_session_date])
    ends_at = serializers.DateTimeField(required=False, allow_null=True, default=None, validators=[validate_session_date])
    location = serializers.CharField(max_length=200, trim_whitespace=False)
    instructions = serializers.CharField(required=False, allow_blank=True, default="", trim_whitespace=False)
    remarks = serializers.CharField(required=False, allow_blank=True, default="", trim_whitespace=False)


class ScheduleSession(SessionFields):
    request_id = serializers.UUIDField()
    training_version_id = identifier()


class SessionTransition(PhysicalSerializer):
    status = serializers.ChoiceField(choices=(PhysicalTrainingSession.Status.COMPLETED,
                                               PhysicalTrainingSession.Status.CANCELLED))


class TrainerVersionQuery(PhysicalSerializer):
    training_version_id = identifier()


class SessionPeriodQuery(PhysicalSerializer):
    period = serializers.ChoiceField(choices=("scheduled", "history"))


class ParticipantSelection(PhysicalSerializer):
    assignment_id = identifier()


class ParticipantSearch(PhysicalSerializer):
    search = serializers.CharField(max_length=100, allow_blank=True)


class AttendanceInput(PhysicalSerializer):
    attendance = serializers.ChoiceField(choices=(PhysicalTrainingParticipant.Attendance.PRESENT,
                                                   PhysicalTrainingParticipant.Attendance.ABSENT))


def version_payload(version):
    return {"id": version.pk, "title": version.title, "training_title": version.training.catalog_title,
            "number": version.version_number, "status": version.status, "delivery_type": version.delivery_type}


def trainer_payload(trainer):
    return {"id": trainer.pk, "name": trainer.get_full_name() or trainer.get_username()}


def assignment_payload(assignment):
    return {"id": assignment.pk, "employee_id": assignment.employee_id,
            "employee_name": assignment.employee.display_name, "employee_code": assignment.employee.employee_code,
            "assignment_status": assignment.status}
