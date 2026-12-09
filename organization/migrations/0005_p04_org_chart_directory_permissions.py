from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("organization", "0004_development_workflows"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="employee",
            options={
                "permissions": [
                    ("view_employee_private_profile", "Can view private employee profile fields"),
                    ("change_employee_private_profile", "Can change private employee profile fields"),
                    ("view_company_employee_directory", "Can view company-wide employee directory"),
                    ("view_organization_chart", "Can view visual organization chart"),
                ],
            },
        ),
    ]
