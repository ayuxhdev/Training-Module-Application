from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("assessments", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="assessment",
            name="shuffle_options",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="assessment",
            name="shuffle_questions",
            field=models.BooleanField(default=False),
        ),
        migrations.AlterField(
            model_name="questionrevision",
            name="question_type",
            field=models.CharField(
                choices=[
                    ("SINGLE_CHOICE", "Single choice"),
                    ("TRUE_FALSE", "True or false"),
                    ("BEHAVIORAL", "Behavioral observation (Phase A7)"),
                    ("DESCRIPTIVE", "Descriptive response (Phase A7)"),
                ],
                default="SINGLE_CHOICE",
                max_length=13,
            ),
        ),
    ]
