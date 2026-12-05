# Generated from the A9.2 model definitions with Django 5.2.17.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('organization', '0003_performance_tni'),
        ('training', '0007_premium_certificate_policy'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='evaluationcompetency',
            name='scale_id_snapshot',
            field=models.PositiveBigIntegerField(editable=False, null=True),
        ),
        migrations.CreateModel(
            name='DevelopmentPlan',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('period_start', models.DateField()),
                ('period_end', models.DateField()),
                ('title', models.CharField(max_length=160)),
                ('objectives', models.TextField(max_length=4000)),
                ('review_notes', models.TextField(blank=True, max_length=4000)),
                ('status', models.CharField(choices=[('DRAFT', 'Draft'), ('REVIEW', 'In review'), ('APPROVED', 'Approved'), ('ACTIVE', 'Active'), ('COMPLETED', 'Completed'), ('CANCELLED', 'Cancelled')], default='DRAFT', max_length=10)),
                ('employee', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='development_plans', to='organization.employee')),
                ('owner', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='owned_development_plans', to=settings.AUTH_USER_MODEL)),
                ('reviewer', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='reviewed_development_plans', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ['-period_end', '-pk'],
                'permissions': [('view_company_development', 'Can access company employee development records'), ('manage_development_plans', 'Can manage development plans'), ('review_development_plans', 'Can review and decide development plans')],
            },
        ),
        migrations.CreateModel(
            name='DevelopmentMilestone',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('title', models.CharField(max_length=160)),
                ('activity', models.TextField(max_length=4000)),
                ('target_date', models.DateField()),
                ('status', models.CharField(choices=[('PLANNED', 'Planned'), ('IN_PROGRESS', 'In progress'), ('COMPLETED', 'Completed')], default='PLANNED', max_length=12)),
                ('progress_notes', models.TextField(blank=True, max_length=4000)),
                ('assignment', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to='training.trainingassignment')),
                ('competency', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to='organization.competency')),
                ('training', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to='training.training')),
                ('training_need', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to='organization.trainingneed')),
                ('plan', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='milestones', to='organization.developmentplan')),
            ],
            options={
                'ordering': ['target_date', 'pk'],
            },
        ),
        migrations.CreateModel(
            name='LearningPath',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('title', models.CharField(max_length=160)),
                ('description', models.TextField(blank=True, max_length=4000)),
                ('title_hi', models.CharField(blank=True, max_length=160)),
                ('description_hi', models.TextField(blank=True, max_length=4000)),
                ('status', models.CharField(choices=[('DRAFT', 'Draft'), ('PUBLISHED', 'Published'), ('RETIRED', 'Retired')], default='DRAFT', max_length=10)),
                ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('eligible_role', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to='organization.jobrole')),
                ('previous_revision', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='next_revision', to='organization.learningpath')),
            ],
            options={
                'ordering': ['title', 'pk'],
                'permissions': [('configure_learning_paths', 'Can make and publish learning paths and prerequisites'), ('enroll_learning_paths', 'Can enroll eligible employees in learning paths')],
            },
        ),
        migrations.CreateModel(
            name='LearningPathEnrollment',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('employee', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='learning_path_enrollments', to='organization.employee')),
                ('enrolled_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('path', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='enrollments', to='organization.learningpath')),
                ('role_at_enrollment', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='organization.jobrole')),
            ],
            options={
                'ordering': ['-created_at', '-pk'],
            },
        ),
        migrations.CreateModel(
            name='LearningPathStep',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('position', models.PositiveIntegerField()),
                ('is_required', models.BooleanField(default=True)),
                ('path', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='steps', to='organization.learningpath')),
                ('training_version', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='training.trainingversion')),
            ],
            options={
                'ordering': ['position', 'pk'],
            },
        ),
        migrations.CreateModel(
            name='TrainingCompetencyObservation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('phase', models.CharField(choices=[('BASELINE', 'Baseline'), ('POST', 'After training')], max_length=8)),
                ('evaluated_on', models.DateField()),
                ('observed_value', models.PositiveSmallIntegerField()),
                ('observations', models.TextField(blank=True, max_length=4000)),
                ('scale_name_snapshot', models.CharField(max_length=120)),
                ('competency_name_snapshot', models.CharField(max_length=120)),
                ('rating_options', models.JSONField()),
                ('expected_value', models.PositiveSmallIntegerField()),
                ('expected_label', models.CharField(max_length=120)),
                ('revision', models.PositiveIntegerField(default=1)),
                ('assignment', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='training.trainingassignment')),
                ('competency', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='organization.competency')),
                ('corrects', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='correction', to='organization.trainingcompetencyobservation')),
                ('evaluator', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('scale', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='organization.ratingscale')),
            ],
            options={
                'ordering': ['-evaluated_on', '-pk'],
                'permissions': [('view_competency_development', 'Can view scoped competency development'), ('view_company_competency_development', 'Can view company-wide competency development')],
            },
        ),
        migrations.CreateModel(
            name='TrainingPrerequisite',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('is_active', models.BooleanField(default=True)),
                ('configured_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('required_training', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='unlocks_training_links', to='training.training')),
                ('training', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='prerequisite_links', to='training.training')),
            ],
            options={
                'ordering': ['training_id', 'required_training_id'],
            },
        ),
        migrations.CreateModel(
            name='TrainingRequest',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('requested_title', models.CharField(blank=True, max_length=160)),
                ('justification', models.TextField(max_length=4000)),
                ('status', models.CharField(choices=[('PENDING', 'Pending review'), ('WAITING', 'Awaiting a training course'), ('APPROVED', 'Approved'), ('REJECTED', 'Rejected')], default='PENDING', max_length=10)),
                ('reviewed_at', models.DateTimeField(blank=True, null=True)),
                ('reason', models.TextField(blank=True, max_length=4000)),
                ('open_key', models.CharField(blank=True, editable=False, max_length=64, null=True)),
                ('assignment', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to='training.trainingassignment')),
                ('competency', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to='organization.competency')),
                ('employee', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='training_requests', to='organization.employee')),
                ('milestone', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to='organization.developmentmilestone')),
                ('requested_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='submitted_training_requests', to=settings.AUTH_USER_MODEL)),
                ('reviewer', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='decided_training_requests', to=settings.AUTH_USER_MODEL)),
                ('training', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to='training.training')),
            ],
            options={
                'ordering': ['-created_at', '-pk'],
                'permissions': [('nominate_training', 'Can nominate employees for training'), ('review_training_requests', 'Can approve or reject training requests')],
            },
        ),
        migrations.CreateModel(
            name='DevelopmentFollowUp',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('title', models.CharField(max_length=160)),
                ('objective', models.TextField(max_length=4000)),
                ('scheduled_for', models.DateField()),
                ('interval_days', models.PositiveSmallIntegerField(blank=True, null=True)),
                ('status', models.CharField(choices=[('PENDING', 'Pending'), ('COMPLETED', 'Completed'), ('CANCELLED', 'Cancelled')], default='PENDING', max_length=9)),
                ('observations', models.TextField(blank=True, max_length=4000)),
                ('recommendation', models.TextField(blank=True, max_length=4000)),
                ('resolved_at', models.DateTimeField(blank=True, null=True)),
                ('assignment', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to='training.trainingassignment')),
                ('competency', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to='organization.competency')),
                ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('employee', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='organization.employee')),
                ('resolved_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('reviewer', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ['scheduled_for', 'pk'],
                'permissions': [('manage_development_followups', 'Can plan and cancel employee development follow-ups'), ('review_development_followups', 'Can complete assigned development follow-ups')],
                'constraints': [models.CheckConstraint(condition=models.Q(models.Q(('resolved_at__isnull', True), ('resolved_by__isnull', True), ('status', 'PENDING')), models.Q(('resolved_at__isnull', False), ('resolved_by__isnull', False), ('status__in', ['COMPLETED', 'CANCELLED'])), _connector='OR'), name='development_followup_resolution')],
            },
        ),
        migrations.AddConstraint(
            model_name='developmentplan',
            constraint=models.CheckConstraint(condition=models.Q(('period_end__gte', models.F('period_start'))), name='dev_plan_period_order'),
        ),
        migrations.AddConstraint(
            model_name='developmentplan',
            constraint=models.CheckConstraint(condition=models.Q(('owner', models.F('reviewer')), _negated=True), name='dev_plan_distinct_reviewer'),
        ),
        migrations.AddConstraint(
            model_name='learningpathenrollment',
            constraint=models.UniqueConstraint(fields=('employee', 'path'), name='dev_unique_path_enrollment'),
        ),
        migrations.AddConstraint(
            model_name='learningpathstep',
            constraint=models.UniqueConstraint(fields=('path', 'position'), name='dev_path_position_unique'),
        ),
        migrations.AddConstraint(
            model_name='learningpathstep',
            constraint=models.UniqueConstraint(fields=('path', 'training_version'), name='dev_path_version_unique'),
        ),
        migrations.AddConstraint(
            model_name='learningpathstep',
            constraint=models.CheckConstraint(condition=models.Q(('position__gt', 0)), name='dev_path_positive_position'),
        ),
        migrations.AddConstraint(
            model_name='trainingcompetencyobservation',
            constraint=models.UniqueConstraint(fields=('assignment', 'competency', 'phase', 'revision'), name='competency_evidence_revision'),
        ),
        migrations.AddConstraint(
            model_name='trainingcompetencyobservation',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('corrects__isnull', True), ('revision', 1)), models.Q(('corrects__isnull', False), ('revision__gt', 1)), _connector='OR'), name='competency_evidence_revision_link'),
        ),
        migrations.AddConstraint(
            model_name='trainingprerequisite',
            constraint=models.UniqueConstraint(fields=('training', 'required_training'), name='dev_training_requirement_key'),
        ),
        migrations.AddConstraint(
            model_name='trainingprerequisite',
            constraint=models.CheckConstraint(condition=models.Q(('training', models.F('required_training')), _negated=True), name='dev_training_no_self_prereq'),
        ),
        migrations.AddConstraint(
            model_name='trainingrequest',
            constraint=models.UniqueConstraint(fields=('employee', 'open_key'), name='dev_unique_active_request'),
        ),
        migrations.AddConstraint(
            model_name='trainingrequest',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('open_key__isnull', False), ('status__in', ['PENDING', 'WAITING'])), models.Q(('open_key__isnull', True), ('status__in', ['APPROVED', 'REJECTED'])), _connector='OR'), name='dev_request_status_key'),
        ),
        migrations.AddConstraint(
            model_name='trainingrequest',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('assignment__isnull', False), ('status', 'APPROVED')), models.Q(models.Q(('status', 'APPROVED'), _negated=True), ('assignment__isnull', True)), _connector='OR'), name='dev_request_assignment'),
        ),
    ]
