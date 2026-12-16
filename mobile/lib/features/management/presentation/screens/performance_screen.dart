import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/localization/language_controller.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/data/repositories/performance_repository.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';
import 'package:training_app/features/management/presentation/screens/management_records_screen.dart';
import 'package:training_app/features/management/presentation/widgets/employee_form_fields.dart';

const performanceRoute = '/workspace/performance';
const trainingNeedsRoute = '/workspace/training-needs';

List<PerformanceJson> _rows(Object? value) =>
    (value as List? ?? []).cast<PerformanceJson>();
String _name(PerformanceJson person) => '${person['name']} · ${person['code']}';
String _date(DateTime value) => value.toIso8601String().split('T').first;
String _status(BuildContext context, String status) => switch (status) {
  'APPROVED' => context.tr('Approved'),
  'REJECTED' => context.tr('Rejected'),
  'PENDING' => context.tr('Pending review'),
  _ => context.statusLabel(status),
};

bool _isInvalidPageError(Object error, int page) {
  if (page <= 1 || error is! ApiError || error.statusCode != 404) {
    return false;
  }
  return error.code == 'invalid_page' ||
      error.message.toLowerCase().contains('invalid page');
}

Widget _load(
  WidgetRef ref,
  PerformanceQuery query,
  Widget Function(PerformanceJson) display, {
  int page = 1,
  VoidCallback? onInvalidPage,
}) {
  final provider = performanceProvider(query);
  return ref
      .watch(provider)
      .when(
        data: display,
        loading: () => const Center(child: CircularProgressIndicator()),
        error: (error, _) {
          if (onInvalidPage != null && _isInvalidPageError(error, page)) {
            WidgetsBinding.instance.addPostFrameCallback(
              (_) => onInvalidPage(),
            );
            return const Center(child: CircularProgressIndicator());
          }
          return Center(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                _Failure(
                  error,
                  onSignIn: () =>
                      ref.read(authControllerProvider.notifier).logout(),
                ),
                TextButton(
                  onPressed: () => ref.invalidate(provider),
                  child: const LocalizedText('Retry'),
                ),
              ],
            ),
          );
        },
      );
}

class _Failure extends StatelessWidget {
  const _Failure(this.error, {this.onReload, this.onSignIn});
  final Object error;
  final VoidCallback? onReload;
  final VoidCallback? onSignIn;

  @override
  Widget build(BuildContext context) {
    final api = error is ApiError ? error as ApiError : null;
    final retryRequired =
        api?.statusCode == 401 && api?.code == 'authentication_retry_required';
    final sessionEnded = api?.statusCode == 401 && !retryRequired;
    final label = switch (api?.statusCode) {
      400 => 'Check the entered performance details.',
      401 => api!.message,
      403 => 'You do not have permission for this performance action.',
      404 => 'This performance record is no longer available.',
      409 =>
        api!.message.isNotEmpty && api.message != 'An API error occurred.'
            ? api.message
            : 'This record changed. Refresh it and try again.',
      _ =>
        api != null && (api.code == 'network_failure' || api.code == 'timeout')
            ? api.message
            : 'Could not load or save this performance record.',
    };
    final fields = employeeFormMessages(api?.details).toList();
    final colors = Theme.of(context).colorScheme;
    return Semantics(
      liveRegion: true,
      child: Container(
        margin: const EdgeInsets.only(bottom: 12),
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: colors.errorContainer,
          borderRadius: BorderRadius.circular(12),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            LocalizedText(
              label,
              style: TextStyle(color: colors.onErrorContainer),
            ),
            if (sessionEnded)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: LocalizedText(
                  'Sign in again before retrying your changes.',
                  style: TextStyle(color: colors.onErrorContainer),
                ),
              ),
            if (api?.statusCode == 400) ...[
              for (final message in fields)
                LocalizedText(
                  message,
                  style: TextStyle(color: colors.onErrorContainer),
                ),
              if (fields.isEmpty &&
                  api!.message != 'Invalid input.' &&
                  api.message != context.tr('Invalid input.') &&
                  api.message != 'An API error occurred.')
                LocalizedText(
                  api.message,
                  style: TextStyle(color: colors.onErrorContainer),
                ),
            ],
            if ((api?.statusCode == 409 || retryRequired) && onReload != null)
              TextButton(
                onPressed: onReload,
                child: LocalizedText(
                  retryRequired ? 'Reload current status' : 'Reload evaluation',
                ),
              ),
            if (sessionEnded && onSignIn != null)
              TextButton(
                onPressed: onSignIn,
                child: const LocalizedText('Sign in'),
              ),
          ],
        ),
      ),
    );
  }
}

Widget _pager(PerformanceJson result, int page, ValueChanged<int> change) =>
    Wrap(
      children: [
        if (page > 1)
          TextButton(
            onPressed: () => change(page - 1),
            child: const LocalizedText('Previous page'),
          ),
        if (result['next'] != null)
          TextButton(
            onPressed: () => change(page + 1),
            child: const LocalizedText('Next page'),
          ),
      ],
    );

Future<bool> _confirm(
  BuildContext context,
  String title,
  String details,
  String accept,
) async =>
    await showDialog<bool>(
      context: context,
      builder: (dialog) => AlertDialog(
        title: LocalizedText(title),
        content: LocalizedText(details),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(dialog).pop(false),
            child: const LocalizedText('Cancel'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(dialog).pop(true),
            child: LocalizedText(accept),
          ),
        ],
      ),
    ) ??
    false;

class PerformanceListScreen extends ConsumerStatefulWidget {
  const PerformanceListScreen({
    super.key,
    this.needs = false,
    this.evaluationId,
  });
  final bool needs;
  final int? evaluationId;

  @override
  ConsumerState<PerformanceListScreen> createState() => _ListState();
}

class _ListState extends ConsumerState<PerformanceListScreen> {
  final _search = TextEditingController();
  String _query = '';
  String _statusFilter = '';
  int _page = 1;

  @override
  void dispose() {
    _search.dispose();
    super.dispose();
  }

  void _find() => setState(() {
    _query = _search.text.trim();
    _page = 1;
  });

  @override
  Widget build(BuildContext context) {
    final needs = widget.needs;
    final path = needs ? 'needs/' : 'evaluations/';
    return Scaffold(
      appBar: AppBar(
        title: LocalizedText(needs ? 'Training needs' : 'Performance reviews'),
      ),
      body: ListView(
        padding: AppSpacing.pagePadding,
        children: [
          TextField(
            controller: _search,
            maxLength: 150,
            textInputAction: TextInputAction.search,
            onSubmitted: (_) => _find(),
            decoration: InputDecoration(
              labelText: context.tr(
                needs
                    ? 'Search employee or training'
                    : 'Search employee name or code',
              ),
              suffixIcon: IconButton(
                onPressed: _find,
                tooltip: context.tr('Search'),
                icon: const Icon(Icons.search),
              ),
            ),
          ),
          DropdownButtonFormField<String>(
            initialValue: _statusFilter,
            isExpanded: true,
            decoration: InputDecoration(labelText: context.tr('Status')),
            items: [
              const DropdownMenuItem(
                value: '',
                child: LocalizedText('All statuses'),
              ),
              for (final status
                  in needs
                      ? ['PENDING', 'APPROVED', 'REJECTED']
                      : ['DRAFT', 'FINALIZED'])
                DropdownMenuItem(
                  value: status,
                  child: Text(_status(context, status)),
                ),
            ],
            onChanged: (value) => setState(() {
              _statusFilter = value ?? '';
              _page = 1;
            }),
          ),
          const SizedBox(height: 12),
          _load(
            ref,
            performanceQuery(
              path,
              page: _page,
              search: _query,
              status: _statusFilter.isEmpty ? null : _statusFilter,
              evaluationId: widget.evaluationId,
            ),
            page: _page,
            onInvalidPage: () {
              if (mounted && _page > 1) setState(() => _page -= 1);
            },
            (data) {
              final rows = _rows(data['results']);
              final emptyState = data['empty_state'] is Map
                  ? (data['empty_state'] as Map).cast<String, Object?>()
                  : null;
              return Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  if (!needs && data['can_create'] == true)
                    FilledButton.icon(
                      icon: const Icon(Icons.add),
                      label: const LocalizedText('Create evaluation'),
                      onPressed: () async {
                        final result =
                            await Navigator.of(
                              context,
                              rootNavigator: true,
                            ).push<PerformanceJson>(
                              MaterialPageRoute(
                                builder: (_) => const _CreateEvaluation(),
                              ),
                            );
                        if (context.mounted && result != null) {
                          context.push('$performanceRoute/${result['id']}');
                        }
                      },
                    ),
                  if (rows.isEmpty) ..._emptyListNotices(needs, emptyState),
                  for (final row in rows)
                    Card(
                      child: ListTile(
                        title: Text(
                          needs
                              ? (row['training'] as PerformanceJson)['title']
                                    as String
                              : _name(row['employee'] as PerformanceJson),
                        ),
                        subtitle: Text(
                          needs
                              ? '${_name(row['employee'] as PerformanceJson)} · ${_status(context, row['status'] as String)}'
                              : '${row['period_start']} – ${row['period_end']} · ${_status(context, row['status'] as String)}',
                        ),
                        trailing: const Icon(Icons.chevron_right),
                        onTap: () => context.push(
                          '${needs ? trainingNeedsRoute : performanceRoute}/${row['id']}',
                        ),
                      ),
                    ),
                  _pager(data, _page, (page) => setState(() => _page = page)),
                ],
              );
            },
          ),
        ],
      ),
    );
  }

  List<Widget> _emptyListNotices(bool needs, Map<String, Object?>? emptyState) {
    if (!needs) return const [LocalizedText('No performance reviews found.')];
    if (_query.isEmpty && _statusFilter.isEmpty && emptyState != null) {
      final noFinalized = emptyState['no_finalized_evaluations'] == true;
      final noMappings = emptyState['no_active_mappings'] == true;
      final noTraining = emptyState['no_published_training'] == true;
      return [
        if (noFinalized)
          const LocalizedText(
            'No finalized employee evaluations are visible in this scope. Finalize an evaluation to generate applicable recommendations.',
          ),
        if (noMappings)
          const LocalizedText(
            'No active competency-to-training mappings are configured. Add mappings after configuring competencies and relevant training.',
          ),
        if (noTraining)
          const LocalizedText(
            'No active published training is available for a generated recommendation to use.',
          ),
        if (!noFinalized && !noMappings && !noTraining)
          const LocalizedText(
            'No competency gaps or applicable training mappings produced recommendations in this scope.',
          ),
      ];
    }
    return const [LocalizedText('No training needs found.')];
  }
}

class PerformanceDetailScreen extends ConsumerWidget {
  const PerformanceDetailScreen({
    super.key,
    required this.id,
    this.need = false,
  });
  final int id;
  final bool need;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final path = '${need ? 'needs' : 'evaluations'}/$id/';
    return Scaffold(
      appBar: AppBar(
        title: LocalizedText(need ? 'Training need' : 'Performance review'),
      ),
      body: _load(
        ref,
        performanceQuery(path),
        (row) => ListView(
          padding: AppSpacing.pagePadding,
          children: [
            Text(
              _name(row['employee'] as PerformanceJson),
              style: Theme.of(context).textTheme.titleLarge,
            ),
            Text(_status(context, row['status'] as String)),
            if (need)
              ..._needContent(context, row, path)
            else
              ..._evaluationContent(context, row, path),
          ],
        ),
      ),
    );
  }

  List<Widget> _evaluationContent(
    BuildContext context,
    PerformanceJson item,
    String path,
  ) => [
    _line('Review period', '${item['period_start']} – ${item['period_end']}'),
    _line('Job role', item['job_role']),
    _line('Evaluator', item['evaluator']),
    _line('Reviewer', item['reviewer']),
    _line('Finalized on', (item['finalized_at'] as String?)?.split('T').first),
    _line('Evaluation remarks', item['remarks']),
    if (item['can_edit'] == true)
      FilledButton(
        onPressed: () =>
            Navigator.of(context, rootNavigator: true).push<PerformanceJson>(
              MaterialPageRoute(
                builder: (_) => _EditEvaluation(path: path, evaluation: item),
              ),
            ),
        child: const LocalizedText('Edit evaluation'),
      ),
    if ((item['training_need_count'] as int? ?? 0) > 0)
      TextButton(
        onPressed: () => context.push('$trainingNeedsRoute?evaluation_id=$id'),
        child: const LocalizedText('View related training needs'),
      ),
    for (final criterion in _rows(item['criteria']))
      Card(
        child: Padding(
          padding: const EdgeInsets.all(12),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                criterion['name'] as String,
                style: Theme.of(context).textTheme.titleMedium,
              ),
              if ((criterion['description'] as String).isNotEmpty)
                Text(criterion['description'] as String),
              _ratings(context, criterion),
              _line('Evidence', criterion['evidence']),
              _line('Remarks', criterion['remarks']),
            ],
          ),
        ),
      ),
  ];

  List<Widget> _needContent(
    BuildContext context,
    PerformanceJson item,
    String path,
  ) {
    final assignment = item['assignment'] as PerformanceJson?;
    final canApprove = item['can_approve'] == true;
    final canReject = item['can_reject'] == true;
    final criterion = item['competency'] as PerformanceJson;
    final storedReason = (item['reason'] as String?)?.trim();
    final reasonText = (storedReason == null || storedReason.isEmpty)
        ? context.tr('Recommended from a finalized competency gap.')
        : storedReason;
    final dueDate = (assignment?['due_at'] as String?)?.split('T').first;
    return [
      _line(
        'Recommended training',
        (item['training'] as PerformanceJson)['title'],
      ),
      _line('Competency', criterion['name']),
      _ratings(context, criterion),
      _line('Reason', reasonText),
      _line('Evidence', item['evidence']),
      _line('Reviewed by', item['reviewed_by']),
      _line('Reviewed on', (item['reviewed_at'] as String?)?.split('T').first),
      _line('Review remarks', item['review_remarks']),
      if (assignment != null) ...[
        if (assignment['id'] != null)
          _line(
            'Assignment reference',
            '${assignment['id']} · ${context.statusLabel(assignment['status'] as String)}',
          ),
        _line(
          'Training version',
          '${assignment['version_title']} (${assignment['version_number']})',
        ),
        _line(
          'Deadline',
          dueDate == null || dueDate.isEmpty
              ? context.tr('No due date')
              : dueDate,
        ),
        ManagementAssignmentLink(
          assignmentId: item['management_assignment_id'] as int?,
        ),
      ],
      TextButton(
        onPressed: () =>
            context.push('$performanceRoute/${item['evaluation_id']}'),
        child: const LocalizedText('View source evaluation'),
      ),
      if (item['status'] == 'PENDING' && !canApprove && !canReject)
        const LocalizedText(
          'This recommendation is awaiting review. Only an authorized reviewer separate from the evaluator can record a decision.',
        ),
      if (canApprove || canReject)
        FilledButton(
          onPressed: () =>
              Navigator.of(context, rootNavigator: true).push<PerformanceJson>(
                MaterialPageRoute(
                  builder: (_) => _ReviewNeed(
                    path: path,
                    canApprove: canApprove,
                    canReject: canReject,
                  ),
                ),
              ),
          child: const LocalizedText('Review training need'),
        ),
    ];
  }
}

Widget _line(String label, Object? value) => value == null || value == ''
    ? const SizedBox.shrink()
    : ListTile(
        contentPadding: EdgeInsets.zero,
        dense: true,
        title: LocalizedText(label),
        subtitle: Text(value.toString()),
      );

Widget _ratings(BuildContext context, PerformanceJson item) => Wrap(
  spacing: 12,
  runSpacing: 4,
  children: [
    Text(
      context.tr('Expected level: {level}', {
        'level': '${item['expected_label']} (${item['expected_value']})',
      }),
    ),
    Text(
      context.tr('Observed level: {level}', {
        'level': item['observed_value'] == null
            ? context.tr('Not yet rated')
            : '${item['observed_label']} (${item['observed_value']})',
      }),
    ),
    if (item['gap'] case final int gap)
      Text(context.tr('Skill gap: {gap}', {'gap': context.number(gap)})),
  ],
);

class _DateChoice extends StatelessWidget {
  const _DateChoice({
    required this.label,
    required this.value,
    required this.change,
    this.clear = false,
  });
  final String label;
  final DateTime? value;
  final ValueChanged<DateTime?>? change;
  final bool clear;

  @override
  Widget build(BuildContext context) => ListTile(
    contentPadding: EdgeInsets.zero,
    title: LocalizedText(label),
    subtitle: Text(value == null ? context.tr('Choose date') : _date(value!)),
    leading: const Icon(Icons.calendar_today_outlined),
    onTap: change == null
        ? null
        : () async {
            final date = await showDatePicker(
              context: context,
              initialDate: value ?? DateTime.now(),
              firstDate: DateTime(1900),
              lastDate: DateTime(2100, 12, 31),
            );
            if (context.mounted && date != null) change?.call(date);
          },
    trailing: clear && value != null
        ? IconButton(
            onPressed: change == null ? null : () => change?.call(null),
            icon: const Icon(Icons.clear),
            tooltip: context.tr('Clear date'),
          )
        : null,
  );
}

class _Lookup extends ConsumerStatefulWidget {
  const _Lookup({required this.path, required this.title});
  final String path, title;

  @override
  ConsumerState<_Lookup> createState() => _LookupState();
}

class _LookupState extends ConsumerState<_Lookup> {
  final _field = TextEditingController();
  int _page = 1;
  String _search = '';

  @override
  void dispose() {
    _field.dispose();
    super.dispose();
  }

  void _find() => setState(() {
    _search = _field.text.trim();
    _page = 1;
  });

  @override
  Widget build(BuildContext context) => AlertDialog(
    scrollable: true,
    title: LocalizedText(widget.title),
    content: SizedBox(
      width: 400,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          TextField(
            controller: _field,
            maxLength: 150,
            textInputAction: TextInputAction.search,
            onSubmitted: (_) => _find(),
            decoration: InputDecoration(
              labelText: context.tr('Search'),
              suffixIcon: IconButton(
                tooltip: context.tr('Search'),
                onPressed: _find,
                icon: const Icon(Icons.search),
              ),
            ),
          ),
          _load(
            ref,
            performanceQuery(widget.path, page: _page, search: _search),
            page: _page,
            onInvalidPage: () {
              if (mounted && _page > 1) setState(() => _page -= 1);
            },
            (data) => Column(
              children: [
                if (_rows(data['results']).isEmpty)
                  const LocalizedText('No matching options.'),
                for (final row in _rows(data['results']))
                  ListTile(
                    title: Text(
                      row['code'] == null ? row['name'] as String : _name(row),
                    ),
                    onTap: () => Navigator.of(context).pop(row),
                  ),
                _pager(data, _page, (page) => setState(() => _page = page)),
              ],
            ),
          ),
        ],
      ),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.of(context).pop(),
        child: const LocalizedText('Cancel'),
      ),
    ],
  );
}

abstract class _EditState<T extends ConsumerStatefulWidget>
    extends ConsumerState<T> {
  late final _account = managementAccount(ref.read(authControllerProvider));
  final _scroll = ScrollController();
  CancelToken? _request;
  Object? _error;
  bool _dirty = false;
  bool _confirming = false;
  bool get busy => _request != null;

  VoidCallback? get onReload => null;

  @override
  void dispose() {
    _request?.cancel();
    _scroll.dispose();
    super.dispose();
  }

  void changed(VoidCallback update) => setState(() {
    _dirty = true;
    _error = null;
    update();
  });

  Future<void> reloadRecord(
    String path,
    ValueChanged<PerformanceJson> apply,
  ) async {
    if (busy ||
        _account == null ||
        _confirming ||
        managementAccount(ref.read(authControllerProvider)) != _account) {
      return;
    }
    if (_dirty) {
      _confirming = true;
      final confirmed = await _confirm(
        context,
        'Reload current evaluation?',
        'Your unsaved changes will be discarded.',
        'Reload',
      );
      _confirming = false;
      if (!mounted ||
          !confirmed ||
          managementAccount(ref.read(authControllerProvider)) != _account) {
        return;
      }
    }
    final token = CancelToken();
    setState(() {
      _request = token;
      _error = null;
    });
    try {
      final fresh = await ref
          .read(performanceRepositoryProvider)
          .request(
            path,
            cancelToken: token,
            language: ref.read(languageControllerProvider).language,
          );
      if (!mounted ||
          managementAccount(ref.read(authControllerProvider)) != _account) {
        return;
      }
      ref.invalidate(performanceProvider);
      apply(fresh);
    } catch (error) {
      if (mounted &&
          managementAccount(ref.read(authControllerProvider)) == _account) {
        setState(() => _error = error);
        if (_scroll.hasClients) _scroll.jumpTo(0);
      }
    } finally {
      if (mounted) setState(() => _request = null);
    }
  }

  Future<void> save(
    String path,
    PerformanceJson fields, {
    String? title,
    String? explanation,
    String? accept,
  }) async {
    if (busy ||
        _account == null ||
        _confirming ||
        managementAccount(ref.read(authControllerProvider)) != _account) {
      return;
    }
    if (title != null) {
      _confirming = true;
      final approved = await _confirm(context, title, explanation!, accept!);
      _confirming = false;
      if (!mounted ||
          !approved ||
          managementAccount(ref.read(authControllerProvider)) != _account) {
        return;
      }
    }
    final token = CancelToken();
    setState(() {
      _request = token;
      _error = null;
    });
    try {
      final result = await ref
          .read(performanceRepositoryProvider)
          .request(
            path,
            data: fields,
            cancelToken: token,
            language: ref.read(languageControllerProvider).language,
          );
      if (!mounted ||
          managementAccount(ref.read(authControllerProvider)) != _account) {
        return;
      }
      _dirty = false;
      ref.invalidate(performanceProvider);
      Navigator.of(context).pop(result);
    } catch (error) {
      if (mounted &&
          managementAccount(ref.read(authControllerProvider)) == _account) {
        setState(() => _error = error);
        if (_scroll.hasClients) _scroll.jumpTo(0);
      }
    } finally {
      if (mounted) setState(() => _request = null);
    }
  }

  Widget editor(String title, List<Widget> fields) {
    ref.listen(authControllerProvider, (_, next) {
      if (managementAccount(next) != _account) {
        _request?.cancel();
      }
    });
    if (managementAccount(ref.watch(authControllerProvider)) != _account) {
      return Scaffold(
        appBar: AppBar(title: LocalizedText(title)),
        body: const Center(
          child: LocalizedText('Performance access is unavailable.'),
        ),
      );
    }
    return PopScope(
      canPop: !busy && !_dirty,
      onPopInvokedWithResult: (popped, _) async {
        if (popped || busy || _confirming) return;
        _confirming = true;
        final discard = await _confirm(
          context,
          'Discard changes?',
          'Your unsaved changes will be lost.',
          'Discard',
        );
        _confirming = false;
        if (discard && mounted) Navigator.of(context).pop();
      },
      child: Scaffold(
        appBar: AppBar(title: LocalizedText(title)),
        body: ListView(
          controller: _scroll,
          padding: AppSpacing.pagePadding,
          children: [
            Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (_error case final error?)
                  _Failure(
                    error,
                    onReload: onReload,
                    onSignIn: () =>
                        ref.read(authControllerProvider.notifier).logout(),
                  ),
                if (busy) const LinearProgressIndicator(),
                ...fields,
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget text(String label, String? initial, ValueChanged<String> update) =>
      TextFormField(
        initialValue: initial,
        decoration: InputDecoration(labelText: context.tr(label)),
        maxLength: 4000,
        minLines: 1,
        maxLines: 5,
        enabled: !busy,
        onChanged: (value) => changed(() => update(value)),
      );
}

class _CreateEvaluation extends ConsumerStatefulWidget {
  const _CreateEvaluation();
  @override
  ConsumerState<_CreateEvaluation> createState() => _CreateState();
}

class _CreateState extends _EditState<_CreateEvaluation> {
  PerformanceJson? _employee, _reviewer;
  DateTime? _start, _end;
  String _remarks = '';

  Future<void> _select({required bool reviewer}) async {
    final result = await showDialog<PerformanceJson>(
      context: context,
      builder: (_) => _Lookup(
        path: reviewer
            ? 'subjects/${_employee!['id']}/reviewers/'
            : 'subjects/',
        title: reviewer ? 'Select reviewer' : 'Select employee',
      ),
    );
    if (!mounted || result == null) return;
    changed(() {
      if (reviewer) {
        _reviewer = result;
      } else {
        if (_employee?['id'] != result['id']) _reviewer = null;
        _employee = result;
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final start = _start;
    final end = _end;
    return editor('Create evaluation', [
      ListTile(
        contentPadding: EdgeInsets.zero,
        title: const LocalizedText('Select employee'),
        subtitle: _employee == null ? null : Text(_name(_employee!)),
        onTap: busy ? null : () => _select(reviewer: false),
      ),
      if (_employee?['has_competency_targets'] == false)
        Text(
          context.tr(
            '{employee} has no active competency targets for the {job_role} job role.',
            {
              'employee': _name(_employee!),
              'job_role': (_employee?['job_role'] as String?) ?? '',
            },
          ),
          style: TextStyle(color: Theme.of(context).colorScheme.error),
        ),
      ListTile(
        contentPadding: EdgeInsets.zero,
        title: const LocalizedText('Select reviewer'),
        subtitle: _reviewer == null
            ? const LocalizedText('Optional')
            : Text(_reviewer!['name'] as String),
        onTap: busy || _employee == null ? null : () => _select(reviewer: true),
        trailing: _reviewer == null
            ? null
            : IconButton(
                icon: const Icon(Icons.clear),
                tooltip: context.tr('Clear reviewer'),
                onPressed: busy ? null : () => changed(() => _reviewer = null),
              ),
      ),
      _DateChoice(
        label: 'Review period start',
        value: start,
        change: busy ? null : (date) => changed(() => _start = date),
      ),
      _DateChoice(
        label: 'Review period end',
        value: end,
        change: busy ? null : (date) => changed(() => _end = date),
      ),
      if (start != null && end != null && end.isBefore(start))
        const LocalizedText('The end date must be on or after the start date.'),
      text('Evaluation remarks', null, (value) => _remarks = value),
      FilledButton(
        onPressed:
            busy ||
                _employee == null ||
                start == null ||
                end == null ||
                end.isBefore(start)
            ? null
            : () => save('evaluations/', {
                'employee_id': _employee!['id'],
                'reviewer_id': _reviewer?['id'],
                'period_start': _date(start),
                'period_end': _date(end),
                'remarks': _remarks,
              }),
        child: const LocalizedText('Create evaluation'),
      ),
    ]);
  }
}

class _EditEvaluation extends ConsumerStatefulWidget {
  const _EditEvaluation({required this.path, required this.evaluation});
  final String path;
  final PerformanceJson evaluation;

  @override
  ConsumerState<_EditEvaluation> createState() => _EvaluationEditState();
}

class _EvaluationEditState extends _EditState<_EditEvaluation> {
  late PerformanceJson _evaluation = widget.evaluation;
  int _formVersion = 0;
  List<PerformanceJson> get _items => _rows(_evaluation['criteria']);
  late String _remarks = (_evaluation['remarks'] as String?) ?? '';
  final _changes = <int, PerformanceJson>{};

  @override
  VoidCallback? get onReload =>
      () => reloadRecord(widget.path, (fresh) {
        if (fresh['status'] != 'DRAFT' || fresh['can_edit'] == false) {
          _dirty = false;
          Navigator.of(context).pop(fresh);
          return;
        }
        setState(() {
          _evaluation = fresh;
          _remarks = (fresh['remarks'] as String?) ?? '';
          _changes.clear();
          _dirty = false;
          _error = null;
          _formVersion += 1;
        });
      });

  void _set(PerformanceJson item, String field, Object? value) {
    final id = item['id'] as int;
    final row = _changes.putIfAbsent(
      id,
      () => {
        'id': id,
        'observed_value': item['observed_value'],
        'evidence': item['evidence'],
        'remarks': item['remarks'],
      },
    );
    row[field] = value;
  }

  void _send(bool finalize) {
    final observations = finalize
        ? [
            for (final item in _items)
              _changes[item['id']] ??
                  {
                    'id': item['id'],
                    'observed_value': item['observed_value'],
                    'evidence': item['evidence'],
                    'remarks': item['remarks'],
                  },
          ]
        : _changes.values.toList();
    save(
      widget.path,
      {
        'action': finalize ? 'finalize' : 'save',
        'draft_revision': _evaluation['draft_revision'],
        'remarks': _remarks,
        'observations': observations,
      },
      title: finalize ? 'Finalize this evaluation?' : null,
      explanation: 'Finalization locks the evaluation and generates training needs from mapped gaps.',
      accept: 'Finalize evaluation',
    );
  }

  @override
  Widget build(BuildContext context) {
    final complete =
        _items.isNotEmpty &&
        _items.every(
          (item) => (_changes[item['id']] ?? item)['observed_value'] != null,
        );
    return editor('Edit evaluation', [
      KeyedSubtree(
        key: ValueKey('eval-$_formVersion'),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            text('Evaluation remarks', _remarks, (value) => _remarks = value),
            if (_items.isEmpty)
              const LocalizedText(
                'No competency targets were recorded for this evaluation. This draft cannot be finalized until active job-role targets are available.',
              ),
            for (final item in _items)
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(12),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Text(
                        item['name'] as String,
                        style: Theme.of(context).textTheme.titleMedium,
                      ),
                      if ((item['description'] as String).isNotEmpty)
                        Text(item['description'] as String),
                      _line(
                        'Expected level',
                        '${item['expected_label']} (${item['expected_value']})',
                      ),
                      DropdownButtonFormField<int>(
                        initialValue:
                            ((_changes[item['id']] ?? item)['observed_value']
                                as int?) ??
                            -1,
                        decoration: InputDecoration(
                          labelText: context.tr('Observed level'),
                        ),
                        isExpanded: true,
                        items: [
                          const DropdownMenuItem(
                            value: -1,
                            child: LocalizedText('Not yet rated'),
                          ),
                          for (final option in _rows(item['rating_options']))
                            DropdownMenuItem(
                              value: option['value'] as int,
                              child: Text(
                                '${option['label']} (${option['value']})',
                              ),
                            ),
                        ],
                        onChanged: busy
                            ? null
                            : (value) => changed(
                                () => _set(
                                  item,
                                  'observed_value',
                                  value == -1 ? null : value,
                                ),
                              ),
                      ),
                      text(
                        'Evidence',
                        item['evidence'] as String,
                        (value) => _set(item, 'evidence', value),
                      ),
                      text(
                        'Remarks',
                        item['remarks'] as String,
                        (value) => _set(item, 'remarks', value),
                      ),
                    ],
                  ),
                ),
              ),
          ],
        ),
      ),
      if (!complete && _items.isNotEmpty)
        const LocalizedText('Rate every competency before finalizing.'),
      Wrap(
        spacing: 8,
        children: [
          OutlinedButton(
            onPressed: busy ? null : () => _send(false),
            child: const LocalizedText('Save draft'),
          ),
          FilledButton(
            onPressed: busy || !complete ? null : () => _send(true),
            child: const LocalizedText('Finalize evaluation'),
          ),
        ],
      ),
    ]);
  }
}

class _ReviewNeed extends ConsumerStatefulWidget {
  const _ReviewNeed({
    required this.path,
    required this.canApprove,
    required this.canReject,
  });
  final String path;
  final bool canApprove, canReject;

  @override
  ConsumerState<_ReviewNeed> createState() => _ReviewState();
}

class _ReviewState extends _EditState<_ReviewNeed> {
  DateTime? _due;
  String _remarks = '';

  @override
  VoidCallback? get onReload =>
      () => reloadRecord(widget.path, (fresh) {
        _dirty = false;
        Navigator.of(context).pop(fresh);
      });

  void _decide(bool approve) => save(
    widget.path,
    {
      'action': approve ? 'approve' : 'reject',
      'remarks': _remarks,
      if (approve && _due != null) 'due_date': _date(_due!),
    },
    title: approve
        ? 'Approve and assign this training?'
        : 'Reject this training need?',
    explanation: approve
        ? 'Approval assigns the recommended training through the existing assignment rules.'
        : 'The rejection and its reason will be saved in the review history.',
    accept: approve ? 'Approve and assign' : 'Reject',
  );

  @override
  Widget build(BuildContext context) => editor('Review training need', [
    if (widget.canReject && !widget.canApprove)
      const Padding(
        padding: EdgeInsets.only(bottom: 8),
        child: LocalizedText(
          'Approval and assignment require assignment permission on this active training and employee. You can still reject this recommendation with remarks.',
        ),
      ),
    text('Review remarks', null, (value) => _remarks = value),
    if (widget.canApprove)
      _DateChoice(
        label: 'Due date',
        value: _due,
        change: busy ? null : (date) => changed(() => _due = date),
        clear: true,
      ),
    if (widget.canReject && _remarks.trim().isEmpty)
      const LocalizedText('Enter a reason to reject this training need.'),
    Wrap(
      spacing: 8,
      children: [
        if (widget.canReject)
          OutlinedButton(
            onPressed: busy || _remarks.trim().isEmpty
                ? null
                : () => _decide(false),
            child: const LocalizedText('Reject'),
          ),
        if (widget.canApprove)
          FilledButton(
            onPressed: busy ? null : () => _decide(true),
            child: const LocalizedText('Approve and assign'),
          ),
      ],
    ),
  ]);
}
