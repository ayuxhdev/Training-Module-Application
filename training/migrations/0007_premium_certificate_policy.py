from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("training", "0006_hindi_training_translation")]

    operations = [
        migrations.AddField(
            model_name="trainingversion",
            name="uses_premium_certificate",
            field=models.BooleanField(default=False, editable=False),
        ),
    ]
