"""Read-only review of the website's identified, scoped training feedback."""

from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils.translation import override
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from accounts.website_access import website_account_is_eligible
from organization.models import Employee
from training import delivery_services as delivery
from training.models import TrainingAssignment, TrainingVersion
from training.physical_models import PhysicalTrainingSession

from .assignment_monitoring_views import can_monitor_employee
from .development_serializers import identifier
from .development_views import DevelopmentAPIView, _validated


class FeedbackReviewQuery(serializers.Serializer):
    search = serializers.CharField(max_length=150, allow_blank=True, required=False)
    employee_id = identifier(required=False)
    training_version_id = identifier(required=False)
    assignment_id = identifier(required=False)
    session_id = identifier(required=False)


class FeedbackOptionsQuery(serializers.Serializer):
    kind = serializers.ChoiceField(choices=("versions", "employees", "assignments", "sessions"))
    search = serializers.CharField(max_length=150, allow_blank=True, required=False)


def feedback_summary(item):
    assignment = item.assignment
    version = assignment.training_version
    return {
        "id": item.pk, "employee": assignment.employee.display_name, "employee_code": assignment.employee.employee_code,
        "training": version.training.catalog_title, "version_title": version.title, "version_number": version.version_number,
        "submitted_at": item.created_at,
    }


class FeedbackReviewAPI(DevelopmentAPIView):
    http_method_names = ["get", "head", "options"]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not website_account_is_eligible(request.user) or not request.user.has_perm(delivery.FEEDBACK_REVIEW):
            raise PermissionDenied

    def submissions(self):
        return delivery.visible_feedback(self.request.user).select_related(
            "assignment__employee", "assignment__training_version__training",
        )


class FeedbackReviewListView(FeedbackReviewAPI):
    def get(self, request):
        fields = _validated(FeedbackReviewQuery, request.query_params)
        rows = self.submissions()
        for field, lookup in (
            ("employee_id", "assignment__employee_id"), ("training_version_id", "assignment__training_version_id"),
            ("assignment_id", "assignment_id"), ("session_id", "assignment__physical_participations__session_id"),
        ):
            if field in fields:
                rows = rows.filter(**{lookup: fields[field]})
        if search := fields.get("search"):
            rows = rows.filter(
                Q(assignment__employee__display_name__icontains=search)
                | Q(assignment__employee__employee_code__icontains=search)
                | Q(assignment__training_version__training__catalog_title__icontains=search)
                | Q(assignment__training_version__title__icontains=search)
            )
        response = self.page(rows, feedback_summary)
        if version_id := fields.get("training_version_id"):
            if rows.exists():
                aggregate = delivery.summarize_feedback(rows)
                version = TrainingVersion.objects.get(pk=version_id)
                with override(self.language):
                    response.data["summary"] = {
                        "submission_count": aggregate["submission_count"],
                        "questions": [{
                            **delivery.question_payload(question),
                            "counts": aggregate["responses"].get(str(question.pk), {}),
                        } for question in version.feedback_questions.all()],
                    }
        return response


class FeedbackReviewDetailView(FeedbackReviewAPI):
    def get(self, request, pk):
        item = get_object_or_404(self.submissions(), pk=pk)
        assignment = item.assignment
        with override(self.language):
            responses = [{
                **delivery.question_payload(question), "answer": item.answers.get(str(question.pk)),
            } for question in assignment.training_version.feedback_questions.all()]
        return Response({
            **feedback_summary(item),
            "management_assignment_id": (
                assignment.pk if can_monitor_employee(request.user, assignment.employee_id) else None
            ),
            "responses": responses,
        })


class FeedbackReviewOptionsView(FeedbackReviewAPI):
    def get(self, request):
        fields = _validated(FeedbackOptionsQuery, request.query_params)
        submissions = self.submissions().order_by()
        kind = fields["kind"]
        search = fields.get("search", "")
        if kind == "employees":
            rows = Employee.objects.filter(pk__in=submissions.values("assignment__employee_id"))
            if search:
                rows = rows.filter(Q(display_name__icontains=search) | Q(employee_code__icontains=search))
            return self.page(rows.order_by("display_name", "pk"), lambda row: {
                "id": row.pk, "title": row.display_name, "subtitle": row.employee_code,
            })
        if kind == "sessions":
            # Feedback is about the assignment. This filter identifies associated sessions, not a session rating.
            rows = PhysicalTrainingSession.objects.filter(
                participants__assignment_id__in=submissions.values("assignment_id"),
            ).select_related("training_version").distinct()
            if search:
                rows = rows.filter(Q(location__icontains=search) | Q(training_version__title__icontains=search))
            return self.page(rows.order_by("-scheduled_at", "-pk"), lambda row: {
                "id": row.pk, "title": row.training_version.title, "subtitle": row.location,
                "scheduled_at": row.scheduled_at,
            })
        if kind == "assignments":
            rows = TrainingAssignment.objects.filter(pk__in=submissions.values("assignment_id")).select_related(
                "employee", "training_version__training",
            )
            if search:
                rows = rows.filter(
                    Q(employee__display_name__icontains=search) | Q(employee__employee_code__icontains=search)
                    | Q(training_version__training__catalog_title__icontains=search) | Q(training_version__title__icontains=search)
                )
            return self.page(rows.order_by("-assigned_at", "-pk"), lambda row: {
                "id": row.pk, "title": row.training_version.title,
                "subtitle": f"{row.employee.display_name} · {row.employee.employee_code}",
            })
        rows = TrainingVersion.objects.filter(pk__in=submissions.values("assignment__training_version_id")).select_related("training")
        if search:
            rows = rows.filter(Q(title__icontains=search) | Q(training__catalog_title__icontains=search) | Q(training__code__icontains=search))
        return self.page(rows.order_by("training__catalog_title", "-version_number", "pk"), lambda row: {
            "id": row.pk, "title": row.training.catalog_title, "subtitle": f"{row.title} · v{row.version_number}",
        })
