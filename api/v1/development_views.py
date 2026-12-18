"""Private REST adapters over the scoped development and delivery services."""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import OperationalError
from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404
from django.utils.cache import add_never_cache_headers, patch_vary_headers
from django.utils.translation import gettext_lazy as _, override
from rest_framework import generics, serializers
from rest_framework.exceptions import APIException, ErrorDetail, NotFound, PermissionDenied
from rest_framework.parsers import JSONParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.authentication import JWTAuthentication

from accounts.language_preferences import language_for_api
from accounts.website_access import website_account_is_eligible
from api.pagination import StandardResultsSetPagination
from api.permissions import IsMobileAccount
from organization import competency_services as competency
from organization import development_services as development
from organization import performance_services as performance
from organization.competency_models import TrainingCompetencyObservation
from organization.development_access import scoped_employees
from organization.development_models import TrainingRequest
from training import delivery_services as delivery
from training.localization import approved_hindi_content
from training.models import PhysicalTrainingParticipant, Training, TrainingAssignment, TrainingVersion
from training.physical_services import (
    RECORD_PRACTICAL_EVALUATION, manageable_physical_sessions, save_practical_evaluation,
)

from .development_serializers import (
    CalendarFilterSerializer, CompetencyFilterSerializer, DevelopmentSearchSerializer, EmployeeFilterSerializer,
    FeedbackSerializer, FollowUpCreateSerializer, FollowupOutcomeSerializer, ObservationCreateSerializer,
    PlanCreateSerializer, PlanDraftEditSerializer, PracticalEvaluationSerializer, TrainingRequestReviewSerializer,
    TrainingRequestSerializer,
)


class DevelopmentConflict(APIException):
    status_code = 409
    default_code = "conflict"
    default_detail = _("The record changed during this operation. Refresh and try again.")


def _validated(serializer_class, data):
    serializer = serializer_class(data=data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def _may_review(actor, item):
    return (
        item.status in (TrainingRequest.Status.PENDING, TrainingRequest.Status.WAITING)
        and item.requested_by_id != actor.pk
        and item.employee.user_id != actor.pk
        and actor.has_perm(development.REVIEW_REQUEST)
        and scoped_employees(actor, development.COMPANY, own=False).filter(pk=item.employee_id).exists()
    )


def _request_payload(actor, item):
    return {**development.request_payload(item), "may_review": _may_review(actor, item)}


def _feedback_assignments(actor):
    return TrainingAssignment.objects.filter(
        employee__user_id=actor.pk, employee__is_active=True, status=TrainingAssignment.Status.COMPLETED,
        training_version__feedback_questions__isnull=False,
    ).select_related("training_version__hindi_translation").distinct().order_by("-completed_at", "-pk")


def _practical_participants(actor):
    if not actor.has_perm(RECORD_PRACTICAL_EVALUATION):
        return PhysicalTrainingParticipant.objects.none()
    return PhysicalTrainingParticipant.objects.filter(
        session__in=manageable_physical_sessions(actor),
        session__training_version__practical_maximum_marks__isnull=False,
        assignment__employee__is_active=True,
        assignment__status__in=(TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS),
    ).exclude(session__status="CANCELLED").exclude(assignment__employee__user_id=actor.pk).select_related(
        "session__training_version__hindi_translation", "assignment__employee",
    ).order_by("-session__scheduled_at", "-pk")


def _title(version, language):
    hindi = approved_hindi_content(version) if language == "hi" else None
    return hindi["version.title"] if hindi else version.title


def _employee_selection(request):
    return _validated(EmployeeFilterSerializer, request.query_params).get("employee_id")


def _filter_employee(queryset, employee_id, field="employee_id"):
    return queryset.filter(**{field: employee_id}) if employee_id is not None else queryset


class DevelopmentPagination(StandardResultsSetPagination):
    def paginate_queryset(self, queryset, request, view=None):
        try:
            return super().paginate_queryset(queryset, request, view=view)
        except NotFound as exc:
            detail = exc.detail if isinstance(exc.detail, ErrorDetail) else _("Invalid page.")
            raise NotFound(detail=ErrorDetail(str(detail), code="invalid_page")) from exc


class DevelopmentAPIView(generics.GenericAPIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsMobileAccount]
    parser_classes = [JSONParser]
    pagination_class = DevelopmentPagination

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        self.language = language_for_api(request)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        add_never_cache_headers(response)
        patch_vary_headers(response, ("Accept-Language",))
        if hasattr(self, "language"):
            response.headers["Content-Language"] = self.language
        return response

    def page(self, queryset, project):
        page = self.paginate_queryset(queryset)
        return self.get_paginated_response([project(item) for item in page])

    def operation(self, callback):
        with override(self.language):
            try:
                return callback()
            except (
                performance.DraftConflictError,
                development.StaleDevelopmentError,
                competency.ObservationConflictError,
            ) as exc:
                raise DevelopmentConflict(" ".join(exc.messages)) from exc
            except DjangoValidationError as exc:
                errors = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
                raise serializers.ValidationError(errors) from exc
            except OperationalError as exc:
                if exc.args and exc.args[0] in (1205, 1213, 3572):
                    raise DevelopmentConflict() from exc
                raise


class DevelopmentCapabilitiesView(DevelopmentAPIView):
    def get(self, request):
        actor = request.user
        eligible = website_account_is_eligible(actor)
        return Response({
            "may_request": development.request_subjects(actor).exists(),
            "may_review_requests": actor.has_perm(development.REVIEW_REQUEST),
            "may_evaluate_practical": actor.has_perm(RECORD_PRACTICAL_EVALUATION),
            "may_submit_feedback": _feedback_assignments(actor).exists(),
            "may_configure_performance": eligible and actor.has_perm(performance.CONFIGURE),
            "may_record_observations": competency.evaluable_assignments(actor).exists(),
            "may_manage_plans": (
                eligible and actor.has_perm(development.MANAGE) and development.plan_subjects(actor).exists()
            ),
            "may_review_plans": eligible and actor.has_perm(development.REVIEW_PLAN),
            "may_configure_paths": eligible and actor.has_perm(development.CONFIGURE),
            "may_enroll_paths": (
                eligible and actor.has_perm(development.ENROLL) and development.enrollment_subjects(actor).exists()
            ),
            "may_schedule_followups": competency.followup_subjects(actor).exists(),
            "may_configure_prerequisites": eligible and actor.has_perm(development.CONFIGURE),
        })


class CompetencyMatrixView(DevelopmentAPIView):
    def get(self, request):
        values = _validated(CompetencyFilterSerializer, request.query_params)
        search = (values.pop("search", "") or "").strip()
        employee_filters = {
            key: value for key, value in values.items() if key != "gap_status" and key != "competency_id"
        }
        employees = competency.matrix_employees(request.user, **employee_filters)
        if search:
            employees = employees.filter(Q(display_name__icontains=search) | Q(employee_code__icontains=search))
        ids = self.paginate_queryset(employees.values_list("pk", flat=True))
        return self.get_paginated_response(competency.competency_matrix(request.user, employee_ids=ids, **values))


class TrainingObservationListView(DevelopmentAPIView):
    def get(self, request):
        rows = competency.visible_training_observations(request.user).select_related(
            "assignment__employee", "assignment__training_version", "evaluator",
        ).annotate(
            has_correction=Exists(
                TrainingCompetencyObservation.objects.filter(corrects_id=OuterRef("pk"))
            ),
        ).order_by("-evaluated_on", "-pk")
        rows = _filter_employee(rows, _employee_selection(request), "assignment__employee_id")
        from .development_management_views import observation_detail_payload

        return self.page(rows, lambda item: observation_detail_payload(request.user, item))

    def post(self, request):
        if not website_account_is_eligible(request.user) or not request.user.has_perms((
            performance.EVALUATE, performance.VIEW_EVALUATIONS, competency.VIEW,
        )):
            raise PermissionDenied
        with override(self.language):
            values = _validated(ObservationCreateSerializer, request.data)
        item = self.operation(lambda: competency.record_training_observation(request.user, **values))
        from .development_management_views import observation_detail_payload

        return Response(observation_detail_payload(request.user, item))


class TrainingObservationDetailView(DevelopmentAPIView):
    def get(self, request, pk):
        rows = competency.visible_training_observations(request.user).select_related(
            "assignment__employee", "assignment__training_version", "evaluator",
        ).annotate(
            has_correction=Exists(
                TrainingCompetencyObservation.objects.filter(corrects_id=OuterRef("pk"))
            ),
        )
        item = get_object_or_404(rows, pk=pk)
        from .assignment_monitoring_views import can_monitor_employee
        from .development_management_views import observation_detail_payload

        return Response({
            "observation": observation_detail_payload(request.user, item),
            "management_assignment_id": (
                item.assignment_id if can_monitor_employee(request.user, item.assignment.employee_id) else None
            ),
            "comparison": competency.training_comparison(request.user, item),
        })


class FollowupListView(DevelopmentAPIView):
    def get(self, request):
        rows = competency.visible_followups(request.user).select_related("employee", "competency", "reviewer")
        rows = _filter_employee(rows, _employee_selection(request)).order_by("scheduled_for", "pk")
        return self.page(rows, lambda item: competency.followup_payload(request.user, item))

    def post(self, request):
        if not website_account_is_eligible(request.user) or not request.user.has_perm(competency.PLAN):
            raise PermissionDenied
        with override(self.language):
            values = _validated(FollowUpCreateSerializer, request.data)
        item = self.operation(lambda: competency.create_followup(request.user, **values))
        return Response(competency.followup_payload(request.user, item))


class FollowupDetailView(DevelopmentAPIView):
    def get(self, request, pk):
        item = get_object_or_404(competency.visible_followups(request.user), pk=pk)
        from .assignment_monitoring_views import can_monitor_employee

        return Response({
            **competency.followup_payload(request.user, item),
            "management_assignment_id": (
                item.assignment_id if item.assignment_id and can_monitor_employee(request.user, item.employee_id) else None
            ),
        })

    def post(self, request, pk):
        get_object_or_404(competency.visible_followups(request.user), pk=pk)
        with override(self.language):
            values = _validated(FollowupOutcomeSerializer, request.data)
        item = self.operation(lambda: competency.resolve_followup(request.user, pk, **values))
        return Response(competency.followup_payload(request.user, item))


class DevelopmentPlanListView(DevelopmentAPIView):
    def get(self, request):
        rows = _filter_employee(development.visible_plans(request.user), _employee_selection(request))
        return self.page(rows.order_by("-period_start", "-pk"), lambda item: {
            "id": item.pk,
            "title": item.title,
            "employee_name": item.employee.display_name,
            "status": item.status,
            "period_start": item.period_start.isoformat(),
            "period_end": item.period_end.isoformat(),
        })

    def post(self, request):
        if not website_account_is_eligible(request.user) or not request.user.has_perm(development.MANAGE):
            raise PermissionDenied
        with override(self.language):
            values = _validated(PlanCreateSerializer, request.data)
        plan = self.operation(lambda: development.create_plan(request.user, **values))
        from .development_management_views import plan_detail_payload

        return Response(plan_detail_payload(request.user, plan))


class DevelopmentPlanDetailView(DevelopmentAPIView):
    def get(self, request, pk):
        plan = get_object_or_404(development.visible_plans(request.user), pk=pk)
        from .development_management_views import plan_detail_payload

        return Response(plan_detail_payload(request.user, plan))

    def post(self, request, pk):
        get_object_or_404(development.visible_plans(request.user), pk=pk)
        with override(self.language):
            values = _validated(PlanDraftEditSerializer, request.data)
        token = values.pop("version_token")
        plan = self.operation(lambda: development.edit_plan(request.user, pk, expected_token=token, **values))
        from .development_management_views import plan_detail_payload

        return Response(plan_detail_payload(request.user, plan))


class TrainingRequestListView(DevelopmentAPIView):
    def get(self, request):
        rows = _filter_employee(development.visible_requests(request.user), _employee_selection(request))
        return self.page(rows.order_by("-pk"), lambda item: _request_payload(request.user, item))

    def post(self, request):
        with override(self.language):
            values = _validated(TrainingRequestSerializer, request.data)
        item = self.operation(lambda: development.submit_request(request.user, **values))
        return Response(_request_payload(request.user, item))


class TrainingRequestReviewView(DevelopmentAPIView):
    def get(self, request, pk):
        item = get_object_or_404(development.visible_requests(request.user), pk=pk)
        from .assignment_monitoring_views import can_monitor_employee

        return Response({
            **_request_payload(request.user, item),
            "management_assignment_id": (
                item.assignment_id if item.assignment_id and can_monitor_employee(request.user, item.employee_id) else None
            ),
        })

    def post(self, request, pk):
        get_object_or_404(development.visible_requests(request.user), pk=pk)
        with override(self.language):
            values = _validated(TrainingRequestReviewSerializer, request.data)
        item = self.operation(lambda: development.review_request(request.user, pk, **values))
        return Response(_request_payload(request.user, item))


class RequestSubjectsView(DevelopmentAPIView):
    def get(self, request):
        rows = development.request_subjects(request.user)
        search = _validated(DevelopmentSearchSerializer, request.query_params).get("search")
        if search:
            rows = rows.filter(display_name__icontains=search)
        return self.page(rows.order_by("display_name", "pk"), lambda item: {
            "id": item.pk, "title": item.display_name, "is_self": item.user_id == request.user.pk,
        })


class RequestTrainingView(DevelopmentAPIView):
    def get(self, request):
        actor = request.user
        if not (development.request_subjects(actor).exists() or actor.has_perm(development.REVIEW_REQUEST)):
            raise PermissionDenied
        rows = Training.objects.filter(is_active=True, versions__status=TrainingVersion.Status.PUBLISHED).distinct()
        search = _validated(DevelopmentSearchSerializer, request.query_params).get("search")
        if search:
            rows = rows.filter(Q(catalog_title__icontains=search) | Q(code__icontains=search))
        return self.page(rows.order_by("catalog_title", "pk"), lambda item: {"id": item.pk, "title": item.catalog_title})


class LearningPathListView(DevelopmentAPIView):
    def get(self, request):
        rows = _filter_employee(development.visible_enrollments(request.user), _employee_selection(request))
        return self.page(rows.order_by("-pk"), lambda item: {
            "id": item.pk, "title": (item.path.title_hi or item.path.title) if self.language == "hi" else item.path.title,
            "employee_name": item.employee.display_name, "status": item.path.status,
        })


class LearningPathDetailView(DevelopmentAPIView):
    def get(self, request, pk):
        item = get_object_or_404(development.visible_enrollments(request.user), pk=pk)
        payload = development.path_progress(item, language=self.language)
        from .assignment_monitoring_views import can_monitor_employee

        if any(step["assignment_id"] for step in payload["steps"]) and can_monitor_employee(request.user, item.employee_id):
            for step in payload["steps"]:
                step["management_assignment_id"] = step["assignment_id"]
        return Response(payload)


class TrainingCalendarView(DevelopmentAPIView):
    def get(self, request):
        with override(self.language):
            values = _validated(CalendarFilterSerializer, request.query_params)
        return Response(self.operation(lambda: delivery.calendar_events(request.user, **values)))


class FeedbackAssignmentListView(DevelopmentAPIView):
    def get(self, request):
        return self.page(_feedback_assignments(request.user), lambda item: {
            "id": item.pk, "title": _title(item.training_version, self.language),
        })


class TrainingFeedbackView(DevelopmentAPIView):
    def get(self, request, pk):
        return Response(self.operation(lambda: delivery.feedback_questions(request.user, pk)))

    def post(self, request, pk):
        with override(self.language):
            question_count = delivery.feedback_question_count(request.user, pk)
            serializer = FeedbackSerializer(data=request.data, context={"question_count": question_count})
            serializer.is_valid(raise_exception=True)
        item = self.operation(lambda: delivery.submit_training_feedback(request.user, pk, **serializer.validated_data))
        return Response({"id": item.pk, "submitted": True})


class PracticalParticipantListView(DevelopmentAPIView):
    def get(self, request):
        if not request.user.has_perm(RECORD_PRACTICAL_EVALUATION):
            raise PermissionDenied
        return self.page(_practical_participants(request.user), lambda item: {
            "id": item.pk, "title": _title(item.session.training_version, self.language),
            "employee_name": item.assignment.employee.display_name,
        })


class PracticalEvaluationView(DevelopmentAPIView):
    def get(self, request, pk):
        return Response(self.operation(lambda: delivery.practical_checklist(request.user, pk)))

    def post(self, request, pk):
        get_object_or_404(_practical_participants(request.user), pk=pk)
        with override(self.language):
            values = _validated(PracticalEvaluationSerializer, request.data)
        self.operation(lambda: save_practical_evaluation(request.user, pk, **values))
        return Response(self.operation(lambda: delivery.practical_checklist(request.user, pk)))
