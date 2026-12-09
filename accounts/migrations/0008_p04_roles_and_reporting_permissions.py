from django.conf import settings
from django.db import migrations


TRAINING_ASSIGNMENT_PERMISSIONS = (
    ("view_company_aggregate_reports", "Can view company aggregate reports"),
    ("export_company_aggregate_reports", "Can export company aggregate summary"),
    ("view_operational_reports", "Can view operational dashboard and reports"),
    ("export_assignment_reports", "Can export assignment reports"),
)

ORGANIZATION_EMPLOYEE_PERMISSIONS = (
    ("view_employee", "Can view employee"),
    ("view_company_employee_directory", "Can view company-wide employee directory"),
    ("view_organization_chart", "Can view visual organization chart"),
)

ORGANIZATION_REFERENCE_PERMISSIONS = (
    ("department", "view_department", "Can view department"),
    ("jobrole", "view_jobrole", "Can view job role"),
)

GROUP_GRANTS = {
    "MD": (
        ("training", "view_company_aggregate_reports"),
        ("training", "export_company_aggregate_reports"),
        ("organization", "view_department"),
        ("organization", "view_jobrole"),
    ),
    "HR": (
        ("training", "view_company_aggregate_reports"),
        ("training", "export_company_aggregate_reports"),
        ("training", "view_operational_reports"),
        ("training", "export_assignment_reports"),
        ("organization", "view_organization_chart"),
        ("organization", "view_company_employee_directory"),
        ("organization", "view_employee"),
        ("organization", "view_department"),
        ("organization", "view_jobrole"),
    ),
    "Administrator": (
        ("training", "view_company_aggregate_reports"),
        ("training", "export_company_aggregate_reports"),
        ("training", "view_operational_reports"),
        ("training", "export_assignment_reports"),
        ("organization", "view_organization_chart"),
        ("organization", "view_company_employee_directory"),
    ),
    "Training Coordinator": (
        ("training", "view_company_aggregate_reports"),
        ("training", "export_company_aggregate_reports"),
        ("training", "view_operational_reports"),
        ("training", "export_assignment_reports"),
        ("organization", "view_organization_chart"),
        ("organization", "view_company_employee_directory"),
    ),
    "Manager": (
        ("training", "export_assignment_reports"),
        ("organization", "view_organization_chart"),
    ),
}


def grant_p04_roles_and_permissions(apps, schema_editor):
    alias = schema_editor.connection.alias
    ContentType = apps.get_model("contenttypes", "ContentType")
    Permission = apps.get_model("auth", "Permission")
    Group = apps.get_model("auth", "Group")

    assignment_ct, _ = ContentType.objects.using(alias).get_or_create(
        app_label="training", model="trainingassignment",
    )
    employee_ct, _ = ContentType.objects.using(alias).get_or_create(
        app_label="organization", model="employee",
    )

    perms = {}
    for codename, name in TRAINING_ASSIGNMENT_PERMISSIONS:
        perm, _ = Permission.objects.using(alias).get_or_create(
            content_type=assignment_ct, codename=codename, defaults={"name": name},
        )
        perms[("training", codename)] = perm
    for codename, name in ORGANIZATION_EMPLOYEE_PERMISSIONS:
        perm, _ = Permission.objects.using(alias).get_or_create(
            content_type=employee_ct, codename=codename, defaults={"name": name},
        )
        perms[("organization", codename)] = perm
    for model_name, codename, name in ORGANIZATION_REFERENCE_PERMISSIONS:
        ct, _ = ContentType.objects.using(alias).get_or_create(
            app_label="organization", model=model_name,
        )
        perm, _ = Permission.objects.using(alias).get_or_create(
            content_type=ct, codename=codename, defaults={"name": name},
        )
        perms[("organization", codename)] = perm

    for group_name, keys in GROUP_GRANTS.items():
        group, _ = Group.objects.using(alias).get_or_create(name=group_name)
        group.permissions.add(*(perms[key] for key in keys))


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("accounts", "0007_language_preference"),
        ("auth", "0002_alter_permission_name_max_length"),
        ("training", "0009_p04_reporting_permissions"),
        ("organization", "0005_p04_org_chart_directory_permissions"),
    ]

    operations = [
        migrations.RunPython(grant_p04_roles_and_permissions, migrations.RunPython.noop),
    ]
