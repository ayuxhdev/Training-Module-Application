from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("training", "0010_physical_session_creation_receipt")]

    operations = [
        migrations.CreateModel(
            name="VideoAssetDuration",
            fields=[
                ("checksum", models.CharField(max_length=64, primary_key=True, serialize=False)),
                ("duration_ms", models.PositiveBigIntegerField()),
            ],
            options={
                "default_permissions": (),
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(duration_ms__gt=0), name="video_asset_duration_positive",
                    ),
                ],
            },
        ),
    ]
