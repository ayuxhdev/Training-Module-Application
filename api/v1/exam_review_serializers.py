"""Evaluator-only contracts. No learner serializer or endpoint imports this module.

API v1 contract:
GET management/exam-reviews/?status=pending|recorded&page=N&page_size=N
  Standard count/next/previous/results pagination; results use ReviewSummarySerializer.
GET management/exam-reviews/<pk>/ -> ReviewDetailSerializer (summary + answers).
POST management/exam-reviews/<pk>/finalize/
  {"grades": [{"answer_id": 123, "marks": "1.00", "remarks": "Optional"}, ...]}
  Exactly one entry per descriptive answer; no objective/behavioral grades.
  Marks may be zero through maximum_points, with at most two decimal places.
  minimum_passing_points is a pass threshold, not an input lower bound.
  Remarks default to an empty string and are limited to 4000 characters.
  200 returns the full updated detail. 400 invalid input, 401 unauthenticated,
  403 missing evaluator permission/ineligible account, 404 out of scope/self,
  409 closed or unavailable examination. Existing API error envelopes apply.
Summary fields are id, assignment_id, assignment_status, employee
{id,employee_code,display_name}, training {id,catalog_title}, training_version
{id,title,version_number,status}, assessment {id,title}, attempt_number,
content_language, status, started_at, deadline_at, submitted_at,
finalization_reason, maximum_points, score_points, passed, can_finalize.
Detail adds answers: id (answer_id for POST), assessment_question_id, position,
type, prompt, response_text, selected_options [{id,text}], evaluation_criteria,
maximum_points, minimum_passing_points, is_scoring, points_awarded, is_correct,
review_remarks, reviewed_at, reviewed_by_id. Criteria/minimum/remarks apply only
to descriptive responses; behavioral maximum/awarded points are null and
is_scoring is false. No answer keys are returned. GET never settles attempts.
Only permission-scoped submitted/expired/pending revised finals are visible.
All timestamps are ISO-8601; decimals are strings; pending scores/passed are null.
content_language is the attempt's frozen language, not the device language.
"""
from collections.abc import Mapping

from django.utils.translation import gettext as _
from rest_framework import serializers

from assessments.models import AssessmentAttempt, MAX_RESPONSE_LENGTH
from training.localization import approved_hindi_content
from assessments.exam_services import OPEN_ASSIGNMENTS, PUBLISHED_VERSIONS


class StrictInputSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, Mapping) and set(data) - set(self.fields):
            raise serializers.ValidationError({"non_field_errors": [_("Unexpected input fields.")]})
        return super().to_internal_value(data)


class ReviewGradeSerializer(StrictInputSerializer):
    answer_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    marks = serializers.DecimalField(max_digits=8, decimal_places=2, min_value=0)
    remarks = serializers.CharField(required=False, default="", allow_blank=True,
                                   max_length=MAX_RESPONSE_LENGTH, trim_whitespace=False)


    def to_internal_value(self, data):
        if isinstance(data, Mapping) and "remarks" in data and not isinstance(data["remarks"], str):
            raise serializers.ValidationError({"remarks": [_("Enter remarks as text.")]})
        return super().to_internal_value(data)


class ReviewFinalizeSerializer(StrictInputSerializer):
    grades = ReviewGradeSerializer(many=True, allow_empty=True)

    def validate_grades(self, rows):
        ids = [row["answer_id"] for row in rows]
        if len(ids) != len(set(ids)):
            raise serializers.ValidationError(_("Supply each descriptive answer only once."))
        return rows


class ReviewFilterSerializer(StrictInputSerializer):
    status = serializers.ChoiceField(choices=("pending", "recorded"), default="pending")


class ReviewSummarySerializer(serializers.ModelSerializer):
    employee = serializers.SerializerMethodField()
    training = serializers.SerializerMethodField()
    training_version = serializers.SerializerMethodField()
    assessment = serializers.SerializerMethodField()
    assignment_id = serializers.IntegerField(read_only=True)
    assignment_status = serializers.CharField(source="assignment.status", read_only=True)
    can_finalize = serializers.SerializerMethodField()

    class Meta:
        model = AssessmentAttempt
        fields = ("id", "assignment_id", "assignment_status", "employee", "training",
                  "training_version", "assessment", "attempt_number", "content_language",
                  "status", "started_at", "deadline_at", "submitted_at", "finalization_reason",
                  "maximum_points", "score_points", "passed", "can_finalize")
        read_only_fields = fields

    def get_employee(self, attempt):
        employee = attempt.assignment.employee
        return {"id": employee.pk, "employee_code": employee.employee_code,
                "display_name": employee.display_name}

    def get_training(self, attempt):
        training = attempt.assignment.training_version.training
        return {"id": training.pk, "catalog_title": training.catalog_title}

    def get_training_version(self, attempt):
        version = attempt.assignment.training_version
        return {"id": version.pk, "title": version.title,
                "version_number": version.version_number, "status": version.status}

    def get_assessment(self, attempt):
        return {"id": attempt.assessment_id, "title": attempt.assessment.title}

    def get_can_finalize(self, attempt):
        # Advisory website-equivalent hint. The service rechecks under locks.
        return (attempt.status == attempt.Status.PENDING_REVIEW
                and attempt.assignment.employee.is_active
                and attempt.assignment.status in OPEN_ASSIGNMENTS
                and attempt.assignment.training_version.status in PUBLISHED_VERSIONS)


class ReviewDetailSerializer(ReviewSummarySerializer):
    answers = serializers.SerializerMethodField()

    class Meta(ReviewSummarySerializer.Meta):
        fields = ReviewSummarySerializer.Meta.fields + ("answers",)
        read_only_fields = fields

    def get_answers(self, attempt):
        translation = (approved_hindi_content(attempt.assignment.training_version) or {}
                       if attempt.content_language == "hi" else {})
        result = []
        for answer in attempt.answers.all():
            item = answer.assessment_question
            revision = item.question_revision
            descriptive = revision.question_type == "DESCRIPTIVE"
            behavioral = revision.question_type == "BEHAVIORAL"
            result.append({
                "id": answer.pk, "assessment_question_id": item.pk,
                "position": answer.presented_position, "type": revision.question_type,
                "prompt": translation.get(f"question.{item.pk}.prompt", revision.prompt),
                "response_text": answer.response_text,
                "selected_options": [{"id": option.pk, "text": translation.get(
                    f"option.{option.pk}.text", option.text)} for option in revision.options.all()
                    if option.pk in answer.selected_option_ids],
                "evaluation_criteria": translation.get(f"question.{item.pk}.evaluation_criteria",
                                                       item.evaluation_criteria) if descriptive else None,
                "maximum_points": str(answer.points_possible) if not behavioral else None,
                "minimum_passing_points": str(item.minimum_passing_points) if descriptive else None,
                "is_scoring": not behavioral,
                "points_awarded": str(answer.points_awarded) if answer.points_awarded is not None else None,
                "is_correct": answer.is_correct,
                "review_remarks": answer.review_remarks if descriptive else None,
                "reviewed_at": answer.reviewed_at.isoformat() if answer.reviewed_at else None,
                "reviewed_by_id": answer.reviewed_by_id,
            })
        return result
