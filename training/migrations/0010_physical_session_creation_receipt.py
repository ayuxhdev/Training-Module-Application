import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("training", "0009_p04_reporting_permissions"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [migrations.CreateModel(
        name="PhysicalSessionCreationReceipt",
        fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("request_id", models.UUIDField()),
            ("fingerprint", models.CharField(max_length=64)),
            ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
            ("session", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, to="training.physicaltrainingsession")),
        ],
        options={"default_permissions": (), "constraints": [
            models.UniqueConstraint(fields=("actor", "request_id"), name="physical_create_actor_request"),
        ]},
    )]
