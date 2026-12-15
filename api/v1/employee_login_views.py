"""Employee-scoped access to the existing Superuser Center provisioning rules."""

from django.contrib.auth import get_user_model
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from accounts.system_admin_forms import CreateSystemUserForm, SystemUserEmployeeLinkForm
from accounts.system_admin_services import create_system_user, link_system_user_employee
from accounts.website_access import website_account_is_eligible
from organization.models import Employee

from .development_serializers import identifier
from .development_views import DevelopmentAPIView, DevelopmentConflict
from .training_management_serializers import ExplicitInputSerializer


class AccountConfirmation(ExplicitInputSerializer):
    confirm = serializers.ChoiceField(choices=(True,))


class CreateEmployeeLoginInput(AccountConfirmation):
    username = serializers.CharField(max_length=150)
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    email = serializers.EmailField(max_length=254, required=False, allow_blank=True)


class LinkEmployeeLoginInput(AccountConfirmation):
    account_id = identifier()


class EmployeeLoginAPI(DevelopmentAPIView):
    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not request.user.is_superuser or not website_account_is_eligible(request.user):
            raise PermissionDenied

    def employee(self, pk):
        employee = get_object_or_404(Employee.objects.only("id", "user_id", "is_active"), pk=pk)
        if employee.user_id is not None:
            raise DevelopmentConflict("This employee already has a login account.")
        return employee

    def targets(self, employee):
        accounts = (get_user_model().objects.filter(employee__isnull=True, is_superuser=False)
                    .exclude(pk=self.request.user.pk).only("id", "username", "is_active"))
        if not employee.is_active:
            accounts = accounts.filter(is_active=False)
        return accounts.order_by("username", "pk")

    def input(self, serializer):
        form = serializer(data=self.request.data)
        form.is_valid(raise_exception=True)
        return form.validated_data

    def form_values(self, form):
        if not form.is_valid():
            raise serializers.ValidationError({key: list(errors) for key, errors in form.errors.items()})
        return form.cleaned_data

    def result(self, employee, *, status=200):
        return Response({"employee_id": employee.pk, "login_status": "ACTIVE" if employee.user.is_active else "INACTIVE"},
                        status=status)


class EmployeeLoginChoicesView(EmployeeLoginAPI):
    def get(self, request, pk):
        accounts = self.targets(self.employee(pk))
        search = serializers.CharField(max_length=150, allow_blank=True).run_validation(request.query_params.get("search", ""))
        if search:
            accounts = accounts.filter(Q(username__icontains=search))
        return self.page(accounts, lambda user: {"id": user.pk, "username": user.username, "is_active": user.is_active})


class EmployeeLoginCreateView(EmployeeLoginAPI):
    def post(self, request, pk):
        employee = self.employee(pk)
        fields = self.input(CreateEmployeeLoginInput)
        values = self.form_values(CreateSystemUserForm({**fields, "employee": employee.pk}))
        self.operation(lambda: create_system_user(request.user, values))
        employee.refresh_from_db(fields=["user"])
        return self.result(employee, status=201)


class EmployeeLoginLinkView(EmployeeLoginAPI):
    def post(self, request, pk):
        employee = self.employee(pk)
        fields = self.input(LinkEmployeeLoginInput)
        target = get_object_or_404(self.targets(employee), pk=fields["account_id"])
        values = self.form_values(SystemUserEmployeeLinkForm(
            {"employee": employee.pk, "confirm": fields["confirm"]}, target=target,
        ))
        self.operation(lambda: link_system_user_employee(request.user, target.pk, values["employee"].pk))
        employee.refresh_from_db(fields=["user"])
        return self.result(employee)
