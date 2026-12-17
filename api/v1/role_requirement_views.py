"""Independent requirement permissions; global assignment authority for role batches."""

from django.core.exceptions import PermissionDenied, ValidationError as DjangoValidationError
from django.db import IntegrityError, OperationalError
from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404
from django.utils.cache import add_never_cache_headers
from rest_framework import generics, serializers
from rest_framework.exceptions import APIException, PermissionDenied as APIPermissionDenied
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from organization.models import Employee, JobRole
from training.assignment_errors import is_duplicate_assignment
from training.forms import RoleTrainingAssignmentForm
from training.models import RoleTrainingRequirement, TrainingAssignment, TrainingVersion

from . import role_requirement_services as services
from .role_requirement_serializers import (
    RequirementCreateSerializer, RequirementCreationOptionsQuerySerializer,
    RequirementJobRoleOptionSerializer, RequirementQuerySerializer, RequirementSerializer,
    RequirementUpdateSerializer, RequirementVersionOptionSerializer, RoleBatchInputSerializer,
)
from .training_management_views import TrainingManagementMixin, _is_unique_constraint_conflict, _validation_error


class RequirementConflict(APIException):
    status_code = 409
    default_code = "conflict"
    default_detail = "Another operation conflicts with this request. Refresh before trying again."


def write_operation(operation):
    try:
        return operation()
    except services.StaleRequirementError as exc:
        raise RequirementConflict(exc.messages[0]) from exc
    except DjangoValidationError as exc:
        raise _validation_error(exc) from exc
    except PermissionDenied as exc:
        raise APIPermissionDenied() from exc
    except IntegrityError as exc:
        if (_is_unique_constraint_conflict(exc, RoleTrainingRequirement, "unique_role_training_version")
                or is_duplicate_assignment(exc)):
            raise RequirementConflict() from exc
        raise
    except OperationalError as exc:
        if exc.args and exc.args[0] in (1205, 1213):
            raise RequirementConflict() from exc
        raise


def requirement_queryset():
    return RoleTrainingRequirement.objects.select_related("job_role", "training_version__training")


class RequirementCreationOptionsView(TrainingManagementMixin, generics.ListAPIView):
    http_method_names = ["get", "head", "options"]
    method_permissions = {
        method: "training.add_roletrainingrequirement" for method in ("GET", "HEAD", "OPTIONS")
    }

    def get_serializer_class(self):
        if self.request.query_params.get("kind") == "job_roles":
            return RequirementJobRoleOptionSerializer
        return RequirementVersionOptionSerializer

    def get_queryset(self):
        query = RequirementCreationOptionsQuerySerializer(data=dict(self.request.query_params.items()))
        query.is_valid(raise_exception=True)
        if query.validated_data["kind"] == "job_roles":
            return JobRole.objects.filter(is_active=True).only("id", "code", "name").order_by("name", "pk")
        # Match the creation form, including published versions in inactive catalogs.
        return TrainingVersion.objects.filter(status=TrainingVersion.Status.PUBLISHED).select_related(
            "training",
        ).only(
            "id", "training_id", "title", "version_number", "training__id", "training__catalog_title",
        ).order_by("training__catalog_title", "training_id", "version_number", "pk")


class RequirementListView(TrainingManagementMixin, generics.ListAPIView):
    serializer_class = RequirementSerializer
    parser_classes = [JSONParser]
    method_permissions = {method: "training.view_roletrainingrequirement" for method in ("GET", "HEAD", "OPTIONS")}
    method_permissions["POST"] = "training.add_roletrainingrequirement"
    http_method_names = ["get", "head", "options", "post"]

    def get_queryset(self):
        # Avoid QueryDict checkbox defaults: omitted is_active means no filter.
        query = RequirementQuerySerializer(data=dict(self.request.query_params.items()))
        query.is_valid(raise_exception=True)
        values = query.validated_data
        qs = requirement_queryset()
        for field in ("job_role_id", "training_version_id", "is_active"):
            if field in values:
                qs = qs.filter(**{field: values[field]})
        if values.get("search"):
            value = values["search"]
            qs = qs.filter(Q(job_role__code__icontains=value) | Q(job_role__name__icontains=value)
                           | Q(training_version__training__catalog_title__icontains=value)
                           | Q(training_version__title__icontains=value))
        return qs.order_by("job_role__name", "training_version__training__catalog_title", "training_version__version_number", "pk")

    def post(self, request):
        serializer = RequirementCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instance = write_operation(lambda: services.save_requirement(request.user, serializer.validated_data))
        return Response(RequirementSerializer(instance).data, status=201)


class RequirementDetailView(TrainingManagementMixin, generics.RetrieveAPIView):
    serializer_class = RequirementSerializer
    parser_classes = [JSONParser]
    queryset = requirement_queryset()
    method_permissions = {method: "training.view_roletrainingrequirement" for method in ("GET", "HEAD", "OPTIONS")}
    method_permissions["PATCH"] = "training.change_roletrainingrequirement"
    http_method_names = ["get", "head", "options", "patch"]

    def patch(self, request, pk):
        serializer = RequirementUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        token = values.pop("expected_updated_at")
        instance = write_operation(lambda: services.save_requirement(request.user, values, pk, expected_updated_at=token))
        return Response(RequirementSerializer(instance).data)


class RequirementRevisionView(TrainingManagementMixin, generics.GenericAPIView):
    http_method_names = ["get", "head", "options"]
    method_permissions = {method: "training.change_roletrainingrequirement" for method in ("GET", "HEAD", "OPTIONS")}

    def get(self, request, pk):
        requirement = get_object_or_404(RoleTrainingRequirement.objects.only("updated_at"), pk=pk)
        response = Response({"expected_updated_at": serializers.DateTimeField().to_representation(requirement.updated_at)})
        add_never_cache_headers(response)
        return response


class RoleBatchCreateView(TrainingManagementMixin, generics.GenericAPIView):
    serializer_class = RoleBatchInputSerializer
    parser_classes = [JSONParser]
    method_permissions = {method: "training.add_trainingassignment" for method in ("POST", "OPTIONS")}
    http_method_names = ["post", "options"]

    def post(self, request, pk):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = write_operation(lambda: services.execute_role_batch(request.user, pk, **serializer.validated_data))
        return Response(result)


class RoleBatchPreviewView(TrainingManagementMixin, generics.GenericAPIView):
    http_method_names = ["get", "head", "options"]
    method_permissions = {method: "training.add_trainingassignment" for method in ("GET", "HEAD", "OPTIONS")}

    def get(self, request, pk):
        from .development_views import DevelopmentPagination

        requirement = get_object_or_404(requirement_queryset(), pk=pk)
        rows = Employee.objects.filter(job_role_id=requirement.job_role_id).annotate(
            already_assigned=Exists(TrainingAssignment.objects.filter(
                employee_id=OuterRef("pk"), training_version_id=requirement.training_version_id,
            )),
        ).order_by("display_name", "pk")
        pagination = DevelopmentPagination()
        page = pagination.paginate_queryset(rows, request, view=self)
        response = pagination.get_paginated_response([{
            "id": employee.pk, "employee_name": employee.display_name, "employee_code": employee.employee_code,
            "outcome": "INACTIVE" if not employee.is_active else (
                "ALREADY_ASSIGNED" if employee.already_assigned else "ELIGIBLE"
            ),
        } for employee in page])
        response.data.update(
            requirement=RequirementSerializer(requirement).data,
            eligible_count=rows.filter(is_active=True, already_assigned=False).count(),
            may_apply=requirement.is_active and requirement.training_version.status == TrainingVersion.Status.PUBLISHED,
        )
        add_never_cache_headers(response)
        return response


class RoleBatchOptionsView(TrainingManagementMixin, generics.GenericAPIView):
    http_method_names = ["get", "head", "options"]
    method_permissions = RoleBatchPreviewView.method_permissions

    def get(self, request):
        from .development_views import DevelopmentPagination

        search = serializers.CharField(max_length=150, allow_blank=True).run_validation(
            request.query_params.get("search", ""),
        )
        rows = RoleTrainingAssignmentForm().fields["role_requirement"].queryset
        if search:
            rows = rows.filter(Q(job_role__name__icontains=search) | Q(job_role__code__icontains=search)
                               | Q(training_version__training__catalog_title__icontains=search)
                               | Q(training_version__title__icontains=search))
        pagination = DevelopmentPagination()
        page = pagination.paginate_queryset(rows.order_by("job_role__name", "training_version__title", "pk"), request, view=self)
        response = pagination.get_paginated_response([{
            "id": row.pk,
            "title": row.job_role.name,
            "subtitle": f"{row.training_version.title} (v{row.training_version.version_number})",
        } for row in page])
        add_never_cache_headers(response)
        return response
