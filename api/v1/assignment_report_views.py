"""Read-only report API. Filters narrow the website reporting scope, never expand it."""

from django.utils import timezone
from django.utils.translation import gettext as _
from rest_framework import generics, serializers
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.utils.urls import replace_query_param
from rest_framework.views import APIView
from rest_framework_simplejwt.authentication import JWTAuthentication

from api.pagination import StandardResultsSetPagination
from api.permissions import IsMobileAccount
from reports.queries import (
    apply_period_filter,
    assignment_metrics,
    assignment_queryset_for_user,
    can_export_assignment_reports,
    can_export_departmental_summary,
    can_view_company_aggregate_reports,
    can_view_departmental_summary,
    can_view_detailed_assignment_reports,
    can_view_operational_reports,
    departmental_summary_rows,
    report_employee_scope,
)
from training.models import TrainingAssignment

from .assignment_report_csv import assignment_report_csv_response, department_summary_csv_response
from .assignment_report_queries import assignment_report_options, assignment_report_queryset
from .assignment_report_serializers import (
    AssignmentReportQuerySerializer, AssignmentReportSerializer,
    ReportOptionSerializer, ReportVersionOptionSerializer,
)
from .management_serializers import DashboardPeriodQuerySerializer


class HasAssignmentReportAccess(BasePermission):
    def has_permission(self, request, view):
        return can_view_detailed_assignment_reports(request.user)


class HasAssignmentReportExportAccess(BasePermission):
    def has_permission(self, request, view):
        return can_export_assignment_reports(request.user)


class HasDepartmentSummaryAccess(BasePermission):
    def has_permission(self, request, view):
        return can_view_departmental_summary(request.user)


class HasDepartmentSummaryExportAccess(BasePermission):
    def has_permission(self, request, view):
        return can_export_departmental_summary(request.user)


class AssignmentReportMixin:
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsMobileAccount, HasAssignmentReportAccess]
    pagination_class = StandardResultsSetPagination
    http_method_names = ["get", "head", "options"]


class AssignmentReportView(AssignmentReportMixin, generics.ListAPIView):
    serializer_class = AssignmentReportSerializer

    def get_validated_query(self):
        query = AssignmentReportQuerySerializer(data=dict(self.request.query_params.items()))
        query.is_valid(raise_exception=True)
        return query.validated_data

    def get_queryset(self):
        return assignment_report_queryset(self.request.user, self.get_validated_query())


class AssignmentReportExportView(AssignmentReportView):
    """Download all scoped matches, independent of JSON list pagination."""

    permission_classes = [IsAuthenticated, IsMobileAccount, HasAssignmentReportExportAccess]

    def get(self, request, *args, **kwargs):
        filters = self.get_validated_query()
        assignments = assignment_report_queryset(request.user, filters)
        scope = "company" if can_view_operational_reports(request.user) else "team"
        return assignment_report_csv_response(
            assignments,
            actor=request.user,
            scope=scope,
            filters=filters,
        )

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        # Errors must not be cached either; only successful responses are CSV.
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response


class DepartmentSummaryBaseView(APIView):
    authentication_classes = [JWTAuthentication]
    http_method_names = ["get", "head", "options"]

    def get_department_payload(self, request):
        raw_period = {
            key: value
            for key in ("date_basis", "period", "date_from", "date_to")
            if (value := request.query_params.get(key)) is not None and value.strip() != ""
        }
        query = DashboardPeriodQuerySerializer(data=raw_period)
        query.is_valid(raise_exception=True)
        filters = query.validated_data
        now = timezone.now()
        assignments = assignment_queryset_for_user(request.user)
        bounds = {"date_basis": "assigned_at", "period": "", "date_from": None, "date_to": None}
        if filters:
            assignments, bounds = apply_period_filter(
                assignments,
                period=filters.get("period", ""),
                date_from=filters.get("date_from"),
                date_to=filters.get("date_to"),
                date_basis=filters.get("date_basis", "assigned_at"),
                as_of=now,
            )
        is_company = can_view_company_aggregate_reports(request.user)
        scoped_employees = report_employee_scope(request.user)
        rows = departmental_summary_rows(
            assignments,
            scoped_employees=scoped_employees,
            include_all_departments=is_company,
            as_of=now,
        )
        return {
            "scope": "company" if is_company else "team",
            "is_aggregate_only": not can_view_detailed_assignment_reports(request.user),
            "can_export_summary": can_export_departmental_summary(request.user),
            "metrics": assignment_metrics(assignments, now),
            "results": rows,
            "bounds": bounds,
        }


class DepartmentSummaryReportView(DepartmentSummaryBaseView):
    permission_classes = [IsAuthenticated, IsMobileAccount, HasDepartmentSummaryAccess]

    def get(self, request):
        payload = self.get_department_payload(request)
        payload.pop("bounds", None)
        return Response(payload)


class DepartmentSummaryExportView(DepartmentSummaryBaseView):
    permission_classes = [IsAuthenticated, IsMobileAccount, HasDepartmentSummaryExportAccess]

    def get(self, request):
        payload = self.get_department_payload(request)
        return department_summary_csv_response(
            payload["results"],
            actor=request.user,
            scope=payload["scope"],
            bounds=payload["bounds"],
        )

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response


class AssignmentReportFiltersView(AssignmentReportMixin, generics.GenericAPIView):
    """Each option collection has its own count/next/previous in pagination.

    Without kind, return page one of every collection. Follow a collection's
    next link (kind plus page) to enumerate it completely; page_size is 20/100.
    """

    def get(self, request):
        choices = assignment_report_options(request.user)
        kind = request.query_params.get("kind")
        if kind is not None and kind not in choices:
            raise serializers.ValidationError({"kind": _("Unknown filter collection.")})
        if kind is None and request.query_params.get("page", "1") != "1":
            raise serializers.ValidationError({"kind": _("Select a collection before paging.")})
        result = {"statuses": [
            {"value": value, "label": label} for value, label in TrainingAssignment.Status.choices
        ], "pagination": {}}
        for name, queryset in choices.items():
            if kind is not None and kind != name:
                continue
            paginator = self.pagination_class()
            page = paginator.paginate_queryset(queryset, request, view=self)
            if name == "training_versions":
                rows = [{"id": obj.pk, "training_id": obj.training_id,
                         "version_number": obj.version_number, "title": obj.title,
                         "label": f"{obj.training.catalog_title} - {obj.title} (v{obj.version_number})"}
                        for obj in page]
                serializer = ReportVersionOptionSerializer(rows, many=True)
            else:
                rows = [{"id": obj.pk, "label": obj.catalog_title if name == "trainings" else obj.name}
                        for obj in page]
                serializer = ReportOptionSerializer(rows, many=True)
            result[name] = serializer.data
            next_link = paginator.get_next_link()
            previous_link = paginator.get_previous_link()
            result["pagination"][name] = {
                "count": paginator.page.paginator.count,
                "next": replace_query_param(next_link, "kind", name) if next_link else None,
                "previous": replace_query_param(previous_link, "kind", name) if previous_link else None,
            }
        return Response(result)
