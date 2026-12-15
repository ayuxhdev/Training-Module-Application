import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/localization/language_controller.dart';
import 'package:training_app/core/network/auth_session.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/development/data/development_repository.dart';
import 'package:training_app/features/development/presentation/development_formatting.dart';
import 'package:training_app/features/development/presentation/development_widgets.dart';
import 'package:training_app/features/management/data/repositories/management_repository.dart';
import 'package:training_app/features/management/domain/models/management_models.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';

const managementAssignmentsRoute = '/workspace/assignments';
const managementFeedbackRoute = '/workspace/feedback-reviews';

typedef ManagementRecordsQuery = ({
  String path,
  int page,
  String? search,
  String? status,
  bool? overdue,
  int? roleRequirementId,
  int? employeeId,
  int? versionId,
  int? assignmentId,
  int? sessionId,
});

ManagementRecordsQuery managementRecordsQuery(
  String path, {
  int page = 1,
  String? search,
  String? status,
  bool? overdue,
  int? roleRequirementId,
  int? employeeId,
  int? versionId,
  int? assignmentId,
  int? sessionId,
}) => (
  path: path,
  page: page,
  search: search,
  status: status,
  overdue: overdue,
  roleRequirementId: roleRequirementId,
  employeeId: employeeId,
  versionId: versionId,
  assignmentId: assignmentId,
  sessionId: sessionId,
);

final managementRecordsProvider = FutureProvider.autoDispose
    .family<Map<String, dynamic>, ManagementRecordsQuery>((ref, query) {
      if (ref.watch(authControllerProvider) is! AuthAuthenticated) {
        throw AuthSession.signInRequired();
      }
      final cancellation = CancelToken();
      ref.onDispose(cancellation.cancel);
      final language = ref.watch(
        languageControllerProvider.select((state) => state.language),
      );
      return ref
          .watch(managementRepositoryProvider)
          .managementRecords(
            query.path,
            language: language,
            cancelToken: cancellation,
            filters: {
              if (query.page > 1) 'page': query.page,
              'search': ?query.search,
              'status': ?query.status,
              if (query.overdue == true) 'overdue': true,
              'role_requirement_id': ?query.roleRequirementId,
              'employee_id': ?query.employeeId,
              'training_version_id': ?query.versionId,
              'assignment_id': ?query.assignmentId,
              'session_id': ?query.sessionId,
            },
          );
    }, retry: (_, _) => null);

class ManagementAssignmentLink extends ConsumerWidget {
  const ManagementAssignmentLink({super.key, required this.assignmentId});
  final int? assignmentId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final id = assignmentId;
    final auth = ref.watch(authControllerProvider);
    if (id == null ||
        auth is! AuthAuthenticated ||
        !canViewEmployeeAssignments(auth.identity)) {
      return const SizedBox.shrink();
    }
    return TextButton.icon(
      icon: const Icon(Icons.assignment_outlined),
      label: const LocalizedText('View managed assignment'),
      onPressed: () => context.push('$managementAssignmentsRoute/$id'),
    );
  }
}

const _feedbackFilters = {
  'employees': 'Employee',
  'versions': 'Training version',
  'assignments': 'Training assignment',
  'sessions': 'Associated session',
};

class ManagementRecordsScreen extends ConsumerStatefulWidget {
  const ManagementRecordsScreen({
    super.key,
    this.feedback = false,
    this.roleRequirementId,
  });
  final bool feedback;
  final int? roleRequirementId;

  @override
  ConsumerState<ManagementRecordsScreen> createState() =>
      _ManagementRecordsState();
}

class _ManagementRecordsState extends ConsumerState<ManagementRecordsScreen> {
  final _searchField = TextEditingController();
  final _filters = <String, DevelopmentJson>{};
  String? _search, _status;
  bool _overdue = false;
  int _page = 1;
  bool _pickingEmployee = false;

  @override
  void dispose() {
    _searchField.dispose();
    super.dispose();
  }

  void _searchRecords() {
    setState(() {
      _search = _searchField.text.trim().isEmpty
          ? null
          : _searchField.text.trim();
      _page = 1;
    });
  }

  Future<DevelopmentJson?> _pick(String path, String title, {String? kind}) {
    final repository = ref.read(managementRepositoryProvider);
    return showDevelopmentSearchPicker(
      context,
      ref,
      title: title,
      path: path,
      kind: kind,
      fetch: (query, language, request) => repository.managementRecords(
        path,
        filters: query,
        language: language,
        cancelToken: request,
      ),
      subtitleBuilder: (row) => [
        developmentText(row['subtitle']),
        if (row['scheduled_at'] != null)
          developmentDate(context, row['scheduled_at']),
      ].where((part) => part.isNotEmpty).join(' · '),
    );
  }

  Future<void> _assign() async {
    if (_pickingEmployee) return;
    final account = managementAccount(ref.read(authControllerProvider));
    setState(() => _pickingEmployee = true);
    try {
      final row = await _pick('assignment-employees/', 'Select employee');
      if (!mounted ||
          row == null ||
          managementAccount(ref.read(authControllerProvider)) != account) {
        return;
      }
      final employee = DirectoryEmployee.fromJson(row);
      final created = await context.push<bool>(
        '/workspace/employees/${employee.id}/assign',
        extra: employee,
      );
      if (created == true && mounted) ref.invalidate(managementRecordsProvider);
    } finally {
      if (mounted) setState(() => _pickingEmployee = false);
    }
  }

  Future<void> _filter(String kind, String label) async {
    final picked = await _pick('feedback-reviews/options/', label, kind: kind);
    if (mounted && picked != null) {
      setState(() {
        _filters[kind] = picked;
        _page = 1;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final feedback = widget.feedback;
    final route = feedback
        ? managementFeedbackRoute
        : managementAssignmentsRoute;
    final provider = managementRecordsProvider(
      managementRecordsQuery(
        feedback ? 'feedback-reviews/' : 'assignments/',
        page: _page,
        search: _search,
        status: _status,
        overdue: feedback ? null : _overdue,
        roleRequirementId: widget.roleRequirementId,
        employeeId: _filters['employees']?['id'] as int?,
        versionId: _filters['versions']?['id'] as int?,
        assignmentId: _filters['assignments']?['id'] as int?,
        sessionId: _filters['sessions']?['id'] as int?,
      ),
    );
    final auth = ref.watch(authControllerProvider);
    final canAssign =
        !feedback &&
        auth is AuthAuthenticated &&
        canAssignTraining(auth.identity);
    return Scaffold(
      appBar: AppBar(
        title: LocalizedText(
          feedback ? 'Review training feedback' : 'Manage assignments',
        ),
        actions: [
          if (canAssign)
            IconButton(
              tooltip: context.tr('Assign training'),
              onPressed: _pickingEmployee ? null : _assign,
              icon: const Icon(Icons.add),
            ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: () async {
          ref.invalidate(provider);
          try {
            await ref.read(provider.future);
          } on ApiError {
            // The list renders the provider's error and retry action.
          }
        },
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: AppSpacing.pagePadding,
          children: [
            TextField(
              controller: _searchField,
              maxLength: 150,
              textInputAction: TextInputAction.search,
              onSubmitted: (_) => _searchRecords(),
              decoration: InputDecoration(
                labelText: context.tr('Search employee or training'),
                suffixIcon: IconButton(
                  tooltip: context.tr('Search'),
                  onPressed: _searchRecords,
                  icon: const Icon(Icons.search),
                ),
              ),
            ),
            if (feedback)
              Wrap(
                spacing: AppSpacing.xs,
                children: [
                  for (final entry in _feedbackFilters.entries)
                    InputChip(
                      label: Text(
                        developmentText(_filters[entry.key]?['title']).isEmpty
                            ? context.tr(entry.value)
                            : developmentText(_filters[entry.key]?['title']),
                      ),
                      onPressed: () => _filter(entry.key, entry.value),
                      onDeleted: !_filters.containsKey(entry.key)
                          ? null
                          : () => setState(() {
                              _filters.remove(entry.key);
                              _page = 1;
                            }),
                    ),
                ],
              )
            else ...[
              DropdownButtonFormField<String>(
                initialValue: _status ?? '',
                isExpanded: true,
                decoration: InputDecoration(labelText: context.tr('Status')),
                items: [
                  const DropdownMenuItem(
                    value: '',
                    child: LocalizedText('All statuses'),
                  ),
                  for (final status in [
                    'ASSIGNED',
                    'IN_PROGRESS',
                    'COMPLETED',
                    'CANCELLED',
                  ])
                    DropdownMenuItem(
                      value: status,
                      child: Text(context.statusLabel(status)),
                    ),
                ],
                onChanged: (status) => setState(() {
                  _status = status == '' ? null : status;
                  _page = 1;
                }),
              ),
              Align(
                alignment: AlignmentDirectional.centerStart,
                child: FilterChip(
                  selected: _overdue,
                  label: const LocalizedText('Overdue only'),
                  onSelected: (selected) => setState(() {
                    _overdue = selected;
                    _page = 1;
                  }),
                ),
              ),
            ],
            const SizedBox(height: AppSpacing.sm),
            ref
                .watch(provider)
                .when(
                  loading: developmentLoading,
                  error: (error, _) {
                    if (isInvalidDevelopmentPageError(error, _page)) {
                      WidgetsBinding.instance.addPostFrameCallback((_) {
                        if (mounted && _page > 1) setState(() => _page = 1);
                      });
                      return developmentLoading();
                    }
                    return developmentError(
                      context,
                      error,
                      onRetry: () => ref.invalidate(provider),
                    );
                  },
                  data: (data) => Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      if (data['summary']
                          case final Map<String, dynamic> summary)
                        _FeedbackSummary(summary),
                      if (developmentRows(data, 'results').isEmpty)
                        LocalizedText(
                          feedback
                              ? 'No feedback in your scope.'
                              : 'No assignments found.',
                        ),
                      for (final row in developmentRows(data, 'results'))
                        Card(
                          child: ListTile(
                            title: Text(
                              developmentText(
                                row[feedback ? 'training' : 'catalog_title'],
                              ),
                            ),
                            subtitle: Text(
                              [
                                developmentText(
                                  row[feedback ? 'employee' : 'employee_name'],
                                ),
                                'v${row['version_number']}',
                                if (feedback)
                                  developmentDate(context, row['submitted_at'])
                                else
                                  context.statusLabel(row['status'] as String),
                                if (row['is_overdue'] == true)
                                  context.tr('Overdue'),
                              ].join(' · '),
                            ),
                            trailing: const Icon(Icons.chevron_right),
                            onTap: () => context.push('$route/${row['id']}'),
                          ),
                        ),
                      DevelopmentPager(
                        page: _page,
                        hasPrevious: data['previous'] != null,
                        hasNext: data['next'] != null,
                        onPageChanged: (page) => setState(() => _page = page),
                      ),
                    ],
                  ),
                ),
          ],
        ),
      ),
    );
  }
}

class _FeedbackSummary extends StatelessWidget {
  const _FeedbackSummary(this.data);
  final DevelopmentJson data;

  @override
  Widget build(BuildContext context) => ExpansionTile(
    title: Text(
      context.tr('Feedback responses: {count}', {
        'count': context.number(data['submission_count'] as int),
      }),
    ),
    children: [
      for (final question in developmentRows(data, 'questions'))
        ListTile(
          title: Text(developmentText(question['prompt'])),
          subtitle: Text(
            (question['counts'] as Map).entries
                .map(
                  (entry) =>
                      '${entry.key == 'written' ? context.tr('Written response') : entry.key}: ${context.number(entry.value as int)}',
                )
                .join(' · '),
          ),
        ),
    ],
  );
}

class ManagementRecordDetailScreen extends ConsumerWidget {
  const ManagementRecordDetailScreen({
    super.key,
    required this.id,
    this.feedback = false,
  });
  final int id;
  final bool feedback;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final provider = managementRecordsProvider(
      managementRecordsQuery(
        '${feedback ? 'feedback-reviews' : 'assignments'}/$id/',
      ),
    );
    return Scaffold(
      appBar: AppBar(
        title: LocalizedText(
          feedback ? 'Feedback details' : 'Managed assignment',
        ),
        actions: [
          IconButton(
            tooltip: context.tr('Reload'),
            icon: const Icon(Icons.refresh),
            onPressed: () => ref.invalidate(provider),
          ),
        ],
      ),
      body: ref
          .watch(provider)
          .when(
            loading: developmentLoading,
            error: (error, _) => Center(
              child: error is ApiError && error.statusCode == 401
                  ? Padding(
                      padding: AppSpacing.pagePadding,
                      child: DevelopmentMutationBanner(error: error),
                    )
                  : developmentError(
                      context,
                      error,
                      onRetry: () => ref.invalidate(provider),
                    ),
            ),
            data: (record) => ListView(
              padding: AppSpacing.pagePadding,
              children: [
                Text(
                  developmentText(
                    record[feedback ? 'training' : 'catalog_title'],
                  ),
                  style: Theme.of(context).textTheme.titleLarge,
                ),
                Text(
                  '${developmentText(record[feedback ? 'employee' : 'employee_name'])} · ${record['employee_code']}',
                ),
                _value(
                  'Training version',
                  '${record['version_title'] ?? record['training_title']} (v${record['version_number']})',
                ),
                if (feedback) ...[
                  _value(
                    'Submitted on',
                    developmentDate(context, record['submitted_at']),
                  ),
                  for (final response in developmentRows(record, 'responses'))
                    Card(
                      child: ListTile(
                        title: Text(developmentText(response['prompt'])),
                        subtitle: Text(
                          response['answer']?.toString() ??
                              context.tr('No response'),
                        ),
                      ),
                    ),
                  ManagementAssignmentLink(
                    assignmentId: record['management_assignment_id'] as int?,
                  ),
                ] else
                  ..._assignment(context, record),
              ],
            ),
          ),
    );
  }

  List<Widget> _assignment(BuildContext context, DevelopmentJson record) => [
    _value('Status', context.statusLabel(record['status'] as String)),
    if (record['is_overdue'] == true) const LocalizedText('Overdue'),
    _value('Assigned on', developmentDate(context, record['assigned_at'])),
    _value(
      'Due date',
      record['due_at'] == null
          ? context.tr('No due date')
          : developmentDate(context, record['due_at']),
    ),
    _value('Completed on', developmentDate(context, record['completed_at'])),
    _value('Assigned by', record['assigned_by']),
    _value('Department at assignment', record['department_at_assignment']),
    _value('Job role at assignment', record['job_role_at_assignment']),
    _value(
      'Assignment source',
      context.tr(record['source'] == 'ROLE' ? 'Role requirement' : 'Manual'),
    ),
    if (record['feedback_review_id'] case final int feedbackId)
      TextButton(
        onPressed: () => context.push('$managementFeedbackRoute/$feedbackId'),
        child: const LocalizedText('Review training feedback'),
      ),
    if (record['certificate'] case final Map<String, dynamic> certificate) ...[
      _value(
        'Certificate',
        context.tr(switch (certificate['status']) {
          'ready' => 'Eligible for certificate',
          'pending_configuration' => 'Certificate configuration pending',
          'issued' => 'Issued',
          'revoked' => 'Revoked',
          _ => 'Not eligible',
        }),
      ),
      _value('Issued on', developmentDate(context, certificate['issued_at'])),
      _value('Revoked on', developmentDate(context, certificate['revoked_at'])),
    ],
    for (final module in developmentRows(record, 'modules'))
      ExpansionTile(
        title: Text(developmentText(module['title'])),
        subtitle: Text(
          context.tr('{done} of {total} lessons complete', {
            'done': module['completed_count'],
            'total': module['lesson_count'],
          }),
        ),
        children: [
          for (final lesson in developmentRows(module, 'lessons'))
            _value(
              developmentText(lesson['title']),
              [
                context.tr(lesson['status'] as String),
                if (lesson['content_type'] == 'VIDEO' &&
                    lesson['coverage_percent'] != null)
                  context.tr('Video coverage: {percent}%', {
                    'percent': lesson['coverage_percent'],
                  }),
              ].join(' · '),
              localizeLabel: false,
            ),
        ],
      ),
    for (final assessment in developmentRows(record, 'assessments'))
      Card(
        child: ListTile(
          title: Text(developmentText(assessment['title'])),
          subtitle: Text(
            [
              context.tr(developmentText(assessment['kind'])),
              context.tr(developmentText(assessment['status'])),
              if (assessment['has_score'] == true)
                '${assessment['score_points']} / ${assessment['maximum_points']}',
              if (assessment['passed'] case final bool passed
                  when assessment['has_score'] == true)
                context.tr(passed ? 'Passed' : 'Failed'),
            ].join(' · '),
          ),
        ),
      ),
    if (record['physical'] case final Map<String, dynamic> physical) ...[
      _value(
        'Physical training',
        context.tr(
          physical['physical_complete'] == true ? 'Completed' : 'Pending',
        ),
      ),
      for (final session in developmentRows(physical, 'sessions'))
        ListTile(
          title: Text(developmentDate(context, session['scheduled_at'])),
          subtitle: Text(
            [
              context.statusLabel(session['attendance'] as String),
              if (session['practical_status'] case final String status)
                context.statusLabel(status),
              if (session['practical_passed'] case final bool passed)
                context.tr(passed ? 'Passed' : 'Failed'),
            ].join(' · '),
          ),
        ),
    ],
  ];

  Widget _value(String label, Object? value, {bool localizeLabel = true}) {
    if (value == null || value == '') return const SizedBox.shrink();
    return ListTile(
      dense: true,
      contentPadding: EdgeInsets.zero,
      title: localizeLabel ? LocalizedText(label) : Text(label),
      subtitle: Text(value.toString()),
    );
  }
}
