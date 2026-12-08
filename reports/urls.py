from django.urls import path

from . import views


app_name = "reports"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("dashboards/md/", views.md_dashboard, name="md-dashboard"),
    path("dashboards/hr/", views.hr_dashboard, name="hr-dashboard"),
    path("reports/departments/export/", views.department_summary_export, name="department-summary-export"),
    path("reports/departments/", views.department_summary, name="department-summary"),
    path("reports/assignments/export/", views.assignment_report_export, name="assignment-report-export"),
    path("reports/assignments/", views.assignment_report, name="assignment-report"),
]
