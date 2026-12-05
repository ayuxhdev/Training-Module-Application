from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    dependencies = [
        ("training", "0003_unified_builder_metadata"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name="trainingversion",
            name="delivery_type",
            field=models.CharField(
                choices=[
                    ("DIGITAL", "Digital (self-paced)"),
                    ("PHYSICAL", "Physical (instructor-led)"),
                    ("HYBRID", "Hybrid (blended)"),
                ],
                default="DIGITAL", max_length=10,
            ),
        ),
        migrations.AddField(
            model_name="trainingversion", name="attendance_required", field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="trainingversion", name="practical_evaluation_criteria",
            field=models.TextField(blank=True, default=""),
        ),
        migrations.AddField(
            model_name="trainingversion", name="practical_maximum_marks",
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=7, null=True,
                validators=[MinValueValidator(Decimal("0.01"))],
            ),
        ),
        migrations.AddField(
            model_name="trainingversion", name="practical_passing_marks",
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=7, null=True,
                validators=[MinValueValidator(Decimal("0.01"))],
            ),
        ),
        migrations.CreateModel(
            name="PhysicalTrainingSession",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("scheduled_at", models.DateTimeField()),
                ("location", models.CharField(max_length=200)),
                ("instructions", models.TextField(blank=True)),
                ("remarks", models.TextField(blank=True)),
                ("status", models.CharField(
                    choices=[("SCHEDULED", "Scheduled"), ("COMPLETED", "Completed"), ("CANCELLED", "Cancelled")],
                    default="SCHEDULED", max_length=12,
                )),
                ("trainer", models.ForeignKey(
                    on_delete=models.PROTECT, related_name="physical_training_sessions", to=settings.AUTH_USER_MODEL,
                )),
                ("training_version", models.ForeignKey(
                    on_delete=models.PROTECT, related_name="physical_sessions", to="training.trainingversion",
                )),
            ],
            options={
                "ordering": ["scheduled_at", "pk"],
                "permissions": [
                    ("manage_physical_sessions", "Can manage physical training sessions and participants"),
                    ("record_physical_attendance", "Can record physical training attendance"),
                    ("record_practical_evaluation", "Can record practical training evaluations"),
                ],
            },
        ),
        migrations.CreateModel(
            name="PhysicalTrainingParticipant",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("attendance", models.CharField(
                    choices=[("NOT_RECORDED", "Not recorded"), ("PRESENT", "Present"), ("ABSENT", "Absent")],
                    default="NOT_RECORDED", max_length=12,
                )),
                ("attendance_recorded_at", models.DateTimeField(blank=True, null=True)),
                ("attendance_by", models.ForeignKey(
                    blank=True, null=True, on_delete=models.PROTECT,
                    related_name="recorded_physical_attendance", to=settings.AUTH_USER_MODEL,
                )),
                ("assignment", models.ForeignKey(
                    on_delete=models.PROTECT, related_name="physical_participations", to="training.trainingassignment",
                )),
                ("session", models.ForeignKey(
                    on_delete=models.PROTECT, related_name="participants", to="training.physicaltrainingsession",
                )),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(fields=("session", "assignment"), name="unique_physical_session_assignment"),
                    models.CheckConstraint(condition=(
                        Q(attendance="NOT_RECORDED", attendance_by__isnull=True, attendance_recorded_at__isnull=True)
                        | Q(
                            attendance__in=["PRESENT", "ABSENT"], attendance_by__isnull=False,
                            attendance_recorded_at__isnull=False,
                        )
                    ), name="physical_attendance_evidence"),
                ],
            },
        ),
        migrations.CreateModel(
            name="PracticalEvaluation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("status", models.CharField(
                    choices=[("PENDING", "Pending"), ("FINALIZED", "Finalized")], default="PENDING", max_length=10,
                )),
                ("marks_obtained", models.DecimalField(
                    blank=True, decimal_places=2, max_digits=7, null=True, validators=[MinValueValidator(0)],
                )),
                ("remarks", models.TextField(blank=True)),
                ("evaluated_at", models.DateTimeField()),
                ("evaluator", models.ForeignKey(
                    on_delete=models.PROTECT, related_name="physical_practical_evaluations",
                    to=settings.AUTH_USER_MODEL,
                )),
                ("participant", models.OneToOneField(
                    on_delete=models.PROTECT, related_name="practical_evaluation",
                    to="training.physicaltrainingparticipant",
                )),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=Q(marks_obtained__isnull=True) | Q(marks_obtained__gte=0),
                        name="practical_marks_nonnegative",
                    ),
                    models.CheckConstraint(
                        condition=Q(status="PENDING") | Q(status="FINALIZED", marks_obtained__isnull=False),
                        name="practical_final_marks_required",
                    ),
                ],
            },
        ),
    ]
