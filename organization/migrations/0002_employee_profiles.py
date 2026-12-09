import django.core.validators
import django.db.models.deletion
import organization.models
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("organization", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="employee",
            name="designation",
            field=models.CharField(max_length=150, blank=True, default="", db_default=""),
        ),
        migrations.AddField(
            model_name="employee",
            name="date_of_birth",
            field=models.DateField(null=True, blank=True, validators=[organization.models.validate_birth_date]),
        ),
        migrations.AddField(
            model_name="employee",
            name="personal_email",
            field=models.EmailField(max_length=254, blank=True, default="", db_default=""),
        ),
        migrations.AddField(
            model_name="employee",
            name="personal_phone",
            field=models.CharField(max_length=40, blank=True, default="", db_default=""),
        ),
        migrations.AddField(
            model_name="employee",
            name="photo_key",
            field=models.CharField(max_length=255, blank=True, default="", db_default="", editable=False),
        ),
        migrations.AlterModelOptions(
            name="employee",
            options={"permissions": [
                ("view_employee_private_profile", "Can view private employee profile fields"),
                ("change_employee_private_profile", "Can change private employee profile fields"),
            ]},
        ),
        migrations.CreateModel(
            name="EmployeeQualification",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("kind", models.CharField(
                    max_length=12, choices=[("EDUCATION", "Education"), ("PROFESSIONAL", "Professional qualification")],
                )),
                ("title", models.CharField(max_length=150)),
                ("institution", models.CharField(max_length=150, blank=True)),
                ("year_awarded", models.PositiveSmallIntegerField(
                    null=True, blank=True,
                    validators=[
                        django.core.validators.MinValueValidator(1),
                        django.core.validators.MaxValueValidator(9999),
                        organization.models.validate_award_year,
                    ],
                )),
                ("employee", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name="qualifications", to="organization.employee",
                )),
            ],
            options={
                "ordering": ["kind", "-year_awarded", "pk"],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(kind__in=("EDUCATION", "PROFESSIONAL")),
                        name="employee_qualification_kind",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(year_awarded__isnull=True) | models.Q(year_awarded__range=(1, 9999)),
                        name="employee_qualification_year",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="EmployeeExperience",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("employer", models.CharField(max_length=150)),
                ("job_title", models.CharField(max_length=150)),
                ("started_on", models.DateField()),
                ("ended_on", models.DateField(null=True, blank=True)),
                ("description", models.TextField(blank=True)),
                ("employee", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name="experiences", to="organization.employee",
                )),
            ],
            options={
                "ordering": ["-started_on", "pk"],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(ended_on__isnull=True) | models.Q(ended_on__gte=models.F("started_on")),
                        name="employee_experience_date_order",
                    ),
                ],
            },
        ),
    ]
