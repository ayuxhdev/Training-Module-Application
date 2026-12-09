from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("training", "0004_physical_training")]

    operations = [
        migrations.AddField(
            model_name="trainingversion",
            name="revised_final",
            field=models.BooleanField(default=False, editable=False),
        ),
    ]
