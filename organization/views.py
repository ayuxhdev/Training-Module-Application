from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connections, transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from django.views.generic import CreateView, DetailView, ListView, UpdateView

from accounts.lifecycle_authorization import require_lifecycle_permission, share_locked_first
from accounts.website_access import website_account_is_eligible
from audit.mixins import AuditedFormMixin
from audit.services import audit_snapshot, record_event
from .forms import (
	DepartmentForm,
	EmployeeDeactivateForm,
	EmployeeDirectoryFilterForm,
	EmployeeExperienceFormSet,
	EmployeeForm,
	EmployeeQualificationFormSet,
	JobRoleForm,
	PRIVATE_EMPLOYEE_FIELDS,
	PRIVATE_EMPLOYEE_FORMSETS,
	may_manage_linked_user,
)
from .models import Department, Employee, JobRole
from .performance_services import EVALUATE, evaluation_employees, visible_training_needs
from .profile_access import can_edit_private_profile, can_view_private_profile, require_private_profile_write
from .profile_history import employee_profile_data, employee_team
from .org_chart import (
	build_organization_chart,
	can_view_inactive_chart_nodes,
	can_view_organization_chart,
	org_chart_department_options,
	org_chart_scope_kind,
)
from .scopes import employee_scope


MANAGE_EMPLOYEES = "organization.change_employee"
VIEW_EMPLOYEES = "organization.view_employee"
VIEW_COMPANY_DIRECTORY = "organization.view_company_employee_directory"


def can_manage(user):
	return user.is_superuser or user.has_perm(MANAGE_EMPLOYEES)


def can_view_company_directory(user):
	return can_manage(user) or user.has_perm(VIEW_COMPANY_DIRECTORY)


def _lock_reporting_hierarchy():
	list(Employee.objects.order_by("pk").select_for_update().values_list("pk", flat=True))


def _lock_for_read(queryset):
	if connections[queryset.db].vendor == "mysql":
		return share_locked_first(queryset)
	return queryset.select_for_update().first()


def _lock_employee_references(*, job_role_id, department_id):
	# A reference edit can hold its row while auditing against a User FK.
	_lock_for_read(JobRole.objects.filter(pk=job_role_id))
	_lock_for_read(Department.objects.filter(pk=department_id))


def _lock_linked_user_groups(actor, target=None):
	# Supported membership writes lock the User first. Lock its current groups
	# before interpreting their names, so a concurrent rename cannot confer or
	# remove the Administrator protection during the employee mutation.
	user_ids = (actor.pk, target.pk) if target is not None else (actor.pk,)
	group_ids = (
		get_user_model().groups.through.objects.filter(user_id__in=user_ids)
		.order_by("group_id").values_list("group_id", flat=True).distinct()
	)
	for group_id in list(group_ids):
		_lock_for_read(Group.objects.filter(pk=group_id))


def _lock_employee_mutation_users(actor, permission, *, target_id=None, exclusive_target=False, private_edit=False):
	# Take User locks after hierarchy/Employee locks, like the account services.
	# Holding the actor's User also serializes deactivation, which disables it
	# in the same transaction as the Employee change.
	user_ids = {actor.pk}
	if target_id is not None:
		user_ids.add(target_id)
	users = {}
	for user_id in sorted(user_ids):
		queryset = get_user_model().objects.filter(pk=user_id)
		# A shared authority lock permits unrelated audit FK checks on the User.
		if exclusive_target and user_id == target_id:
			users[user_id] = queryset.select_for_update().first()
		else:
			users[user_id] = _lock_for_read(queryset)
	current_actor = users.get(actor.pk)
	if current_actor is None or not website_account_is_eligible(current_actor):
		raise PermissionDenied
	target = users.get(target_id)
	if (target is not None or private_edit) and not current_actor.is_superuser:
		_lock_linked_user_groups(current_actor, target)
	# A fresh permission check alone cannot stop a Group grant from being
	# changed before commit. Keep the authoritative grant locked until then.
	using = current_actor._state.db
	current_actor = require_lifecycle_permission(current_actor, permission, using=using)
	if private_edit:
		require_private_profile_write(current_actor, using=using)
	return current_actor, target


class EmployeeListView(LoginRequiredMixin, ListView):
	model = Employee
	template_name = "organization/employee_list.html"
	context_object_name = "employees"
	paginate_by = 50

	def get_base_queryset(self):
		if not hasattr(self, "_base_queryset"):
			if not self.request.user.has_perm(VIEW_EMPLOYEES):
				self._base_queryset = Employee.objects.none()
			else:
				queryset = Employee.objects.select_related(
					"department",
					"job_role",
					"reporting_manager",
					"user",
				).defer("photo_key", *PRIVATE_EMPLOYEE_FIELDS)
				if can_view_company_directory(self.request.user):
					self._base_queryset = queryset
				else:
					self._base_queryset = queryset.filter(
						pk__in=employee_scope(self.request.user).values("pk")
					)
		return self._base_queryset

	def get_filter_form(self):
		if not hasattr(self, "_filter_form"):
			self._filter_form = EmployeeDirectoryFilterForm(
				self.request.GET,
				employees_queryset=self.get_base_queryset(),
			)
		return self._filter_form

	def get_queryset(self):
		queryset = self.get_base_queryset()
		filter_form = self.get_filter_form()
		if not filter_form.is_valid():
			return queryset.none()

		search = filter_form.cleaned_data["q"]
		if search:
			queryset = queryset.filter(
				Q(display_name__icontains=search) |
				Q(employee_code__icontains=search) |
				Q(designation__icontains=search)
			)
		department = filter_form.cleaned_data["department"]
		if department:
			queryset = queryset.filter(department=department)
		job_role = filter_form.cleaned_data["job_role"]
		if job_role:
			queryset = queryset.filter(job_role=job_role)
		status = filter_form.cleaned_data["status"]
		if status == "active":
			queryset = queryset.filter(is_active=True)
		elif status == "inactive":
			queryset = queryset.filter(is_active=False)
		return queryset.order_by("display_name", "pk")

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		filter_form = self.get_filter_form()
		context["filter_form"] = filter_form
		if filter_form.is_valid():
			params = {
				"q": filter_form.cleaned_data["q"],
				"department": filter_form.cleaned_data["department"].pk
				if filter_form.cleaned_data["department"] else "",
				"job_role": filter_form.cleaned_data["job_role"].pk
				if filter_form.cleaned_data["job_role"] else "",
				"status": filter_form.cleaned_data["status"],
			}
			context["page_query"] = urlencode({
				key: value for key, value in params.items() if value
			})
		else:
			context["page_query"] = ""
		return context


@method_decorator(never_cache, name="dispatch")
class EmployeeDetailView(LoginRequiredMixin, DetailView):
	model = Employee
	template_name = "organization/employee_detail.html"
	context_object_name = "employee"

	def get_queryset(self):
		if not self.request.user.has_perm(VIEW_EMPLOYEES):
			return Employee.objects.none()
		queryset = Employee.objects.select_related("department", "job_role", "reporting_manager", "user").defer(
			"photo_key", "reporting_manager__photo_key",
			*(f"reporting_manager__{field}" for field in PRIVATE_EMPLOYEE_FIELDS),
		)
		if not can_view_private_profile(self.request.user):
			queryset = queryset.defer(*PRIVATE_EMPLOYEE_FIELDS)
		return queryset if can_view_company_directory(self.request.user) else queryset.filter(
			pk__in=employee_scope(self.request.user).values("pk"))


	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		employee = self.object
		visible_employees = self.get_queryset()
		actor = self.request.user
		profile_data = employee_profile_data(actor, employee)
		from training.permissions import assignable_employees, can_assign_company_training, can_assign_team_training
		context.update(
			team=employee_team(employee, visible_employees),
			manager_in_scope=bool(
				employee.reporting_manager_id
				and visible_employees.filter(pk=employee.reporting_manager_id).exists()
			),
			learning=profile_data["learning"],
			can_manage_account=bool(actor.is_superuser),
			can_create_assignment=bool(
				employee.is_active
				and actor.has_perm("training.add_trainingassignment")
				and (can_assign_company_training(actor) or can_assign_team_training(actor))
				and assignable_employees(actor).filter(pk=employee.pk).exists()
			),
		)
		from .competency_services import visible_followups
		from .development_services import visible_plans

		context.update(
			development_followups=visible_followups(actor).filter(employee_id=employee.pk).order_by("-scheduled_for", "-pk")[:5],
			development_plans=visible_plans(actor).filter(employee_id=employee.pk).order_by("-pk")[:5],
			can_view_competencies=profile_data["competencies_visible"],
			competencies=profile_data["competencies"],
		)
		if profile_data["performance_visible"]:
			context.update(
				performance_history=profile_data["performance_history"],
				performance_needs=visible_training_needs(actor).filter(
					evaluation_item__evaluation__employee=employee,
				).select_related("training").order_by("-pk")[:5],
				performance_create_allowed=actor.has_perm(EVALUATE) and evaluation_employees(actor).filter(pk=employee.pk).exists(),
			)
		if profile_data["private_profile"] is not None:
			context.update(
				show_private_profile=True,
				**profile_data["private_profile"],
			)
		return context


class ManageEmployeeMixin(AuditedFormMixin, LoginRequiredMixin):
	permission_required = MANAGE_EMPLOYEES

	def dispatch(self, request, *args, **kwargs):
		if not (request.user.is_superuser or request.user.has_perm(self.permission_required)):
			raise Http404
		return super().dispatch(request, *args, **kwargs)

	def get_form_kwargs(self):
		kwargs = super().get_form_kwargs()
		if self.form_class is EmployeeForm:
			kwargs["actor"] = self.request.user
		return kwargs


@method_decorator(never_cache, name="dispatch")
class EmployeeWriteMixin(ManageEmployeeMixin):
	def get_form_kwargs(self):
		kwargs = super().get_form_kwargs()
		can_edit_private = can_edit_private_profile(self.request.user)
		if self.request.method == "POST":
			data = self.request.POST
			private_requested = data.get("private_profile") == "1"
			private_inputs = (
				"private_profile" in data
				or any(field in data for field in PRIVATE_EMPLOYEE_FIELDS)
				or any(key.startswith(("qualifications-", "experiences-")) for key in data)
			)
			if (private_inputs and not (private_requested and can_edit_private)) or (
				"photo" in data or "photo_key" in data or self.request.FILES
			):
				raise PermissionDenied
			kwargs["private_profile"] = private_requested
		else:
			kwargs["private_profile"] = can_edit_private
		return kwargs

	def get_private_formsets(self, form):
		if not form.private_profile:
			return {}
		if not hasattr(self, "profile_formsets"):
			self.profile_formsets = {
				prefix: factory(data=form.data if form.is_bound else None, instance=form.instance, prefix=prefix)
				for prefix, factory in zip(PRIVATE_EMPLOYEE_FORMSETS, (
					EmployeeQualificationFormSet, EmployeeExperienceFormSet,
				), strict=True)
			}
		return self.profile_formsets

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		context.update(self.get_private_formsets(context["form"]))
		return context

	def form_valid(self, form):
		creating = self.object is None
		try:
			with transaction.atomic():
				return self._save_employee_profile(form, creating=creating)
		except (IntegrityError, ValidationError):
			if creating:
				self.object = None
				form.instance.pk = None
				form.instance._state.adding = True
			form.add_error(None, "The profile could not be saved. Review the entries or reload the form.")
			return self.form_invalid(form)

	def _save_employee_profile(self, form, *, creating):
		if creating and form.instance.reporting_manager_id:
			_lock_reporting_hierarchy()
		candidate = form.cleaned_data["user"]
		first_link = candidate is not None and (creating or "user" in form.changed_data)
		# Saving an inactive Employee also disables the linked login. Guard
		# that side effect in a split state without blocking profile-only edits.
		disables_login = candidate is not None and not form.instance.is_active
		if disables_login:
			_lock_employee_references(
				job_role_id=form.instance.job_role_id, department_id=form.instance.department_id,
			)
		target_id = candidate.pk if first_link or disables_login else None
		actor, target = _lock_employee_mutation_users(
			self.request.user, self.permission_required, target_id=target_id, exclusive_target=disables_login,
			private_edit=form.private_profile,
		)
		if target_id is not None:
			if target is None:
				form.add_error("user", "This login account is no longer available. Reload the form.")
				return self.form_invalid(form)
			if (first_link or target.is_active) and not may_manage_linked_user(actor, target):
				form.add_error("user", (
					"You cannot link a privileged login account." if first_link
					else "You cannot disable this privileged login account."
				))
				return self.form_invalid(form)
			form.instance.user = target

		formsets = self.get_private_formsets(form)
		if not all([formset.is_valid() for formset in formsets.values()]):
			return self.form_invalid(form)

		self.request.user = actor
		response = super().form_valid(form)
		if response.status_code != 302:
			return response

		changed_sections = [field for field in PRIVATE_EMPLOYEE_FIELDS if field in form.changed_data]
		for prefix, formset in formsets.items():
			if formset.has_changed():
				formset.save()
				changed_sections.append(prefix)
		if changed_sections:
			# Audit only which part changed, without personal details or record values.
			record_event(
				actor, "organization.employee.private_profile_updated", self.object,
				after={"changed_fields": changed_sections},
			)
		return response

class EmployeeCreateView(EmployeeWriteMixin, CreateView):
	permission_required = "organization.add_employee"
	model = Employee
	form_class = EmployeeForm
	template_name = "organization/employee_form.html"
	success_url = reverse_lazy("organization:employee-list")


class EmployeeUpdateView(EmployeeWriteMixin, UpdateView):
	def get_form_kwargs(self):
		return {**super().get_form_kwargs(), "check_profile_revision": True}

	model = Employee
	form_class = EmployeeForm
	template_name = "organization/employee_form.html"
	success_url = reverse_lazy("organization:employee-list")

	def post(self, request, *args, **kwargs):
		with transaction.atomic():
			if request.POST.get("reporting_manager"):
				# Match Employee.lock_parents(): hierarchy before target, before User.
				_lock_reporting_hierarchy()
			return super().post(request, *args, **kwargs)

	def get_queryset(self):
		queryset = super().get_queryset()
		# Build and validate the form from the current locked state, not a stale
		# instance that could overwrite a concurrent deactivation or profile edit.
		return queryset.select_for_update() if self.request.method == "POST" else queryset


@login_required
@permission_required(MANAGE_EMPLOYEES, raise_exception=True)
def deactivate_employee(request, pk):
	if request.method != "POST":
		raise Http404
	with transaction.atomic():
		employee = get_object_or_404(Employee.objects.select_for_update(), pk=pk)
		if employee.user_id and employee.user_id == request.user.pk:
			raise PermissionDenied
		actor, user = _lock_employee_mutation_users(
			request.user, MANAGE_EMPLOYEES, target_id=employee.user_id, exclusive_target=True,
		)
		if employee.user_id and (user is None or not may_manage_linked_user(actor, user)):
			raise PermissionDenied
		if not employee.is_active:
			return HttpResponse("This employee is already inactive.", status=409)
		form = EmployeeDeactivateForm(request.POST)
		if not form.is_valid():
			return render(
				request,
				"organization/employee_detail.html",
				{"employee": employee, "form": form},
				status=400,
			)
		before = audit_snapshot(employee)
		employee.is_active = False
		employee.deactivation_reason = form.cleaned_data["reason"]
		employee.save()
		record_event(
			actor,
			"organization.employee.deactivated",
			employee,
			before=before,
			after=audit_snapshot(employee),
		)
	return redirect("organization:employee-detail", pk=employee.pk)


class DepartmentListView(LoginRequiredMixin, PermissionRequiredMixin, ListView):
	permission_required = "organization.view_department"
	model = Department
	template_name = "organization/reference_list.html"
	context_object_name = "items"
	extra_context = {"title": "Departments", "create_url": "organization:department-create"}


class JobRoleListView(LoginRequiredMixin, PermissionRequiredMixin, ListView):
	permission_required = "organization.view_jobrole"
	model = JobRole
	template_name = "organization/reference_list.html"
	context_object_name = "items"
	extra_context = {"title": "Job roles", "create_url": "organization:job-role-create"}


class ManageDepartmentMixin(ManageEmployeeMixin):
	permission_required = "organization.change_department"

	def get_context_data(self, **kwargs):
		context = super().get_context_data(**kwargs)
		if self.model is Department:
			context.update(reference_name="department", reference_list_url="organization:department-list")
		else:
			context.update(reference_name="job role", reference_list_url="organization:job-role-list")
		context["reference_edit"] = self.object is not None
		return context


class DepartmentCreateView(ManageDepartmentMixin, CreateView):
	permission_required = "organization.add_department"
	model = Department
	form_class = DepartmentForm
	template_name = "organization/reference_form.html"
	success_url = reverse_lazy("organization:department-list")


class DepartmentUpdateView(ManageDepartmentMixin, UpdateView):
	model = Department
	form_class = DepartmentForm
	template_name = "organization/reference_form.html"
	success_url = reverse_lazy("organization:department-list")


class JobRoleCreateView(ManageDepartmentMixin, CreateView):
	permission_required = "organization.add_jobrole"
	model = JobRole
	form_class = JobRoleForm
	template_name = "organization/reference_form.html"
	success_url = reverse_lazy("organization:job-role-list")


class JobRoleUpdateView(ManageDepartmentMixin, UpdateView):
	model = JobRole
	form_class = JobRoleForm
	template_name = "organization/reference_form.html"
	success_url = reverse_lazy("organization:job-role-list")


@login_required
@require_GET
@never_cache
def organization_chart(request):
	if not can_view_organization_chart(request.user):
		raise PermissionDenied

	departments = org_chart_department_options(request.user)
	selected_department_id = None
	raw_department = request.GET.get("department", "").strip()
	invalid_department = False
	if raw_department:
		try:
			selected_department_id = int(raw_department)
			if selected_department_id <= 0:
				raise ValueError
		except ValueError:
			invalid_department = True

	raw_include_inactive = request.GET.get("include_inactive", "").strip().lower()
	include_inactive = raw_include_inactive in {"1", "true", "on", "yes"} and can_view_inactive_chart_nodes(request.user)

	if invalid_department:
		chart = {
			"scope": org_chart_scope_kind(request.user),
			"include_inactive": include_inactive,
			"can_include_inactive": can_view_inactive_chart_nodes(request.user),
			"total_nodes": 0,
			"roots": [],
			"scope_label": "",
		}
	else:
		chart = build_organization_chart(
			request.user,
			department_id=selected_department_id,
			include_inactive=include_inactive,
		)

	return render(request, "organization/org_chart.html", {
		"chart": chart,
		"departments": departments,
		"selected_department_id": selected_department_id,
		"invalid_department": invalid_department,
	}, status=400 if invalid_department else 200)
