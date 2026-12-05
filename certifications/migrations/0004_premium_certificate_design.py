from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def initialize_configuration(apps, schema_editor):
    apps.get_model("certifications", "CertificateConfiguration").objects.using(
        schema_editor.connection.alias,
    ).get_or_create(pk=1)


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("certifications", "0003_physical_qualification"),
        ("training", "0007_premium_certificate_policy"),
    ]

    operations = [
        migrations.CreateModel(
            name="CertificateDesign",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("layout_key", models.CharField(default="md-completion-v1", editable=False, max_length=24)),
                ("signatory_name", models.CharField(max_length=150)),
                ("signature_png", models.BinaryField(max_length=524288)),
                ("signature_sha256", models.CharField(editable=False, max_length=64)),
                ("company_logo_png", models.BinaryField(max_length=524288)),
                ("regular_font", models.BinaryField(max_length=524288)),
                ("bold_font", models.BinaryField(max_length=524288)),
                ("created_by", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name="certificate_designs",
                    to=settings.AUTH_USER_MODEL,
                )),
            ],
            options={
                "permissions": [
                    ("manage_certificate_signatories", "Can upload and manage certificate signature revisions"),
                    ("activate_certificate_design", "Can activate a certificate design"),
                ],
            },
        ),
        migrations.CreateModel(
            name="CertificateConfiguration",
            fields=[
                ("id", models.PositiveSmallIntegerField(default=1, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("active_design", models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                    related_name="active_configurations", to="certifications.certificatedesign",
                )),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(condition=models.Q(id=1), name="certificate_configuration_singleton"),
                ],
            },
        ),
        migrations.RunPython(initialize_configuration, migrations.RunPython.noop),
        migrations.AddField(
            model_name="certificate",
            name="design",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="certificates", to="certifications.certificatedesign",
            ),
        ),
        migrations.AddField(
            model_name="certificate",
            name="completed_on_snapshot",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="certificate",
            name="training_title_hi_snapshot",
            field=models.CharField(blank=True, max_length=200),
        ),
        migrations.AddConstraint(
            model_name="certificate",
            constraint=models.CheckConstraint(
                condition=models.Q(design__isnull=True, completed_on_snapshot__isnull=True, training_title_hi_snapshot="")
                | models.Q(design__isnull=False, completed_on_snapshot__isnull=False, document_file=""),
                name="certificate_design_snapshot_fields",
            ),
        ),
    ]
