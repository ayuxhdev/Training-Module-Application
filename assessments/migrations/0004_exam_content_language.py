from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("assessments", "0003_revised_examination"),
        ("training", "0006_hindi_training_translation"),
    ]
    operations = [
        migrations.AddField(
            model_name="assessmentattempt",
            name="content_language",
            field=models.CharField(choices=[("en", "English"), ("hi", "Hindi")], default="en", editable=False, max_length=2),
        ),
        migrations.AddConstraint(
            model_name="assessmentattempt",
            constraint=models.CheckConstraint(condition=models.Q(content_language__in=["en", "hi"]), name="attempt_language_supported"),
        ),
    ]
