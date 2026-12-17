"""Mobile discovery only; business endpoints still enforce their own permissions/scope."""

from config.model_utils import is_unsaved_model
from organization.org_chart import can_view_organization_chart
from reports.queries import (
    can_export_assignment_reports,
    can_export_company_aggregate_reports,
    can_export_departmental_summary,
    can_view_company_aggregate_reports,
    can_view_detailed_assignment_reports,
    can_view_md_dashboard,
    can_view_operational_reports,
)
from training.permissions import can_assign_team_training


# Workflows with native Android UI and scoped API support.
WORKFLOW_PERMISSIONS = {
    "performance_reviews": ("organization.view_performanceevaluation",),
    "training_builder": (
        "training.view_trainingversion", "training.configure_practical_checklists", "training.configure_training_feedback",
        "training.change_training_translation", "training.approve_training_translation",
    ),
    "physical_sessions": (
        "training.manage_physical_sessions", "training.record_physical_attendance", "training.record_practical_evaluation",
    ),
    "schedule_physical_sessions": ("training.manage_physical_sessions",),
    "record_physical_attendance": ("training.record_physical_attendance",),
    "exam_reviews": ("assessments.evaluate_descriptive",),
    "training_calendar": (
        "training.view_company_training_calendar",
        "training.record_physical_attendance",
        "training.record_practical_evaluation",
    ),
    "practical_evaluations": ("training.record_practical_evaluation",),
    "feedback_review": ("training.review_training_feedback",),
    "competency_development": ("organization.view_competency_development",),
    "competency_configuration": ("organization.configure_performance",),
    "training_observations": ("organization.view_competency_development",),
    "development_plans": (
        "organization.manage_development_plans", "organization.review_development_plans",
    ),
    "manage_development_plans": ("organization.manage_development_plans",),
    "review_development_plans": ("organization.review_development_plans",),
    "training_requests": (
        "organization.nominate_training", "organization.review_training_requests",
    ),
    "learning_paths": ("organization.enroll_learning_paths", "organization.configure_learning_paths"),
    "configure_learning_paths": ("organization.configure_learning_paths",),
    "enroll_learning_paths": ("organization.enroll_learning_paths",),
    "development_followups": (
        "organization.view_competency_development", "organization.manage_development_followups",
        "organization.review_development_followups",
    ),
    "manage_development_followups": ("organization.manage_development_followups",),
    "review_development_followups": ("organization.review_development_followups",),
}


# Deliberately exclude framework User/Group/token administration.
PORTAL_PERMISSIONS = tuple(
    f"{app}.{action}_{model}"
    for app, models in (
        ("organization", ("employee", "department", "jobrole")),
        ("training", ("training", "trainingversion", "module", "lesson", "roletrainingrequirement")),
        ("assessments", ("question", "questionrevision", "questionoption", "assessment", "assessmentquestion")),
    )
    for model in models
    for action in ("view", "add", "change")
) + (
    "training.add_trainingassignment",
    "training.view_company_aggregate_reports",
    "training.export_company_aggregate_reports",
    "training.view_operational_reports",
    "training.export_assignment_reports",
    "organization.view_company_employee_directory",
    "organization.view_organization_chart",
    "certifications.view_certificate",
    "certifications.change_certificate",
    "audit.view_auditlog",
)

REFERENCE_PERMISSIONS = {
    "organization.view_employee",
    "organization.view_department",
    "organization.view_jobrole",
    "training.export_assignment_reports",
    "organization.view_organization_chart",
}


def can_manage_employee_login(user):
    return getattr(user, "is_superuser", False) and all(
        user.has_perm(permission) for permission in ("auth.add_user", "auth.change_user")
    )


def mobile_capabilities(user):
    if not user or not user.is_authenticated or not user.is_active or is_unsaved_model(user):
        return []
    employee = getattr(user, "employee", None)
    # An inactive linked Employee must not regain access through management grants.
    if employee is not None and not employee.is_active:
        return []
    capabilities = {permission for permission in PORTAL_PERMISSIONS if user.has_perm(permission)}
    for capability, permissions in WORKFLOW_PERMISSIONS.items():
        if any(user.has_perm(permission) for permission in permissions):
            capabilities.add(capability)
    if employee is None and not (
        user.has_perm("organization.change_employee")
        or user.has_perm("organization.view_company_employee_directory")
    ):
        capabilities.discard("organization.view_employee")
    if capabilities - REFERENCE_PERMISSIONS:
        capabilities.add("management_workspace")
    if user.has_perm("organization.view_employee_private_profile") and user.has_perm(
        "organization.change_employee_private_profile"
    ) and any(user.has_perm(permission) for permission in ("organization.add_employee", "organization.change_employee")):
        capabilities.add("edit_employee_private_profile")
    if all(user.has_perm(permission) for permission in (
        "organization.evaluate_employees",
        "organization.view_performanceevaluation",
        "organization.view_competency_development",
    )):
        capabilities.add("record_training_observations")
    if can_manage_employee_login(user):
        capabilities.add("manage_employee_login")
    if employee is not None:
        capabilities.add("personal_learning")
        capabilities.update({
            "training_calendar", "competency_development", "training_observations",
            "development_plans", "training_requests", "learning_paths",
            "development_followups", "training_feedback",
        })
        # Match the existing portal hierarchy gate; this grants no management mutation.
        if user.groups.filter(name="Manager").exists():
            capabilities.add("team_workspace")
    # This team-only capability must not confer generic management/company access.
    if can_assign_team_training(user):
        capabilities.add("team_assignment")
    if can_view_md_dashboard(user):
        capabilities.add("company_aggregate_dashboard")
    if can_view_company_aggregate_reports(user):
        capabilities.add("departmental_summary")
    if can_view_operational_reports(user):
        capabilities.add("hr_operational_dashboard")
        capabilities.add("company_dashboard")
        capabilities.add("assignment_report")
    elif "team_workspace" in capabilities and can_view_detailed_assignment_reports(user):
        capabilities.add("assignment_report")
        capabilities.add("departmental_summary")
    if can_export_assignment_reports(user):
        capabilities.add("assignment_report_export")
    if can_export_company_aggregate_reports(user) or can_export_departmental_summary(user):
        capabilities.add("department_summary_export")
    if can_view_organization_chart(user):
        capabilities.add("organization_chart")
    return sorted(capabilities)


def can_use_mobile(user):
    return bool(set(mobile_capabilities(user)) & {
        "personal_learning", "management_workspace", "team_workspace",
    })
