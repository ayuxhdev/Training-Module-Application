# Generated from the A9.2 model definitions with Django 5.2.17.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('notifications', '0001_initial'),
        ('organization', '0004_development_workflows'),
        ('training', '0008_development_workflows'),
    ]

    operations = [
        migrations.AddField(
            model_name='notification',
            name='development_followup',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='notifications', to='organization.developmentfollowup'),
        ),
        migrations.AlterField(
            model_name='notification',
            name='assignment',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='notifications', to='training.trainingassignment'),
        ),
        migrations.AlterField(
            model_name='notification',
            name='event_type',
            field=models.CharField(choices=[('ASSIGNED', 'Training assigned'), ('APPROACHING', 'Deadline approaching'), ('OVERDUE', 'Training overdue'), ('COMPLETED', 'Training completed'), ('FOLLOW_UP', 'Development follow-up')], max_length=12),
        ),
        migrations.AddConstraint(
            model_name='notification',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('assignment__isnull', False), ('development_followup__isnull', True), ('event_type__in', ['ASSIGNED', 'APPROACHING', 'OVERDUE', 'COMPLETED'])), models.Q(('assignment__isnull', True), ('development_followup__isnull', False), ('event_type', 'FOLLOW_UP')), _connector='OR'), name='notification_valid_target'),
        ),
        migrations.RemoveConstraint(
            model_name='notification',
            name='notification_valid_event',
        ),
    ]
