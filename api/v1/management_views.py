from collections.abc import Mapping

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.utils.translation import gettext as _
from rest_framework import generics, serializers
from rest_framework.exceptions import APIException, PermissionDenied
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.authentication import JWTAuthentication

from api.pagination import StandardResultsSetPagination
from api.permissions import IsMobileAccount
from audit.services import audit_snapshot, record_event
from certifications.models import Certificate
from organization.forms import PRIVATE_EMPLOYEE_FIELDS, employee_profile_revision, may_manage_linked_user
from organization.profile_access import can_edit_private_profile
from organization.models import Department, Employee, JobRole
from organization.org_chart import (
    build_organization_chart, can_view_inactive_chart_nodes, can_view_organization_chart, org_chart_department_options,
)
from organization.views import (
    _lock_employee_mutation_users, _lock_employee_references, _lock_reporting_hierarchy,
    can_view_company_directory, employee_scope,
)
from reports.queries import (
    apply_period_filter, assignment_metrics, assignment_queryset_for_user,
    can_export_assignment_reports, can_export_departmental_summary,
    can_view_detailed_assignment_reports, can_view_operational_reports,
    dashboard_mode, dashboard_role, departmental_summary_rows,
    incomplete_employee_rows, published_training_count, recent_attempts,
    report_employee_scope,
)

from .employee_private_profiles import private_inputs, save_private_records
from .management_serializers import (
    DashboardPeriodQuerySerializer, DepartmentWriteSerializer, EmployeeCreateSerializer,
    EmployeeDeactivationSerializer, EmployeeDirectoryDetailSerializer,
    EmployeeDirectoryFilterSerializer, EmployeeDirectoryProfileSerializer, EmployeeDirectorySerializer,
    EmployeeProfileWriteSerializer, JobRoleWriteSerializer,
    ManagementDashboardSerializer, OrganizationChartQuerySerializer, OrganizationReferenceSerializer,
)


class HasOrganizationPermission(BasePermission):
    def has_permission(self, request, view):
        return request.user.has_perm(view.required_permission)


class OrganizationReadMixin:
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsMobileAccount, HasOrganizationPermission]
    pagination_class = StandardResultsSetPagination


class EmployeeDirectoryMixin(OrganizationReadMixin):
    required_permission = "organization.view_employee"

    def require_private_write(self, data):
        private_edit = isinstance(data, Mapping) and "private_profile" in data
        if private_edit and not can_edit_private_profile(self.request.user):
            raise PermissionDenied
        return private_edit

    def get_queryset(self):
        user = self.request.user
        employees = Employee.objects.select_related("department", "job_role", "reporting_manager", "user")
        if not can_view_company_directory(user):
            employees = employees.filter(pk__in=employee_scope(user).values("pk"))
        return employees.order_by("display_name", "pk")


class EmployeeDirectoryView(EmployeeDirectoryMixin, generics.ListCreateAPIView):
    http_method_names = ["get", "post", "head", "options"]
    serializer_class = EmployeeDirectorySerializer

    @property
    def required_permission(self):
        return "organization.add_employee" if self.request.method == "POST" else "organization.view_employee"

    def get_serializer_class(self):
        return EmployeeCreateSerializer if self.request.method == "POST" else self.serializer_class

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        if self.request.method != "GET":
            return queryset

        raw_params = {}
        for key in ("search", "department_id", "job_role_id", "is_active"):
            val = self.request.query_params.get(key)
            if val is not None and val.strip() != "":
                raw_params[key] = val

        if not raw_params:
            return queryset

        query_serializer = EmployeeDirectoryFilterSerializer(data=raw_params)
        query_serializer.is_valid(raise_exception=True)
        filters = query_serializer.validated_data

        search = filters.get("search")
        if search:
            queryset = queryset.filter(
                Q(display_name__icontains=search) | Q(employee_code__icontains=search)
            )

        if "department_id" in filters:
            queryset = queryset.filter(department_id=filters["department_id"])

        if "job_role_id" in filters:
            queryset = queryset.filter(job_role_id=filters["job_role_id"])

        if "is_active" in filters:
            queryset = queryset.filter(is_active=filters["is_active"])

        return queryset

    def create(self, request, *args, **kwargs):
        private_edit = self.require_private_write(request.data)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        private = private_inputs(serializer)
        try:
            with transaction.atomic():
                if serializer.validated_data.get("reporting_manager") is not None:
                    _lock_reporting_hierarchy()
                user = serializer.validated_data.get("user")
                actor, target = _lock_employee_mutation_users(
                    request.user, self.required_permission, target_id=user.pk if user is not None else None,
                    private_edit=private_edit,
                )
                if user is not None:
                    if target is None:
                        raise serializers.ValidationError({"user": ["This login account is no longer available."]})
                    if not may_manage_linked_user(actor, target):
                        raise serializers.ValidationError({"user": ["You cannot link a privileged login account."]})
                    serializer.validated_data["user"] = target
                employee = serializer.save()  # Reuses model validation, uniqueness and hierarchy safeguards.
                fields = serializer.validated_data.keys()
                record_event(actor, "organization.employee.created", employee,
                    before={}, after={**audit_snapshot(employee), "changed_fields": [f for f in fields if f not in PRIVATE_EMPLOYEE_FIELDS]})
                save_private_records(actor, employee, private, fields)
            return Response(EmployeeDirectoryDetailSerializer(employee).data, status=201)
        except DjangoValidationError as exc:
            fields = exc.message_dict if hasattr(exc, "message_dict") else {"non_field_errors": exc.messages}
            raise serializers.ValidationError({"non_field_errors" if key == "__all__" else key: value
                                               for key, value in fields.items()}) from exc
        except IntegrityError as exc:
            # Translate only verified identity/link collisions, never unrelated failures.
            conflicts = {}
            if exc.args and exc.args[0] == 1062:
                for field, message in (
                    ("employee_code", "This employee code is already in use."),
                    ("user", "This login account is already linked to an employee."),
                ):
                    value = serializer.validated_data.get(field)
                    if value is not None and Employee.objects.filter(**{field: value}).exists():
                        conflicts[field] = [message]
            if conflicts:
                raise serializers.ValidationError(conflicts) from exc
            raise


class EmployeeProfileRevisionView(EmployeeDirectoryMixin, generics.GenericAPIView):
    http_method_names = ["get", "head", "options"]
    required_permission = "organization.change_employee"

    def get(self, request, pk):
        employee = get_object_or_404(self.get_queryset().select_related(None).only("updated_at"), pk=pk)
        response = Response({"profile_revision": employee_profile_revision(employee)})
        add_never_cache_headers(response)
        return response


class EmployeeProfileConflict(APIException):
    status_code = 409
    default_code = "profile_conflict"
    default_detail = "This employee profile changed. Reload it before saving."


class EmployeeDirectoryDetailView(EmployeeDirectoryMixin, generics.RetrieveUpdateAPIView):
    http_method_names = ["get", "patch", "head", "options"]
    serializer_class = EmployeeDirectoryDetailSerializer

    @property
    def required_permission(self):
        return "organization.change_employee" if self.request.method == "PATCH" else "organization.view_employee"

    def get_serializer_class(self):
        if self.request.method == "PATCH":
            return EmployeeProfileWriteSerializer
        return EmployeeDirectoryProfileSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        # Lock only the Employee, not the joined User or reference tables.
        return queryset.select_related(None).select_for_update() if self.request.method == "PATCH" else queryset

    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        return response

    def partial_update(self, request, *args, **kwargs):
        data = request.data
        private_edit = self.require_private_write(data)
        try:
            with transaction.atomic():
                if isinstance(data, Mapping) and data.get("reporting_manager") is not None:
                    # Employee.lock_parents() locks the hierarchy before the target.
                    # Use that same order before taking our own update lock.
                    _lock_reporting_hierarchy()
                employee = self.get_object()
                serializer = self.get_serializer(employee, data=data, partial=True)
                serializer.is_valid(raise_exception=True)
                revision = serializer.validated_data.pop("profile_revision", None)
                private = private_inputs(serializer)
                changed = [field for field, value in serializer.validated_data.items()
                           if getattr(employee, field) != value]
                disables_login = bool(changed and not employee.is_active and employee.user_id is not None)
                if disables_login:
                    # Lock the prospective references before taking the exclusive linked User lock.
                    values = serializer.validated_data
                    _lock_employee_references(
                        job_role_id=values["job_role"].pk if "job_role" in values else employee.job_role_id,
                        department_id=values["department"].pk if "department" in values else employee.department_id,
                    )
                actor, target = _lock_employee_mutation_users(
                    request.user, self.required_permission,
                    target_id=employee.user_id if disables_login else None, exclusive_target=disables_login,
                    private_edit=private_edit,
                )
                if disables_login:
                    if target is None or (target.is_active and not may_manage_linked_user(actor, target)):
                        raise PermissionDenied("You cannot disable this privileged login account.")
                if revision is None:
                    raise serializers.ValidationError({"profile_revision": [_("This field is required.")]})
                if revision != employee_profile_revision(employee):
                    raise EmployeeProfileConflict(_("This employee profile changed. Reload it before saving."))
                if changed:
                    before = audit_snapshot(employee)
                    employee = serializer.save()  # Includes the existing model full_clean()/cycle checks.
                    public_changes = [field for field in changed if field not in PRIVATE_EMPLOYEE_FIELDS]
                    if public_changes:
                        record_event(actor, "organization.employee.updated", employee,
                            before=before, after={**audit_snapshot(employee), "changed_fields": public_changes})
                save_private_records(actor, employee, private, changed)
                return Response(EmployeeDirectoryDetailSerializer(employee).data)
        except DjangoValidationError as exc:
            fields = exc.message_dict if hasattr(exc, "message_dict") else {"non_field_errors": exc.messages}
            raise serializers.ValidationError({"non_field_errors" if key == "__all__" else key: value
                                               for key, value in fields.items()}) from exc


class EmployeeDeactivationConflict(APIException):
    status_code = 409
    default_code = "employee_inactive"
    default_detail = "This employee is already inactive."


class EmployeeDeactivationView(EmployeeDirectoryMixin, generics.GenericAPIView):
    http_method_names = ["post", "options"]
    required_permission = "organization.change_employee"
    serializer_class = EmployeeDeactivationSerializer

    def get_queryset(self):
        # Keep Employee -> User lock ordering, without locking joined rows.
        return super().get_queryset().select_related(None).select_for_update()

    def post(self, request, *args, **kwargs):
        try:
            with transaction.atomic():
                employee = self.get_object()
                if employee.user_id == request.user.pk:
                    raise PermissionDenied("You cannot deactivate your own employee record.")
                actor, target = _lock_employee_mutation_users(
                    request.user, self.required_permission, target_id=employee.user_id, exclusive_target=True,
                )
                if employee.user_id:
                    if target is None or not may_manage_linked_user(actor, target):
                        raise PermissionDenied("You cannot deactivate this privileged account.")
                    employee.user = target
                if not employee.is_active:
                    raise EmployeeDeactivationConflict()
                serializer = self.get_serializer(data=request.data)
                serializer.is_valid(raise_exception=True)
                before = audit_snapshot(employee)
                employee.is_active = False
                employee.deactivation_reason = serializer.validated_data["reason"]
                employee.save()  # Sets deactivated_at and disables the linked User.
                record_event(actor, "organization.employee.deactivated", employee,
                    before=before, after=audit_snapshot(employee), reason=employee.deactivation_reason)
            # Reload the linked login status changed by Employee.save().
            employee.refresh_from_db()
            return Response(EmployeeDirectoryDetailSerializer(employee).data)
        except DjangoValidationError as exc:
            fields = exc.message_dict if hasattr(exc, "message_dict") else {"non_field_errors": exc.messages}
            raise serializers.ValidationError({"non_field_errors" if key == "__all__" else key: value
                                               for key, value in fields.items()}) from exc


class OrganizationReferenceMixin(OrganizationReadMixin):
    @property
    def required_permission(self):
        action = {"POST": "add", "PATCH": "change"}.get(self.request.method, "view")
        return f"organization.{action}_{self.queryset.model._meta.model_name}"

    def get_serializer_class(self):
        return self.write_serializer_class if self.request.method in ("POST", "PATCH") else OrganizationReferenceSerializer

    def perform_create(self, serializer):
        self._save_reference(serializer)

    def perform_update(self, serializer):
        self._save_reference(serializer)

    def _save_reference(self, serializer):
        model = self.queryset.model
        creating = serializer.instance is None
        try:
            with transaction.atomic():
                if not creating:
                    # Apply PATCH to the latest locked record, preserving unrelated
                    # attributes and taking the audit snapshot before any changes.
                    serializer.instance = get_object_or_404(
                        self.get_queryset().select_for_update(), pk=serializer.instance.pk,
                    )
                before = {} if creating else audit_snapshot(serializer.instance)
                changed = [field for field, value in serializer.validated_data.items()
                           if creating or getattr(serializer.instance, field) != value]
                instance = serializer.save()  # ValidatedModel.save() also calls full_clean().
                if creating or changed:
                    verb = "created" if creating else "updated"
                    record_event(self.request.user, f"{instance._meta.label_lower}.{verb}", instance,
                        before=before, after={**audit_snapshot(instance), "changed_fields": changed})
        except DjangoValidationError as exc:
            fields = exc.message_dict if hasattr(exc, "message_dict") else {"non_field_errors": exc.messages}
            raise serializers.ValidationError({"non_field_errors" if key == "__all__" else key: value
                                               for key, value in fields.items()}) from exc
        except IntegrityError as exc:
            # Only map an actual code collision (including a concurrent insert).
            # Other integrity failures must remain visible as operational errors.
            code = serializer.validated_data.get("code")
            conflicts = model.objects.filter(code=code)
            if serializer.instance is not None:
                conflicts = conflicts.exclude(pk=serializer.instance.pk)
            if exc.args and exc.args[0] == 1062 and code is not None and conflicts.exists():
                raise serializers.ValidationError({"code": ["This code is already in use."]}) from exc
            raise


class DepartmentReferenceView(OrganizationReferenceMixin, generics.ListCreateAPIView):
    http_method_names = ["get", "post", "head", "options"]
    write_serializer_class = DepartmentWriteSerializer
    queryset = Department.objects.order_by("name", "pk")


class JobRoleReferenceView(OrganizationReferenceMixin, generics.ListCreateAPIView):
    http_method_names = ["get", "post", "head", "options"]
    write_serializer_class = JobRoleWriteSerializer
    queryset = JobRole.objects.order_by("name", "pk")


class DepartmentReferenceUpdateView(OrganizationReferenceMixin, generics.UpdateAPIView):
    http_method_names = ["patch", "options"]
    write_serializer_class = DepartmentWriteSerializer
    queryset = Department.objects.all()


class JobRoleReferenceUpdateView(OrganizationReferenceMixin, generics.UpdateAPIView):
    http_method_names = ["patch", "options"]
    write_serializer_class = JobRoleWriteSerializer
    queryset = JobRole.objects.all()


class ManagementDashboardView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsMobileAccount]

    def get(self, request):
        # Match the portal: company permissions take precedence over Manager membership.
        role = dashboard_role(request.user)
        if role not in ("company", "manager"):
            raise PermissionDenied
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
        if filters:
            assignments, _bounds = apply_period_filter(
                assignments,
                period=filters.get("period", ""),
                date_from=filters.get("date_from"),
                date_to=filters.get("date_to"),
                date_basis=filters.get("date_basis", "assigned_at"),
                as_of=now,
            )

        web_mode = dashboard_mode(request.user)
        if web_mode == "md":
            api_mode = "executive"
        elif role == "company":
            api_mode = "operational"
        else:
            api_mode = "team"

        is_operational = role == "company" and can_view_operational_reports(request.user)
        scoped_employees = report_employee_scope(request.user)
        department_summaries = departmental_summary_rows(
            assignments,
            scoped_employees=scoped_employees,
            include_all_departments=(role == "company"),
            as_of=now,
        )

        payload = {
            "scope": "company" if role == "company" else "team",
            "dashboard_mode": api_mode,
            "can_view_detailed_reports": can_view_detailed_assignment_reports(request.user),
            "can_export_reports": can_export_assignment_reports(request.user),
            "can_export_summary": can_export_departmental_summary(request.user),
            "can_view_org_chart": can_view_organization_chart(request.user),
            "metrics": assignment_metrics(assignments, now),
            "department_summaries": department_summaries,
            "recent_failures": (
                recent_attempts(assignments, failures_only=True)
                if (is_operational or role == "manager")
                else []
            ),
            "incomplete_employees": [],
        }
        if role == "company":
            payload["summary"] = {
                "active_employee_count": Employee.objects.filter(is_active=True).count(),
                "department_count": Department.objects.count(),
                "published_training_count": published_training_count(),
                "certificates_issued": Certificate.objects.count(),
            }
            if is_operational and web_mode == "hr":
                payload["incomplete_employees"] = incomplete_employee_rows(Employee.objects.all(), now)
        else:
            payload["summary"] = {
                "employees_in_scope": scoped_employees.filter(is_active=True).count(),
                "certificates_issued": Certificate.objects.filter(assignment__in=assignments).count(),
            }
            payload["incomplete_employees"] = incomplete_employee_rows(scoped_employees, now)
        return Response(ManagementDashboardSerializer(payload).data)


class OrganizationChartView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsMobileAccount]
    http_method_names = ["get", "head", "options"]

    def get(self, request):
        if not can_view_organization_chart(request.user):
            raise PermissionDenied
        raw = {
            key: value
            for key in ("department", "include_inactive")
            if (value := request.query_params.get(key)) is not None and value.strip() != ""
        }
        query = OrganizationChartQuerySerializer(data=raw)
        query.is_valid(raise_exception=True)
        filters = query.validated_data
        include_inactive = bool(filters.get("include_inactive")) and can_view_inactive_chart_nodes(request.user)
        chart = build_organization_chart(
            request.user,
            department_id=filters.get("department"),
            include_inactive=include_inactive,
        )
        departments = [
            {"id": d.pk, "code": d.code, "name": d.name}
            for d in org_chart_department_options(request.user)
        ]
        return Response({
            "scope": chart["scope"],
            "include_inactive": chart["include_inactive"],
            "can_include_inactive": chart["can_include_inactive"],
            "total_nodes": chart["total_nodes"],
            "departments": departments,
            "roots": chart["roots"],
        })
