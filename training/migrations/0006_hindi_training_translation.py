from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("training", "0005_revised_final_policy"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="TrainingVersionTranslation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("content", models.JSONField(blank=True, default=dict)),
                ("source_digest", models.CharField(max_length=64)),
                ("revision", models.PositiveIntegerField(default=1)),
                ("approved_at", models.DateTimeField(blank=True, null=True)),
                ("approved_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="approved_training_translations", to=settings.AUTH_USER_MODEL)),
                ("training_version", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="hindi_translation", to="training.trainingversion")),
            ],
            options={
                "permissions": [
                    ("change_training_translation", "Can author draft Hindi training translations"),
                    ("approve_training_translation", "Can approve draft Hindi training translations"),
                ],
                "constraints": [
                    models.CheckConstraint(condition=models.Q(revision__gte=1), name="translation_revision_positive"),
                    models.CheckConstraint(
                        condition=(models.Q(approved_by__isnull=True, approved_at__isnull=True) |
                                   models.Q(approved_by__isnull=False, approved_at__isnull=False)),
                        name="translation_approval_pair",
                    ),
                ],
            },
        ),
    ]
