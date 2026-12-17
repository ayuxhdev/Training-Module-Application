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
import 'development_widgets.dart';
import 'followup_create_form.dart';
import 'learning_path_views.dart';
import 'observation_author_form.dart';
import 'plan_management_views.dart';

const _sectionLabels = {
  'competencies': 'Competency matrix',
  'observations': 'Training evaluations',
  'plans': 'Development plans',
  'requests': 'Training requests',
  'paths': 'Learning paths',
  'path-catalog': 'Learning path catalog',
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
    } else if (current == 'path-catalog') {
      content = const LearningPathCatalogBody();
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
            if (identity.canAccessDevelopmentSection('competency-config'))
              workspaceLink(
                'Competency configuration',
                Icons.tune_outlined,
                '/development/competency-config',
              ),
            if (identity.canAccessDevelopmentSection('prerequisites'))
              workspaceLink(
                'Training prerequisites',
                Icons.account_tree_outlined,
                '/development/prerequisites',
              ),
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
  final _searchController = TextEditingController();
  int _page = 1;
  String _search = '';
  int? _departmentId;
  int? _jobRoleId;
  int? _employeeId;
  String? _employeeName;
  int? _competencyId;
  String? _gapStatus;
  String _pathsTab = 'enrollments';

  @override
  void dispose() {
    _searchController.dispose();
    super.dispose();
  }

  DevelopmentQuery _buildQuery(String section) => section == 'competencies'
      ? developmentQuery(
          section,
          page: _page,
          search: _search.trim().isEmpty ? null : _search.trim(),
          departmentId: _departmentId,
          jobRoleId: _jobRoleId,
          employeeId: _employeeId,
          competencyId: _competencyId,
          gapStatus: _gapStatus,
        )
      : developmentQuery(section, page: _page);

  @override
  Widget build(BuildContext context) {
    final section = widget.section;
    final caps =
        ref
            .watch(developmentDataProvider(developmentQuery('capabilities')))
            .asData
            ?.value ??
        const <String, dynamic>{};
    final mayRequest = section == 'requests' && caps['may_request'] == true;
    final mayManagePlans =
        section == 'plans' && caps['may_manage_plans'] == true;
    final mayRecordObservations =
        section == 'observations' && caps['may_record_observations'] == true;
    final mayScheduleFollowups =
        section == 'follow-ups' && caps['may_schedule_followups'] == true;
    final mayConfigurePaths = caps['may_configure_paths'] == true;
    final mayEnrollPaths = caps['may_enroll_paths'] == true;
    final showPathTabs =
        section == 'paths' && (mayConfigurePaths || mayEnrollPaths);

    if (showPathTabs && _pathsTab != 'enrollments') {
      return Column(
        children: [
          _buildPathTabBar(mayConfigurePaths),
          Expanded(
            child: _pathsTab == 'catalog'
                ? const LearningPathCatalogBody()
                : const PrerequisiteCatalogBody(),
          ),
        ],
      );
    }

    final query = _buildQuery(section);
    final provider = developmentDataProvider(query);
    return Column(
      children: [
        if (showPathTabs) _buildPathTabBar(mayConfigurePaths),
        if (section == 'competencies') _buildCompetencyFilters(),
        Expanded(
          child: ref
              .watch(provider)
              .when(
                loading: developmentLoading,
                error: (error, _) {
                  if (isInvalidDevelopmentPageError(error, _page)) {
                    WidgetsBinding.instance.addPostFrameCallback((_) {
                      if (mounted) setState(() => _page = 1);
                    });
                    return developmentLoading();
                  }
                  return developmentError(
                    context,
                    error,
                    onRetry: () => ref.invalidate(provider),
                  );
                },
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
                        if (mayManagePlans)
                          Align(
                            alignment: AlignmentDirectional.centerStart,
                            child: FilledButton.icon(
                              onPressed: () async {
                                final created = await showPlanCreateDialog(
                                  context,
                                );
                                if (created != null && context.mounted) {
                                  ref.invalidate(developmentDataProvider);
                                  context.push(
                                    '/development/plans/${created['id']}',
                                  );
                                }
                              },
                              icon: const Icon(Icons.add),
                              label: const LocalizedText(
                                'Create development plan',
                              ),
                            ),
                          ),
                        if (mayRecordObservations)
                          Align(
                            alignment: AlignmentDirectional.centerStart,
                            child: FilledButton.icon(
                              onPressed: () async {
                                final saved = await showObservationFormDialog(
                                  context,
                                );
                                if (saved == true && mounted) {
                                  ref.invalidate(developmentDataProvider);
                                }
                              },
                              icon: const Icon(Icons.add),
                              label: const LocalizedText(
                                'Record training evaluation',
                              ),
                            ),
                          ),
                        if (mayScheduleFollowups)
                          Align(
                            alignment: AlignmentDirectional.centerStart,
                            child: FilledButton.icon(
                              onPressed: () async {
                                final created = await showFollowupCreateDialog(
                                  context,
                                );
                                if (created != null && mounted) {
                                  ref.invalidate(developmentDataProvider);
                                }
                              },
                              icon: const Icon(Icons.add),
                              label: const LocalizedText('Schedule follow-up'),
                            ),
                          ),
                        if (items.isEmpty)
                          const Padding(
                            padding: EdgeInsets.all(AppSpacing.md),
                            child: LocalizedText('No records to show.'),
                          ),
                        for (final item in items) _row(context, section, item),
                        if (response['previous'] != null ||
                            response['next'] != null)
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
              ),
        ),
      ],
    );
  }

  Widget _buildPathTabBar(bool mayConfigurePaths) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(
        AppSpacing.md,
        AppSpacing.sm,
        AppSpacing.md,
        0,
      ),
      child: SegmentedButton<String>(
        segments: [
          const ButtonSegment(
            value: 'enrollments',
            label: LocalizedText('Enrollments'),
          ),
          const ButtonSegment(
            value: 'catalog',
            label: LocalizedText('Catalog'),
          ),
          if (mayConfigurePaths)
            const ButtonSegment(
              value: 'prerequisites',
              label: LocalizedText('Prerequisites'),
            ),
        ],
        selected: {_pathsTab},
        onSelectionChanged: (selection) {
          setState(() => _pathsTab = selection.first);
        },
      ),
    );
  }

  Widget _buildCompetencyFilters() {
    final filterOptions =
        ref
            .watch(
              developmentDataProvider(developmentQuery('competency-filters')),
            )
            .asData
            ?.value ??
        const <String, dynamic>{};
    final departments = developmentRows(filterOptions, 'departments');
    final jobRoles = developmentRows(filterOptions, 'job_roles');
    final competencies = developmentRows(filterOptions, 'competencies');
    final hasAnyFilter =
        _search.trim().isNotEmpty ||
        _departmentId != null ||
        _jobRoleId != null ||
        _employeeId != null ||
        _competencyId != null ||
        _gapStatus != null;

    return Padding(
      padding: const EdgeInsets.fromLTRB(
        AppSpacing.md,
        AppSpacing.sm,
        AppSpacing.md,
        0,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _searchController,
                  decoration: InputDecoration(
                    labelText: context.tr('Search'),
                    prefixIcon: const Icon(Icons.search),
                  ),
                  textInputAction: TextInputAction.search,
                  onSubmitted: (value) => setState(() {
                    _search = value;
                    _page = 1;
                  }),
                ),
              ),
              const SizedBox(width: AppSpacing.xs),
              FilledButton.tonal(
                onPressed: () => setState(() {
                  _search = _searchController.text;
                  _page = 1;
                }),
                child: const LocalizedText('Search'),
              ),
              if (hasAnyFilter)
                IconButton(
                  tooltip: context.tr('Clear filters'),
                  onPressed: () => setState(() {
                    _searchController.clear();
                    _search = '';
                    _departmentId = null;
                    _jobRoleId = null;
                    _employeeId = null;
                    _employeeName = null;
                    _competencyId = null;
                    _gapStatus = null;
                    _page = 1;
                  }),
                  icon: const Icon(Icons.filter_alt_off_outlined),
                ),
            ],
          ),
          const SizedBox(height: AppSpacing.xs),
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: Row(
              children: [
                if (departments.isNotEmpty)
                  _filterMenu<int?>(
                    label: 'Department',
                    selectedLabel: _selectedName(departments, _departmentId),
                    items: [
                      const PopupMenuItem<int?>(
                        value: null,
                        child: LocalizedText('All'),
                      ),
                      for (final row in departments)
                        PopupMenuItem<int?>(
                          value: row['id'] as int,
                          child: Text(developmentText(row['name'])),
                        ),
                    ],
                    onSelected: (value) => setState(() {
                      _departmentId = value;
                      _page = 1;
                    }),
                  ),
                if (jobRoles.isNotEmpty)
                  _filterMenu<int?>(
                    label: 'Job role',
                    selectedLabel: _selectedName(jobRoles, _jobRoleId),
                    items: [
                      const PopupMenuItem<int?>(
                        value: null,
                        child: LocalizedText('All'),
                      ),
                      for (final row in jobRoles)
                        PopupMenuItem<int?>(
                          value: row['id'] as int,
                          child: Text(developmentText(row['name'])),
                        ),
                    ],
                    onSelected: (value) => setState(() {
                      _jobRoleId = value;
                      _page = 1;
                    }),
                  ),
                if (filterOptions['may_filter_employees'] == true)
                  Padding(
                    padding: const EdgeInsetsDirectional.only(
                      end: AppSpacing.xs,
                    ),
                    child: InputChip(
                      label: Text(_employeeName ?? context.tr('Employee')),
                      onPressed: () async {
                        final employee = await showDevelopmentSearchPicker(
                          context,
                          ref,
                          title: 'Select employee',
                          path: 'competency-filters',
                          kind: 'employees',
                          subtitleBuilder: (row) =>
                              developmentText(row['code']),
                        );
                        if (!mounted || employee == null) return;
                        setState(() {
                          _employeeId = employee['id'] as int;
                          _employeeName = developmentText(employee['title']);
                          _page = 1;
                        });
                      },
                      onDeleted: _employeeId == null
                          ? null
                          : () => setState(() {
                              _employeeId = null;
                              _employeeName = null;
                              _page = 1;
                            }),
                    ),
                  ),
                if (competencies.isNotEmpty)
                  _filterMenu<int?>(
                    label: 'Competency',
                    selectedLabel: _selectedName(competencies, _competencyId),
                    items: [
                      const PopupMenuItem<int?>(
                        value: null,
                        child: LocalizedText('All'),
                      ),
                      for (final row in competencies)
                        PopupMenuItem<int?>(
                          value: row['id'] as int,
                          child: Text(developmentText(row['name'])),
                        ),
                    ],
                    onSelected: (value) => setState(() {
                      _competencyId = value;
                      _page = 1;
                    }),
                  ),
                _filterMenu<String?>(
                  label: 'Gap status',
                  selectedLabel: _gapStatus == null
                      ? null
                      : developmentStatus(context, _gapStatus),
                  items: [
                    const PopupMenuItem<String?>(
                      value: null,
                      child: LocalizedText('All'),
                    ),
                    for (final status in const [
                      'GAP',
                      'MET',
                      'NO_TARGET',
                      'NO_EVIDENCE',
                      'INCOMPARABLE',
                    ])
                      PopupMenuItem<String?>(
                        value: status,
                        child: Text(developmentStatus(context, status)),
                      ),
                  ],
                  onSelected: (value) => setState(() {
                    _gapStatus = value;
                    _page = 1;
                  }),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  String? _selectedName(List<DevelopmentJson> rows, int? id) {
    if (id == null) return null;
    for (final row in rows) {
      if (row['id'] == id) return developmentText(row['name']);
    }
    return null;
  }

  Widget _filterMenu<T>({
    required String label,
    required String? selectedLabel,
    required List<PopupMenuEntry<T>> items,
    required ValueChanged<T?> onSelected,
  }) {
    return Padding(
      padding: const EdgeInsets.only(right: AppSpacing.xs),
      child: PopupMenuButton<T>(
        onSelected: (value) => onSelected(value),
        itemBuilder: (_) => items,
        child: Chip(
          label: Text(
            selectedLabel == null || selectedLabel.isEmpty
                ? context.tr(label)
                : '${context.tr(label)}: $selectedLabel',
          ),
        ),
      ),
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
          trailing: const Icon(Icons.chevron_right),
          onTap: () => context.push(
            '/development/competencies/${item['employee_id']}/${item['competency_id']}',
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
                  ref.invalidate(developmentDataProvider);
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
