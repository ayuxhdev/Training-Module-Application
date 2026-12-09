import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("certifications", "0002_certificate_permissions"),
        ("training", "0004_physical_training"),
    ]

    operations = [
        migrations.AlterField(
            model_name="certificate",
            name="qualifying_final_attempt",
            field=models.OneToOneField(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="certificate", to="assessments.assessmentattempt",
            ),
        ),
        migrations.AddField(
            model_name="certificate",
            name="qualifying_physical_participation",
            field=models.OneToOneField(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="certificate", to="training.physicaltrainingparticipant",
            ),
        ),
        migrations.AddConstraint(
            model_name="certificate",
            constraint=models.CheckConstraint(
                condition=models.Q(qualifying_final_attempt__isnull=False) |
                models.Q(qualifying_physical_participation__isnull=False),
                name="certificate_has_qualification",
            ),
        ),
    ]
