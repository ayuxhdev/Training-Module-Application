import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/presentation/components/gardens_need_logo.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/development/data/development_repository.dart';

import 'development_formatting.dart';
import 'development_widgets.dart';
import 'observation_author_form.dart';

class CompetencyHistoryScreen extends ConsumerStatefulWidget {
  const CompetencyHistoryScreen({
    required this.employeeId,
    required this.competencyId,
    super.key,
  });

  final int employeeId;
  final int competencyId;

  @override
  ConsumerState<CompetencyHistoryScreen> createState() =>
      _CompetencyHistoryScreenState();
}

class _CompetencyHistoryScreenState
    extends ConsumerState<CompetencyHistoryScreen> {
  int _page = 1;

  @override
  Widget build(BuildContext context) {
    final query = developmentQuery(
      'competencies/${widget.employeeId}/${widget.competencyId}/history',
      page: _page,
    );
    final provider = developmentDataProvider(query);
    return Scaffold(
      appBar: AppBar(
        title: const LocalizedText('Competency history'),
        actions: const [GardensNeedHeaderMark()],
      ),
      body: ref
          .watch(provider)
          .when(
            loading: developmentLoading,
            error: (error, _) => developmentError(
              context,
              error,
              onRetry: () {
                if (isInvalidDevelopmentPageError(error, _page)) {
                  setState(() => _page = 1);
                } else {
                  ref.invalidate(provider);
                }
              },
            ),
            data: (payload) {
              final employee =
                  payload['employee'] as Map<String, dynamic>? ?? const {};
              final competency =
                  payload['competency'] as Map<String, dynamic>? ?? const {};
              final summary = payload['summary'] as Map<String, dynamic>?;
              final evaluations = developmentRows(payload, 'evaluations');
              final observations = developmentRows(payload, 'observations');
              return ListView(
                padding: const EdgeInsets.all(AppSpacing.md),
                children: [
                  Card(
                    child: Padding(
                      padding: const EdgeInsets.all(AppSpacing.md),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            developmentText(competency['name']),
                            style: Theme.of(context).textTheme.titleMedium,
                          ),
                          const SizedBox(height: AppSpacing.xs),
                          Text(
                            '${developmentText(employee['name'])} (${developmentText(employee['code'])}) · ${developmentText(employee['job_role'])}',
                          ),
                          if (competency['description'] case final String desc
                              when desc.isNotEmpty) ...[
                            const SizedBox(height: AppSpacing.xs),
                            Text(desc),
                          ],
                          if (summary != null) ...[
                            const SizedBox(height: AppSpacing.sm),
                            Text(
                              [
                                developmentStatus(context, summary['status']),
                                if (summary['expected_level'] != null)
                                  '${context.tr('Expected')}: ${summary['expected_level']}',
                                if (summary['observed'] case final Map observed)
                                  '${context.tr('Observed')}: ${observed['observed_level']}',
                                if (summary['gap'] case final int gap
                                    when gap > 0)
                                  '${context.tr('Gap')}: ${context.number(gap)}',
                              ].join(' · '),
                            ),
                            if (developmentRows(
                              summary,
                              'recommended_training',
                            ).isNotEmpty) ...[
                              const SizedBox(height: AppSpacing.xs),
                              Text(
                                '${context.tr('Recommended training')}: ${developmentRows(summary, 'recommended_training').map((row) => developmentText(row['title'])).join(', ')}',
                              ),
                            ],
                          ],
                        ],
                      ),
                    ),
                  ),
                  const SizedBox(height: AppSpacing.md),
                  Text(
                    context.tr('Performance evaluations'),
                    style: Theme.of(context).textTheme.titleSmall,
                  ),
                  const SizedBox(height: AppSpacing.xs),
                  if (evaluations.isEmpty)
                    const LocalizedText('No evaluation evidence')
                  else
                    for (final item in evaluations)
                      Card(
                        child: ListTile(
                          title: Text(
                            '${developmentText(item['observed_level'])} (${developmentText(item['scale'])})',
                          ),
                          subtitle: Text(
                            [
                              developmentDate(context, item['evaluated_on']),
                              if (item['expected_level'] != null)
                                '${context.tr('Expected')}: ${item['expected_level']}',
                              if (item['evidence'] case final String ev
                                  when ev.isNotEmpty)
                                ev,
                            ].where((part) => part.isNotEmpty).join(' · '),
                          ),
                        ),
                      ),
                  const SizedBox(height: AppSpacing.md),
                  Text(
                    context.tr('Training evaluations'),
                    style: Theme.of(context).textTheme.titleSmall,
                  ),
                  const SizedBox(height: AppSpacing.xs),
                  if (observations.isEmpty)
                    const LocalizedText('No training observations recorded.')
                  else
                    for (final item in observations)
                      Card(
                        child: ListTile(
                          title: Text(developmentText(item['training'])),
                          subtitle: Text(
                            [
                              developmentStatus(context, item['phase']),
                              developmentText(item['observed_level']),
                              developmentDate(context, item['evaluated_on']),
                              'v${item['revision'] ?? 1}',
                              if (item['observations'] case final String obs
                                  when obs.isNotEmpty)
                                obs,
                            ].where((part) => part.isNotEmpty).join(' · '),
                          ),
                          trailing: item['may_correct'] == true
                              ? TextButton(
                                  onPressed: () async {
                                    final saved =
                                        await showObservationFormDialog(
                                          context,
                                          correction: item,
                                        );
                                    if (saved == true && context.mounted) {
                                      ref.invalidate(provider);
                                    }
                                  },
                                  child: const LocalizedText('Correct'),
                                )
                              : null,
                          onTap: () => context.push(
                            '/development/observations/${item['id']}',
                          ),
                        ),
                      ),
                  DevelopmentPager(
                    page: _page,
                    hasPrevious: payload['previous'] != null,
                    hasNext: payload['next'] != null,
                    onPageChanged: (page) => setState(() => _page = page),
                  ),
                ],
              );
            },
          ),
    );
  }
}
