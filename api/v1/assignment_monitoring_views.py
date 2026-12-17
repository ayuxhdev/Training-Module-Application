"""Permission-scoped assignment monitoring, separate from personal learning."""

from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils.cache import add_never_cache_headers
from rest_framework import generics, serializers
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.authentication import JWTAuthentication

from api.pagination import StandardResultsSetPagination
from api.permissions import IsMobileAccount
from certifications.services import assignment_certificate_status
from organization.models import Employee
from organization.scopes import employee_scope
from reports.queries import can_view_operational_reports, is_eligible_actor, is_manager_reporter
from training import delivery_services as delivery
from training.models import TrainingAssignment
from training.physical_services import learner_physical_status
from training.views import TrainingAssignmentDetailView, can_manage_assignments

from .assignment_monitoring_serializers import ManagedAssignmentSerializer
from .assignment_queries import with_assignment_summary
from .development_serializers import identifier
from .development_views import DevelopmentPagination


def _has_company_monitoring_authority(user):
    # Preserve company monitoring for operational reporting roles and explicit
    # global assignment grants without exposing employee assignments to MD.
    return can_view_operational_reports(user) or (
        is_eligible_actor(user) and can_manage_assignments(user)
    )


class HasAssignmentMonitoringAuthority(BasePermission):
    def has_permission(self, request, view):
        # Company operational/assignment authority or active Manager reporting
        # hierarchy, excluding aggregate-only MD, directory visibility, and the
        # separate permission to create team assignments.
        return _has_company_monitoring_authority(request.user) or is_manager_reporter(request.user)


def monitored_employees(user):
    if _has_company_monitoring_authority(user):
        return Employee.objects.all()
    if is_manager_reporter(user):
        return employee_scope(user).filter(is_active=True).exclude(user=user)
    return Employee.objects.none()


def can_monitor_employee(user, employee_id):
    return monitored_employees(user).filter(pk=employee_id).exists()


class AssignmentDirectoryQuery(serializers.Serializer):
    search = serializers.CharField(max_length=150, required=False, allow_blank=True)
    status = serializers.ChoiceField(choices=TrainingAssignment.Status.values, required=False)
    overdue = serializers.BooleanField(required=False)
    employee_id = identifier(required=False)
    training_version_id = identifier(required=False)
    role_requirement_id = identifier(required=False)


class PrivateAssignmentReadMixin:
    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        add_never_cache_headers(response)
        return response


def managed_assignments(user):
    return TrainingAssignment.objects.filter(employee__in=monitored_employees(user)).select_related(
        "employee", "training_version__training", "job_role_at_assignment", "department_at_assignment", "assigned_by",
    )


class AssignmentDirectoryMixin(PrivateAssignmentReadMixin):
    pagination_class = DevelopmentPagination

    def get(self, request):
        query = AssignmentDirectoryQuery(data=dict(request.query_params.items()))
        query.is_valid(raise_exception=True)
        fields = query.validated_data
        rows = with_assignment_summary(managed_assignments(request.user))
        for key in ("employee_id", "training_version_id", "role_requirement_id", "status"):
            if key in fields:
                rows = rows.filter(**{key: fields[key]})
        if "overdue" in fields:
            rows = rows.filter(is_overdue=fields["overdue"])
        if search := fields.get("search"):
            rows = rows.filter(
                Q(employee__display_name__icontains=search) | Q(employee__employee_code__icontains=search)
                | Q(training_version__title__icontains=search) | Q(training_version__training__catalog_title__icontains=search)
                | Q(training_version__training__code__icontains=search)
            )
        page = self.paginate_queryset(rows.order_by("-assigned_at", "-pk"))
        return self.get_paginated_response(AssignmentDirectorySerializer(page, many=True).data)


class AssignmentDirectorySerializer(ManagedAssignmentSerializer):
    employee_id = serializers.IntegerField(read_only=True)
    employee_name = serializers.CharField(source="employee.display_name", read_only=True)
    employee_code = serializers.CharField(source="employee.employee_code", read_only=True)
    catalog_title = serializers.CharField(source="training_version.training.catalog_title", read_only=True)
    source = serializers.CharField(read_only=True)

    class Meta(ManagedAssignmentSerializer.Meta):
        fields = ManagedAssignmentSerializer.Meta.fields + (
            "employee_id", "employee_name", "employee_code", "catalog_title", "source",
        )
        read_only_fields = fields


class ManagedAssignmentDetailView(PrivateAssignmentReadMixin, generics.GenericAPIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsMobileAccount, HasAssignmentMonitoringAuthority]
    http_method_names = ["get", "head", "options"]

    def get(self, request, pk):
        assignment = get_object_or_404(with_assignment_summary(managed_assignments(request.user)), pk=pk)
        progress = TrainingAssignmentDetailView.management_progress(assignment)
        physical = learner_physical_status(assignment)
        certificate = assignment_certificate_status(assignment)
        feedback_id = None
        if request.user.has_perm(delivery.FEEDBACK_REVIEW):
            feedback_id = delivery.visible_feedback(request.user).filter(assignment_id=pk).values_list("pk", flat=True).first()
        return Response({
            **AssignmentDirectorySerializer(assignment).data,
            "role_requirement_id": assignment.role_requirement_id,
            "department_at_assignment": assignment.department_at_assignment.name,
            "job_role_at_assignment": assignment.job_role_at_assignment.name,
            "assigned_by": assignment.assigned_by.get_username() if assignment.assigned_by_id else None,
            "feedback_review_id": feedback_id,
            "modules": progress["modules"],
            "assessments": progress["assessments"],
            "physical": None if physical is None else {
                **physical,
                "sessions": [
                    {key: row[key] for key in ("scheduled_at", "status", "attendance", "practical_status", "practical_passed")}
                    for row in physical["sessions"]
                ],
            },
            "certificate": {
                "status": certificate["status"],
                "issued_at": progress["certificate_issued_at"],
                "revoked_at": progress["certificate_revoked_at"],
            },
        })


class EmployeeAssignmentListView(PrivateAssignmentReadMixin, generics.ListAPIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsMobileAccount, HasAssignmentMonitoringAuthority]
    pagination_class = StandardResultsSetPagination
    serializer_class = ManagedAssignmentSerializer
    http_method_names = ["get", "head", "options"]

    def get_queryset(self):
        user = self.request.user
        employees = monitored_employees(user)
        # Resolve within monitoring scope before pagination, including for empty
        # lists. Foreign/inactive/self and nonexistent targets share a 404.
        employee = get_object_or_404(employees.only("pk"), pk=self.kwargs["employee_id"])
        assignments = TrainingAssignment.objects.filter(employee_id=employee.pk).select_related("training_version")
        return with_assignment_summary(assignments).order_by("-assigned_at", "-pk")
