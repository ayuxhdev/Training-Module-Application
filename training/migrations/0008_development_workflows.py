# Generated from the A9.2 model definitions with Django 5.2.17.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('organization', '0004_development_workflows'),
        ('training', '0007_premium_certificate_policy'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='physicaltrainingsession',
            name='ends_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='practicalevaluation',
            name='checklist_answers',
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name='practicalevaluation',
            name='checklist_passed',
            field=models.BooleanField(blank=True, editable=False, null=True),
        ),
        migrations.CreateModel(
            name='TrainerProfile',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('specializations', models.CharField(blank=True, max_length=250, verbose_name='Specializations')),
                ('availability', models.CharField(blank=True, max_length=300, verbose_name='Availability')),
                ('is_listed', models.BooleanField(default=True, verbose_name='List in trainer directory')),
                ('competencies', models.ManyToManyField(blank=True, to='organization.competency', verbose_name='Competencies')),
                ('employee', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='trainer_profile', to='organization.employee')),
            ],
            options={
                'permissions': [('manage_trainer_directory', 'Can manage internal trainer directory profiles'), ('view_company_trainer_directory', 'Can view company-wide internal trainer directory'), ('view_company_training_calendar', 'Can view the company-wide training calendar')],
            },
        ),
        migrations.CreateModel(
            name='TrainingFeedbackSubmission',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('answers', models.JSONField()),
                ('assignment', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='feedback', to='training.trainingassignment')),
                ('submitted_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='submitted_training_feedback', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ('-created_at', '-pk'),
                'permissions': [('review_training_feedback', 'Can review training feedback within reporting scope'), ('view_company_training_feedback', 'Can review company-wide training feedback')],
            },
        ),
        migrations.CreateModel(
            name='PracticalChecklistCriterion',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('position', models.PositiveSmallIntegerField(verbose_name='Position')),
                ('prompt', models.CharField(max_length=250, verbose_name='Prompt')),
                ('prompt_hi', models.CharField(blank=True, max_length=250, verbose_name='Hindi prompt')),
                ('required', models.BooleanField(default=False, verbose_name='Required response')),
                ('kind', models.CharField(choices=[('COMPLETION', 'Completed or not completed'), ('RATING', 'Configured rating'), ('OBSERVATION', 'Evaluator observation')], max_length=11, verbose_name='Response type')),
                ('maximum_rating', models.PositiveSmallIntegerField(blank=True, null=True, verbose_name='Maximum rating')),
                ('minimum_rating', models.PositiveSmallIntegerField(blank=True, null=True, verbose_name='Minimum qualifying rating')),
                ('training_version', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='practical_checklist', to='training.trainingversion')),
            ],
            options={
                'ordering': ('position', 'pk'),
                'permissions': [('configure_practical_checklists', 'Can configure draft version practical checklists')],
                'abstract': False,
                'constraints': [models.UniqueConstraint(fields=('training_version', 'position'), name='practical_checklist_position')],
            },
        ),
        migrations.CreateModel(
            name='TrainingFeedbackQuestion',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('position', models.PositiveSmallIntegerField(verbose_name='Position')),
                ('prompt', models.CharField(max_length=250, verbose_name='Prompt')),
                ('prompt_hi', models.CharField(blank=True, max_length=250, verbose_name='Hindi prompt')),
                ('required', models.BooleanField(default=False, verbose_name='Required response')),
                ('kind', models.CharField(choices=[('RATING', 'Rating'), ('OBSERVATION', 'Written response')], max_length=11, verbose_name='Response type')),
                ('maximum_rating', models.PositiveSmallIntegerField(blank=True, null=True, verbose_name='Maximum rating')),
                ('training_version', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='feedback_questions', to='training.trainingversion')),
            ],
            options={
                'ordering': ('position', 'pk'),
                'permissions': [('configure_training_feedback', 'Can configure draft version feedback questions')],
                'abstract': False,
                'constraints': [models.UniqueConstraint(fields=('training_version', 'position'), name='training_feedback_question_position')],
            },
        ),
    ]
