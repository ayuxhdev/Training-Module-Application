from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0006_login_attempt_bucket"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="LanguagePreference",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("language", models.CharField(choices=[("en", "English"), ("hi", "Hindi")], default="en", max_length=2)),
                ("user", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="language_preference", to=settings.AUTH_USER_MODEL)),
            ],
            options={"constraints": [
                models.CheckConstraint(condition=models.Q(language__in=["en", "hi"]), name="account_language_supported"),
            ]},
        ),
    ]
