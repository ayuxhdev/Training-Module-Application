from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("training", "0008_development_workflows"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="trainingassignment",
            options={
                "permissions": [
                    ("assign_team_trainingassignment", "Can assign training to reporting hierarchy"),
                    ("view_company_aggregate_reports", "Can view company aggregate reports"),
                    ("export_company_aggregate_reports", "Can export company aggregate summary"),
                    ("view_operational_reports", "Can view operational dashboard and reports"),
                    ("export_assignment_reports", "Can export assignment reports"),
                ],
            },
        ),
    ]
