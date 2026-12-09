"""Permission-scoped assignment monitoring, separate from personal learning."""

from django.shortcuts import get_object_or_404
from rest_framework import generics
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework_simplejwt.authentication import JWTAuthentication

from api.pagination import StandardResultsSetPagination
from api.permissions import IsMobileAccount
from organization.models import Employee
from organization.scopes import employee_scope
from reports.queries import can_view_operational_reports, is_eligible_actor, is_manager_reporter
from training.models import TrainingAssignment
from training.views import can_manage_assignments

from .assignment_monitoring_serializers import ManagedAssignmentSerializer
from .assignment_queries import with_assignment_summary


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


class EmployeeAssignmentListView(generics.ListAPIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsMobileAccount, HasAssignmentMonitoringAuthority]
    pagination_class = StandardResultsSetPagination
    serializer_class = ManagedAssignmentSerializer
    http_method_names = ["get", "head", "options"]

    def get_queryset(self):
        user = self.request.user
        if _has_company_monitoring_authority(user):
            employees = Employee.objects.all()
        else:
            employees = employee_scope(user).filter(is_active=True).exclude(user=user)
        # Resolve within monitoring scope before pagination, including for empty
        # lists. Foreign/inactive/self and nonexistent targets share a 404.
        employee = get_object_or_404(employees.only("pk"), pk=self.kwargs["employee_id"])
        assignments = TrainingAssignment.objects.filter(employee_id=employee.pk).select_related("training_version")
        return with_assignment_summary(assignments).order_by("-assigned_at", "-pk")
