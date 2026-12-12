from config.model_utils import is_unsaved_model
from reports.queries import (
    can_view_company_aggregate_reports,
    can_view_departmental_summary,
    can_view_detailed_assignment_reports,
    can_view_hr_dashboard,
    can_view_md_dashboard,
    dashboard_mode,
    dashboard_role,
    is_manager_reporter,
)
from organization.models import Employee
from organization.org_chart import can_view_organization_chart
from training.permissions import can_assign_company_training


def _can_view_certificates(user):
    if is_unsaved_model(user):
        return False
    return bool(
        user.has_perm("certifications.view_certificate")
        or Employee.objects.filter(user=user, is_active=True).exists()
    )


def shell_navigation(request):
    user = getattr(request, "user", None)
    if (
        not user
        or not getattr(user, "is_authenticated", False)
        or getattr(user, "is_active", None) is False
        or is_unsaved_model(user)
    ):
        return {
            "shell_role": None,
            "shell_dashboard_mode": None,
            "shell_can_view_certificates": False,
            "shell_can_view_assignments": False,
            "shell_can_view_assignment_report": False,
            "shell_can_view_departmental_summary": False,
            "shell_can_view_md_dashboard": False,
            "shell_can_view_hr_dashboard": False,
            "shell_can_view_org_chart": False,
            "shell_is_employee_only": False,
            "shell_has_active_employee": False,
            "shell_can_view_personal_training": False,
        }
    role = dashboard_role(user)
    management_permissions = (
        "organization.view_employee",
        "organization.change_employee",
        "organization.view_organization_chart",
        "organization.view_department",
        "organization.view_jobrole",
        "organization.view_performanceevaluation",
        "organization.configure_performance",
        "organization.manage_development_plans",
        "organization.view_company_development",
        "training.view_training",
        "training.add_training",
        "training.change_training",
        "training.view_trainingversion",
        "training.manage_physical_sessions",
        "training.manage_trainer_directory",
        "training.record_physical_attendance",
        "training.record_practical_evaluation",
        "training.configure_practical_checklists",
        "training.configure_training_feedback",
        "training.review_training_feedback",
        "assessments.view_question",
        "assessments.evaluate_descriptive",
        "audit.view_auditlog",
        "certifications.manage_certificate_signatories",
    )
    has_management_permission = any(user.has_perm(permission) for permission in management_permissions)
    has_active_employee = False
    if hasattr(user, "pk"):
        has_active_employee = Employee.objects.filter(user=user, is_active=True).exists()
    is_employee_only = bool(has_active_employee and not has_management_permission)
    if not (hasattr(user, "is_active") and hasattr(user, "groups")):
        return {
            "shell_role": role,
            "shell_dashboard_mode": role,
            "shell_can_view_certificates": _can_view_certificates(user),
            "shell_can_view_assignments": False,
            "shell_can_view_assignment_report": False,
            "shell_can_view_departmental_summary": False,
            "shell_can_view_md_dashboard": False,
            "shell_can_view_hr_dashboard": False,
            "shell_can_view_org_chart": False,
            "shell_is_employee_only": is_employee_only,
            "shell_has_active_employee": has_active_employee,
            "shell_can_view_personal_training": False,
        }
    can_view_personal_training = has_active_employee and (
        can_assign_company_training(user)
        or user.groups.filter(name__in=["Manager", "Employee", "Trainer", "Supervisor"]).exists()
    )
    return {
        "shell_role": role,
        "shell_dashboard_mode": dashboard_mode(user),
        "shell_can_view_certificates": _can_view_certificates(user),
        # Viewing team assignments does not confer assignment-creation rights.
        "shell_can_view_assignments": (
            can_assign_company_training(user) or is_manager_reporter(user)
        ),
        "shell_can_view_assignment_report": can_view_detailed_assignment_reports(user),
        "shell_can_view_departmental_summary": can_view_departmental_summary(user),
        "shell_can_view_md_dashboard": can_view_md_dashboard(user),
        "shell_can_view_hr_dashboard": can_view_hr_dashboard(user),
        "shell_can_view_org_chart": can_view_organization_chart(user),
        "shell_is_employee_only": is_employee_only,
        "shell_has_active_employee": has_active_employee,
        "shell_can_view_personal_training": can_view_personal_training,
    }
