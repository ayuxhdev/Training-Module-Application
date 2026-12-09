"""Transport validation for A9.2. Domain services own all business rules."""

from collections.abc import Mapping

from django.utils.translation import gettext_lazy as _
from rest_framework import serializers


def identifier(**kwargs):
    return serializers.IntegerField(min_value=1, max_value=2**63 - 1, **kwargs)


class StrictSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, Mapping) and set(data) - self.fields.keys():
            raise serializers.ValidationError(_("The request contains unsupported fields."))
        return super().to_internal_value(data)


class EmployeeFilterSerializer(serializers.Serializer):
    employee_id = identifier(required=False)


class CompetencyFilterSerializer(EmployeeFilterSerializer):
    department_id = identifier(required=False)
    job_role_id = identifier(required=False)
    competency_id = identifier(required=False)
    gap_status = serializers.ChoiceField(
        choices=("GAP", "MET", "NO_TARGET", "NO_EVIDENCE", "INCOMPARABLE"), required=False,
    )


class CalendarFilterSerializer(EmployeeFilterSerializer):
    start = serializers.DateField()
    end = serializers.DateField()
    department_id = identifier(required=False)
    trainer_id = identifier(required=False)
    training_id = identifier(required=False)
    status = serializers.ChoiceField(choices=(
        "SCHEDULED", "ASSIGNED", "IN_PROGRESS", "PENDING", "COMPLETED", "CANCELLED",
    ), required=False)


class DevelopmentSearchSerializer(serializers.Serializer):
    search = serializers.CharField(max_length=100, required=False, allow_blank=True)


class TrainingRequestSerializer(StrictSerializer):
    employee_id = identifier()
    training_id = identifier(required=False, allow_null=True)
    requested_title = serializers.CharField(max_length=160, required=False, allow_blank=True)
    justification = serializers.CharField(max_length=4000)
    competency_id = identifier(required=False, allow_null=True)
    milestone_id = identifier(required=False, allow_null=True)


class TrainingRequestReviewSerializer(StrictSerializer):
    approve = serializers.BooleanField()
    reason = serializers.CharField(max_length=4000)
    training_id = identifier(required=False, allow_null=True)
    due_date = serializers.DateField(required=False, allow_null=True)


class FollowupOutcomeSerializer(StrictSerializer):
    action = serializers.ChoiceField(choices=("complete", "cancel"))
    observations = serializers.CharField(max_length=4000)
    recommendation = serializers.CharField(max_length=4000, required=False, allow_blank=True)


class FeedbackSerializer(StrictSerializer):
    answers = serializers.DictField(allow_empty=True)

    def validate_answers(self, answers):
        if len(answers) > 40:
            raise serializers.ValidationError(_("Send at most 40 responses."))
        return answers


class PracticalEvaluationSerializer(StrictSerializer):
    marks_obtained = serializers.DecimalField(max_digits=7, decimal_places=2, required=False, allow_null=True)
    remarks = serializers.CharField(max_length=4000, required=False, allow_blank=True)
    finalize = serializers.BooleanField(default=False)
    checklist_answers = serializers.DictField(allow_empty=True)

    def validate_checklist_answers(self, answers):
        if len(answers) > 40:
            raise serializers.ValidationError(_("Send at most 40 responses."))
        return answers
