from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("organization", "0001_initial"),
        ("training", "0002_trainingassignment_team_permission"),
    ]

    operations = [
        migrations.AddField(
            model_name="training",
            name="category",
            field=models.CharField(blank=True, default="", max_length=120),
        ),
        migrations.AddField(
            model_name="training",
            name="target_job_roles",
            field=models.ManyToManyField(
                blank=True,
                related_name="targeted_trainings",
                to="organization.jobrole",
            ),
        ),
        migrations.AddField(
            model_name="trainingversion",
            name="delivery_type",
            field=models.CharField(
                choices=[
                    ("DIGITAL", "Digital (self-paced)"),
                    ("PHYSICAL", "Physical (instructor-led — Phase A6)"),
                    ("HYBRID", "Hybrid (blended — Phase A6)"),
                ],
                default="DIGITAL",
                max_length=10,
            ),
        ),
        migrations.AddField(
            model_name="trainingversion",
            name="physical_delivery_notes",
            field=models.TextField(blank=True, default=""),
        ),
    ]
