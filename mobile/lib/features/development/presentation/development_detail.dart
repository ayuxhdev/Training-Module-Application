import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/development/data/development_repository.dart';
import 'package:training_app/features/management/presentation/screens/management_records_screen.dart';

import 'development_formatting.dart';
import 'development_forms.dart';
import 'observation_author_form.dart';
import 'plan_management_views.dart';

class DevelopmentDetail extends ConsumerWidget {
  const DevelopmentDetail({required this.section, required this.id, super.key});

  final String section;
  final int id;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final path = switch (section) {
      'requests' => 'requests/$id/review',
      'feedback-assignments' => 'feedback/$id',
      'practical-participants' => 'practical/$id',
      _ => '$section/$id',
    };
    final provider = developmentDataProvider(developmentQuery(path));
    return ref
        .watch(provider)
        .when(
          loading: developmentLoading,
          error: (error, _) => developmentError(
            context,
            error,
            onRetry: () => ref.invalidate(provider),
          ),
          data: (record) {
            final Widget? form;
            switch (section) {
              case 'requests':
                form = record['may_review'] == true
                    ? RequestReviewForm(path: path, record: record)
                    : null;
              case 'follow-ups':
                form =
                    record['may_complete'] == true ||
                        record['may_cancel'] == true
                    ? FollowupForm(path: path, record: record)
                    : null;
              case 'feedback-assignments':
                form = record['submitted'] == true
                    ? const LocalizedText('Your feedback has been submitted.')
                    : DeliveryResponseForm(
                        path: path,
                        record: record,
                        practical: false,
                      );
              case 'practical-participants':
                form = record['status'] == 'FINALIZED'
                    ? const LocalizedText('Practical evaluation finalized.')
                    : DeliveryResponseForm(
                        path: path,
                        record: record,
                        practical: true,
                      );
              case 'plans':
                form = PlanDetailManager(plan: record, provider: provider);
              case 'observations':
                final observation = record['observation'];
                form = observation is Map && observation['may_correct'] == true
                    ? Align(
                        alignment: AlignmentDirectional.centerStart,
                        child: FilledButton.icon(
                          onPressed: () async {
                            final saved = await showObservationFormDialog(
                              context,
                              correction: Map<String, dynamic>.from(
                                observation,
                              ),
                            );
                            if (saved == true && context.mounted) {
                              ref.invalidate(provider);
                              ref.invalidate(developmentDataProvider);
                            }
                          },
                          icon: const Icon(Icons.edit_outlined),
                          label: const LocalizedText('Correct observation'),
                        ),
                      )
                    : null;
              default:
                form = null;
            }
            return ListView(
              padding: const EdgeInsets.all(AppSpacing.md),
              children: [
                ..._summary(context, record),
                ManagementAssignmentLink(
                  assignmentId: record['management_assignment_id'] as int?,
                ),
                if (form != null)
                  Padding(
                    padding: const EdgeInsets.only(top: AppSpacing.lg),
                    child: form,
                  ),
              ],
            );
          },
        );
  }

  List<Widget> _summary(BuildContext context, DevelopmentJson record) {
    final text = [
      record['title'],
      record['employee_name'] ?? record['employee'],
      record['objective'] ?? record['objectives'],
      record['description'],
      record['justification'],
      record['review_notes'],
      record['reason'],
      record['reviewer'],
      record['recommendation'],
      record['observations'],
    ].whereType<String>().where((value) => value.isNotEmpty);
    return [
      for (final value in text)
        Padding(
          padding: const EdgeInsets.only(bottom: AppSpacing.sm),
          child: Text(value),
        ),
      if (record['status'] != null)
        Text(developmentStatus(context, record['status'])),
      if (record['scheduled_for'] != null)
        Text(developmentDate(context, record['scheduled_for'])),
      if (record['period_start'] != null)
        Text(
          '${developmentDate(context, record['period_start'])} – ${developmentDate(context, record['period_end'])}',
        ),
      if (record['completed_count'] case final int completed)
        Text(
          context.tr('{completed} of {required} required steps complete', {
            'completed': context.number(completed),
            'required': context.number(record['required_count'] as int? ?? 0),
          }),
        ),
      for (final row in developmentRows(record, 'milestones')) ...[
        _planItem(context, row, date: row['target_date']),
        ManagementAssignmentLink(
          assignmentId: row['management_assignment_id'] as int?,
        ),
      ],
      for (final row in developmentRows(record, 'steps')) ...[
        _planItem(context, row, requiredStep: row['required'] == true),
        ManagementAssignmentLink(
          assignmentId: row['management_assignment_id'] as int?,
        ),
      ],
      if (record['observation'] case final Map observation) ...[
        Text(developmentText(observation['training'])),
        Text(developmentText(observation['competency'])),
        Text(developmentDate(context, observation['evaluated_on'])),
        if (observation['observations'] case final String notes
            when notes.isNotEmpty)
          Text(notes),
      ],
      if (record['comparison'] case final Map comparison)
        ..._comparison(context, comparison),
    ];
  }

  Widget _planItem(
    BuildContext context,
    DevelopmentJson row, {
    Object? date,
    bool? requiredStep,
  }) => Card(
    child: ListTile(
      title: Text(developmentText(row['title'])),
      subtitle: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(developmentStatus(context, row['status'])),
          if (date != null) Text(developmentDate(context, date)),
          if (requiredStep != null)
            LocalizedText(requiredStep ? 'Required' : 'Optional'),
          if (row['activity'] case final String activity
              when activity.isNotEmpty)
            Text(activity),
          if (row['progress_notes'] case final String notes
              when notes.isNotEmpty)
            Text(notes),
        ],
      ),
    ),
  );

  List<Widget> _comparison(BuildContext context, Map comparison) => [
    for (final key in ['baseline', 'post'])
      if (comparison[key] case final Map evidence)
        Card(
          child: ListTile(
            title: Text(developmentStatus(context, evidence['phase'])),
            subtitle: Text(
              [
                developmentText(evidence['competency']),
                developmentText(evidence['observed_level']),
                developmentDate(context, evidence['evaluated_on']),
              ].where((entry) => entry.isNotEmpty).join(' · '),
            ),
          ),
        ),
    if (comparison['baseline'] != null && comparison['post'] != null)
      if (comparison['change'] case final int difference)
        Text(
          context.tr('Recorded change: {difference}', {
            'difference': context.number(difference),
          }),
        )
      else
        const LocalizedText('Rating scales cannot be compared'),
  ];
}
