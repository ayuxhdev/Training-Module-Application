import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/presentation/components/workspace_group.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/development/data/development_repository.dart';

import 'development_detail.dart';
import 'development_forms.dart';
import 'development_formatting.dart';

const _sectionLabels = {
  'competencies': 'Competency matrix',
  'observations': 'Training evaluations',
  'plans': 'Development plans',
  'requests': 'Training requests',
  'paths': 'Learning paths',
  'follow-ups': 'Development follow-ups',
  'calendar': 'Training calendar',
  'feedback-assignments': 'Training feedback',
  'practical-participants': 'Practical evaluations',
};

WorkspaceLink _developmentLink(String section, IconData icon) =>
    workspaceLink(_sectionLabels[section]!, icon, '/development/$section');

class DevelopmentScreen extends ConsumerWidget {
  const DevelopmentScreen({this.section, this.recordId, super.key});

  final String? section;
  final int? recordId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final auth = ref.watch(authControllerProvider);
    if (auth is! AuthAuthenticated) return const SizedBox.shrink();
    final current = section;
    if (!auth.identity.canUseDevelopment ||
        (current != null &&
            !auth.identity.canAccessDevelopmentSection(current))) {
      return const Scaffold(
        body: Center(child: LocalizedText('Development page unavailable.')),
      );
    }
    Widget content;
    if (current == null) {
      content = const _DevelopmentHome();
    } else if (recordId != null &&
        (recordId! <= 0 ||
            !const {
              'observations',
              'plans',
              'requests',
              'paths',
              'follow-ups',
              'feedback-assignments',
              'practical-participants',
            }.contains(current))) {
      content = const Center(
        child: LocalizedText('Development page unavailable.'),
      );
    } else if (current == 'request-new') {
      content = const TrainingRequestForm();
    } else if (current == 'calendar') {
      content = const _TrainingCalendar();
    } else if (recordId != null && _sectionLabels.containsKey(current)) {
      content = DevelopmentDetail(section: current, id: recordId!);
    } else if (_sectionLabels.containsKey(current)) {
      content = _DevelopmentList(section: current);
    } else {
      content = const Center(
        child: LocalizedText('Development page unavailable.'),
      );
    }
    return Scaffold(
      appBar: AppBar(
        leading: current == null && !auth.identity.canLearn
            ? BackButton(onPressed: () => context.go('/workspace'))
            : null,
        title: LocalizedText(
          current == 'request-new'
              ? 'Training request'
              : _sectionLabels[current] ?? 'Development',
        ),
      ),
      body: KeyedSubtree(
        key: ValueKey((auth.identity, current, recordId)),
        child: content,
      ),
    );
  }
}

class _DevelopmentHome extends ConsumerWidget {
  const _DevelopmentHome();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final auth = ref.watch(authControllerProvider);
    if (auth is! AuthAuthenticated) return const SizedBox.shrink();
    final identity = auth.identity;
    return ListView(
      padding: const EdgeInsets.all(AppSpacing.md),
      children: [
        WorkspaceGroup(
          title: 'Plans and requests',
          links: [
            if (identity.canAccessDevelopmentSection('requests'))
              _developmentLink('requests', Icons.post_add_outlined),
            if (identity.canAccessDevelopmentSection('plans'))
              _developmentLink('plans', Icons.event_note_outlined),
            if (identity.canAccessDevelopmentSection('paths'))
              _developmentLink('paths', Icons.route_outlined),
          ],
        ),
        WorkspaceGroup(
          title: 'Training activities',
          links: [
            if (identity.canAccessDevelopmentSection('calendar'))
              _developmentLink('calendar', Icons.calendar_today_outlined),
            if (identity.canAccessDevelopmentSection('practical-participants'))
              _developmentLink(
                'practical-participants',
                Icons.fact_check_outlined,
              ),
            if (identity.canAccessDevelopmentSection('feedback-assignments'))
              _developmentLink('feedback-assignments', Icons.feedback_outlined),
          ],
        ),
        WorkspaceGroup(
          title: 'Performance and development',
          links: [
            if (identity.canAccessDevelopmentSection('competencies'))
              _developmentLink('competencies', Icons.grid_view_outlined),
            if (identity.canAccessDevelopmentSection('observations'))
              _developmentLink('observations', Icons.rate_review_outlined),
            if (identity.canAccessDevelopmentSection('follow-ups'))
              _developmentLink('follow-ups', Icons.event_repeat_outlined),
          ],
        ),
      ],
    );
  }
}

class _DevelopmentList extends ConsumerStatefulWidget {
  const _DevelopmentList({required this.section});

  final String section;

  @override
  ConsumerState<_DevelopmentList> createState() => _DevelopmentListState();
}

class _DevelopmentListState extends ConsumerState<_DevelopmentList> {
  int _page = 1;

  @override
  Widget build(BuildContext context) {
    final section = widget.section;
    final provider = developmentDataProvider(
      developmentQuery(section, page: _page),
    );
    final mayRequest =
        section == 'requests' &&
        ref
                .watch(
                  developmentDataProvider(developmentQuery('capabilities')),
                )
                .asData
                ?.value['may_request'] ==
            true;
    return ref
        .watch(provider)
        .when(
          loading: developmentLoading,
          error: (error, _) => developmentError(
            context,
            error,
            onRetry: () => ref.invalidate(provider),
          ),
          data: (response) {
            final items = developmentRows(response, 'results');
            return RefreshIndicator(
              onRefresh: () async => ref.invalidate(provider),
              child: ListView(
                physics: const AlwaysScrollableScrollPhysics(),
                padding: const EdgeInsets.all(AppSpacing.md),
                children: [
                  if (mayRequest)
                    Align(
                      alignment: AlignmentDirectional.centerStart,
                      child: FilledButton.icon(
                        onPressed: () async {
                          final saved = await context.push<bool>(
                            '/development/request-new',
                          );
                          if (mounted && saved == true) {
                            ref.invalidate(provider);
                          }
                        },
                        icon: const Icon(Icons.add),
                        label: const LocalizedText(
                          'Create request or nomination',
                        ),
                      ),
                    ),
                  if (items.isEmpty)
                    const Padding(
                      padding: EdgeInsets.all(AppSpacing.md),
                      child: LocalizedText('No records to show.'),
                    ),
                  for (final item in items) _row(context, section, item),
                  if (response['previous'] != null || response['next'] != null)
                    Wrap(
                      spacing: AppSpacing.md,
                      children: [
                        OutlinedButton(
                          onPressed: response['previous'] == null
                              ? null
                              : () => setState(() => _page--),
                          child: const LocalizedText('Previous'),
                        ),
                        OutlinedButton(
                          onPressed: response['next'] == null
                              ? null
                              : () => setState(() => _page++),
                          child: const LocalizedText('Next'),
                        ),
                      ],
                    ),
                ],
              ),
            );
          },
        );
  }

  Widget _row(BuildContext context, String section, DevelopmentJson item) {
    if (section == 'competencies') {
      final observed = item['observed'];
      final recommendations = developmentRows(item, 'recommended_training');
      return Card(
        child: ListTile(
          title: Text(developmentText(item['competency'])),
          subtitle: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(developmentText(item['employee'])),
              Text(developmentStatus(context, item['status'])),
              if (item['expected_level'] case final String target
                  when target.isNotEmpty)
                Text(context.tr('Required level: {level}', {'level': target})),
              if (observed is Map)
                Text(
                  context.tr('Observed level: {level}', {
                    'level': developmentText(observed['observed_level']),
                  }),
                ),
              if (observed is Map && observed['evaluated_on'] != null)
                Text(developmentDate(context, observed['evaluated_on'])),
              if (recommendations.isNotEmpty)
                Text(
                  context.tr('Recommended training: {training}', {
                    'training': recommendations
                        .map((entry) => developmentText(entry['title']))
                        .join(', '),
                  }),
                ),
            ],
          ),
        ),
      );
    }
    final id = item['id'];
    final description = [
      item['employee_name'] ?? item['employee'],
      if (item['status'] != null) developmentStatus(context, item['status']),
      if (item['scheduled_for'] != null)
        developmentDate(context, item['scheduled_for']),
      if (item['phase'] != null) developmentStatus(context, item['phase']),
    ].whereType<String>().where((value) => value.isNotEmpty).join(' · ');
    return Card(
      child: ListTile(
        title: Text(developmentText(item['title'] ?? item['competency'])),
        subtitle: description.isEmpty ? null : Text(description),
        trailing: id is int ? const Icon(Icons.chevron_right) : null,
        onTap: id is int
            ? () async {
                await context.push('/development/$section/$id');
                if (mounted) {
                  ref.invalidate(
                    developmentDataProvider(
                      developmentQuery(section, page: _page),
                    ),
                  );
                }
              }
            : null,
      ),
    );
  }
}

class _TrainingCalendar extends ConsumerStatefulWidget {
  const _TrainingCalendar();

  @override
  ConsumerState<_TrainingCalendar> createState() => _TrainingCalendarState();
}

class _TrainingCalendarState extends ConsumerState<_TrainingCalendar> {
  DateTime _month = DateTime(DateTime.now().year, DateTime.now().month);

  @override
  Widget build(BuildContext context) {
    final end = DateTime(_month.year, _month.month + 1, 0);
    final provider = developmentDataProvider(
      developmentQuery(
        'calendar',
        start: developmentIsoDate(_month),
        end: developmentIsoDate(end),
      ),
    );
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.all(AppSpacing.sm),
          child: Wrap(
            crossAxisAlignment: WrapCrossAlignment.center,
            alignment: WrapAlignment.center,
            children: [
              IconButton(
                tooltip: context.tr('Previous month'),
                onPressed: () => setState(
                  () => _month = DateTime(_month.year, _month.month - 1),
                ),
                icon: const Icon(Icons.chevron_left),
              ),
              Text(MaterialLocalizations.of(context).formatMonthYear(_month)),
              IconButton(
                tooltip: context.tr('Next month'),
                onPressed: () => setState(
                  () => _month = DateTime(_month.year, _month.month + 1),
                ),
                icon: const Icon(Icons.chevron_right),
              ),
            ],
          ),
        ),
        Expanded(
          child: ref
              .watch(provider)
              .when(
                loading: developmentLoading,
                error: (error, _) => developmentError(
                  context,
                  error,
                  onRetry: () => ref.invalidate(provider),
                ),
                data: (response) {
                  final events = developmentRows(response, 'events');
                  if (events.isEmpty) {
                    return const Center(
                      child: LocalizedText(
                        'No training activities match these filters.',
                      ),
                    );
                  }
                  return ListView(
                    padding: const EdgeInsets.all(AppSpacing.md),
                    children: [
                      if (response['truncated'] == true)
                        const LocalizedText(
                          'Only the earliest activities are shown.',
                        ),
                      for (final item in events)
                        Card(
                          child: ListTile(
                            title: Text(developmentText(item['title'])),
                            subtitle: Text(
                              [
                                developmentStatus(context, item['kind']),
                                developmentDate(context, item['starts_at']),
                                developmentStatus(context, item['status']),
                              ].join(' · '),
                            ),
                          ),
                        ),
                    ],
                  );
                },
              ),
        ),
      ],
    );
  }
}
