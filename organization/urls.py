from django.urls import path

from . import performance_views

from .views import (
    DepartmentCreateView,
    DepartmentListView,
    DepartmentUpdateView,
    EmployeeCreateView,
    EmployeeDetailView,
    EmployeeListView,
    EmployeeUpdateView,
    JobRoleCreateView,
    JobRoleListView,
    JobRoleUpdateView,
    deactivate_employee,
    organization_chart,
)

app_name = "organization"

urlpatterns = [
    path("performance/evaluations/", performance_views.evaluation_list, name="performance-evaluations"),
    path("performance/evaluations/new/", performance_views.evaluation_create, name="performance-evaluation-create"),
    path("performance/evaluations/<int:pk>/", performance_views.evaluation_detail, name="performance-evaluation"),
    path("performance/training-needs/", performance_views.training_need_list, name="performance-needs"),
    path("performance/training-needs/<int:pk>/", performance_views.training_need_detail, name="performance-need"),
    path("performance/configuration/", performance_views.configuration_index, name="performance-configuration"),
    path("performance/configuration/<slug:section>/", performance_views.configuration_index,
         name="performance-configuration-section"),
    path("performance/configuration/<slug:section>/new/", performance_views.configuration_edit,
         name="performance-configuration-create"),
    path("performance/configuration/<slug:section>/<int:pk>/", performance_views.configuration_edit,
         name="performance-configuration-edit"),
    path("employees/", EmployeeListView.as_view(), name="employee-list"),
    path("org-chart/", organization_chart, name="org-chart"),
    path("employees/new/", EmployeeCreateView.as_view(), name="employee-create"),
    path("employees/<int:pk>/", EmployeeDetailView.as_view(), name="employee-detail"),
    path("employees/<int:pk>/edit/", EmployeeUpdateView.as_view(), name="employee-update"),
    path("employees/<int:pk>/deactivate/", deactivate_employee, name="employee-deactivate"),
    path("departments/", DepartmentListView.as_view(), name="department-list"),
    path("departments/new/", DepartmentCreateView.as_view(), name="department-create"),
    path("departments/<int:pk>/edit/", DepartmentUpdateView.as_view(), name="department-update"),
    path("job-roles/", JobRoleListView.as_view(), name="job-role-list"),
    path("job-roles/new/", JobRoleCreateView.as_view(), name="job-role-create"),
    path("job-roles/<int:pk>/edit/", JobRoleUpdateView.as_view(), name="job-role-update"),
]
