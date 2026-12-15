from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("organization", "0005_p04_org_chart_directory_permissions"),
    ]

    operations = [
        migrations.AddField(
            model_name="performanceevaluation",
            name="draft_revision",
            field=models.PositiveIntegerField(default=1),
        ),
    ]
