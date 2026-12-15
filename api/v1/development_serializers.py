"""Transport validation for A9.2. Domain services own all business rules."""

from collections.abc import Mapping

from django.utils.translation import gettext_lazy as _
from rest_framework import serializers


class IdentifierField(serializers.IntegerField):
    def to_internal_value(self, data):
        if isinstance(data, bool):
            self.fail("invalid")
        return super().to_internal_value(data)


def strict_int(**kwargs):
    return IdentifierField(**kwargs)


def identifier(**kwargs):
    return IdentifierField(min_value=1, max_value=2**63 - 1, **kwargs)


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
    search = serializers.CharField(max_length=150, required=False, allow_blank=True)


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
        question_count = self.context.get("question_count")
        if question_count is not None and len(answers) > question_count:
            raise serializers.ValidationError(_("Send at most one response per feedback question."))
        if question_count is None and len(answers) > 40:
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


class OptionSearchSerializer(serializers.Serializer):
    kind = serializers.CharField(max_length=40, required=False, allow_blank=True)
    search = serializers.CharField(max_length=150, required=False, allow_blank=True)
    employee_id = identifier(required=False)
    milestone_id = identifier(required=False)


class ObservationCreateSerializer(StrictSerializer):
    assignment_id = identifier()
    competency_id = identifier()
    phase = serializers.ChoiceField(choices=("BASELINE", "POST"))
    rating = strict_int(min_value=0, max_value=32767)
    evaluated_on = serializers.DateField()
    observations = serializers.CharField(max_length=4000, required=False, allow_blank=True, default="")
    corrects_id = identifier(required=False, allow_null=True)


class FollowUpCreateSerializer(StrictSerializer):
    employee_id = identifier()
    title = serializers.CharField(max_length=160)
    objective = serializers.CharField(max_length=4000)
    reviewer_id = identifier()
    competency_id = identifier(required=False, allow_null=True)
    assignment_id = identifier(required=False, allow_null=True)
    scheduled_for = serializers.DateField(required=False, allow_null=True)
    interval_days = strict_int(min_value=1, max_value=3650, required=False, allow_null=True)


class ConfigSearchSerializer(serializers.Serializer):
    search = serializers.CharField(max_length=150, required=False, allow_blank=True)


def version_token(**kwargs):
    return serializers.RegexField(regex=r"\A[0-9a-f]{24}\Z", **kwargs)


class RatingScaleConfigSerializer(StrictSerializer):
    name = serializers.CharField(max_length=120)
    description = serializers.CharField(max_length=4000, required=False, allow_blank=True, default="")
    is_active = serializers.BooleanField(default=True)
    version_token = version_token(required=False)


class RatingLevelConfigSerializer(StrictSerializer):
    scale_id = identifier(required=False, allow_null=True)
    value = strict_int(min_value=0, max_value=32767, required=False, allow_null=True)
    label = serializers.CharField(max_length=120)
    version_token = version_token(required=False)


class CompetencyConfigSerializer(StrictSerializer):
    name = serializers.CharField(max_length=120)
    description = serializers.CharField(max_length=4000, required=False, allow_blank=True, default="")
    is_active = serializers.BooleanField(default=True)
    version_token = version_token(required=False)


class RoleTargetConfigSerializer(StrictSerializer):
    job_role_id = identifier(required=False, allow_null=True)
    competency_id = identifier(required=False, allow_null=True)
    expected_level_id = identifier()
    is_active = serializers.BooleanField(default=True)
    version_token = version_token(required=False)


class TrainingMappingConfigSerializer(StrictSerializer):
    training_id = identifier(required=False, allow_null=True)
    competency_id = identifier(required=False, allow_null=True)
    is_active = serializers.BooleanField(default=True)
    version_token = version_token(required=False)


class PlanCreateSerializer(StrictSerializer):
    employee_id = identifier()
    reviewer_id = identifier()
    title = serializers.CharField(max_length=160)
    objectives = serializers.CharField(max_length=4000)
    period_start = serializers.DateField()
    period_end = serializers.DateField()


class PlanDraftEditSerializer(StrictSerializer):
    title = serializers.CharField(max_length=160)
    objectives = serializers.CharField(max_length=4000)
    version_token = version_token()


class PlanTransitionSerializer(StrictSerializer):
    action = serializers.ChoiceField(choices=("submit", "return", "approve", "activate", "complete", "cancel"))
    notes = serializers.CharField(max_length=4000, required=False, allow_blank=True, default="")
    version_token = version_token()


class MilestoneWriteSerializer(StrictSerializer):
    milestone_id = identifier(required=False, allow_null=True)
    title = serializers.CharField(max_length=160)
    activity = serializers.CharField(max_length=4000)
    target_date = serializers.DateField()
    competency_id = identifier(required=False, allow_null=True)
    training_id = identifier(required=False, allow_null=True)
    training_need_id = identifier(required=False, allow_null=True)
    version_token = version_token()


class MilestoneRemoveSerializer(StrictSerializer):
    version_token = version_token()


class MilestoneProgressSerializer(StrictSerializer):
    status = serializers.ChoiceField(choices=("PLANNED", "IN_PROGRESS", "COMPLETED"))
    notes = serializers.CharField(max_length=4000, required=False, allow_blank=True, default="")
    assignment_id = identifier(required=False, allow_null=True)
    version_token = version_token()


class PathCatalogFilterSerializer(serializers.Serializer):
    search = serializers.CharField(max_length=150, required=False, allow_blank=True)
    status = serializers.ChoiceField(choices=("DRAFT", "PUBLISHED", "RETIRED"), required=False)


class PathDraftSerializer(StrictSerializer):
    title = serializers.CharField(max_length=160)
    description = serializers.CharField(max_length=4000, required=False, allow_blank=True, default="")
    title_hi = serializers.CharField(max_length=160, required=False, allow_blank=True, default="")
    description_hi = serializers.CharField(max_length=4000, required=False, allow_blank=True, default="")
    eligible_role_id = identifier(required=False, allow_null=True)
    previous_revision_id = identifier(required=False, allow_null=True)
    version_token = version_token(required=False)


class PathDraftEditSerializer(PathDraftSerializer):
    version_token = version_token()


class PathStepWriteSerializer(StrictSerializer):
    step_id = identifier(required=False, allow_null=True)
    training_version_id = identifier()
    position = strict_int(min_value=1, max_value=2147483647)
    is_required = serializers.BooleanField(default=True)
    version_token = version_token()


class PathStepRemoveSerializer(StrictSerializer):
    version_token = version_token()


class PathTransitionSerializer(StrictSerializer):
    action = serializers.ChoiceField(choices=("publish", "retire"))
    version_token = version_token()


class PathEnrollSerializer(StrictSerializer):
    employee_id = identifier()


class PrerequisiteCreateSerializer(StrictSerializer):
    training_id = identifier()
    required_training_id = identifier()
