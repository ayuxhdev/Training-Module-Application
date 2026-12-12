import 'dart:math';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/localization/language_controller.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/data/repositories/physical_session_repository.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';

const _root = '/workspace/physical-sessions';

String _error(Object error) =>
    switch (error is ApiError ? error.statusCode : null) {
      400 => 'Check the session details or attendance selection and try again.',
      403 => 'You do not have permission for this session action.',
      404 => 'This session or selection is no longer available to you.',
      409 => 'The session could not be saved. Refresh the sessions and check for an existing entry before retrying.',
      _ => 'Could not load or save physical training. Try again.',
    };

String _status(BuildContext context, String status) => switch (status) {
  'SCHEDULED' => context.tr('Scheduled'),
  'PRESENT' => context.tr('Present'),
  'ABSENT' => context.tr('Absent'),
  'NOT_RECORDED' => context.tr('Not recorded'),
  _ => context.statusLabel(status),
};

String _date(BuildContext context, DateTime date) {
  final local = MaterialLocalizations.of(context);
  return '${local.formatMediumDate(date)} · ${local.formatTimeOfDay(TimeOfDay.fromDateTime(date), alwaysUse24HourFormat: MediaQuery.alwaysUse24HourFormatOf(context))}';
}

String _version(BuildContext context, PhysicalJson version) =>
    context.tr('{title} · Version {number} · {delivery}', {
      'title': version['title'],
      'number': context.number(version['number'] as int),
      'delivery': context.tr(
        version['delivery_type'] == 'HYBRID' ? 'Hybrid' : 'Physical',
      ),
    });

Widget _load(
  WidgetRef ref,
  PhysicalQuery query,
  Widget Function(PhysicalJson) builder,
) => ref
    .watch(physicalDataProvider(query))
    .when(
      data: builder,
      loading: () => const Center(child: CircularProgressIndicator()),
      error: (error, _) => Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          LocalizedText(_error(error)),
          TextButton(
            onPressed: () => ref.invalidate(physicalDataProvider(query)),
            child: const LocalizedText('Retry'),
          ),
        ],
      ),
    );

Widget _pager(PhysicalPage result, int page, ValueChanged<int> change) => Row(
  mainAxisAlignment: MainAxisAlignment.end,
  children: [
    if (page > 1)
      TextButton(
        onPressed: () => change(page - 1),
        child: const LocalizedText('Previous'),
      ),
    if (result.hasNext)
      TextButton(
        onPressed: () => change(page + 1),
        child: const LocalizedText('Next'),
      ),
  ],
);

Future<bool> _confirm(
  BuildContext context,
  String title,
  String message,
  String action,
) async =>
    await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: LocalizedText(title),
        content: LocalizedText(message),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(false),
            child: const LocalizedText('Back'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(context).pop(true),
            child: LocalizedText(action),
          ),
        ],
      ),
    ) ??
    false;

class PhysicalSessionsScreen extends ConsumerStatefulWidget {
  const PhysicalSessionsScreen({super.key});

  @override
  ConsumerState<PhysicalSessionsScreen> createState() =>
      _PhysicalSessionsScreenState();
}

class _PhysicalSessionsScreenState
    extends ConsumerState<PhysicalSessionsScreen> {
  String _period = 'scheduled';
  int _page = 1;

  @override
  Widget build(BuildContext context) {
    final auth = ref.watch(authControllerProvider);
    final canSchedule =
        auth is AuthAuthenticated && canSchedulePhysicalSessions(auth.identity);
    return Scaffold(
      appBar: AppBar(title: const LocalizedText('Physical training sessions')),
      body: ListView(
        padding: AppSpacing.pagePadding,
        children: [
          if (canSchedule)
            FilledButton.icon(
              onPressed: () => context.push('$_root/new'),
              icon: const Icon(Icons.add),
              label: const LocalizedText('Schedule a session'),
            ),
          SegmentedButton<String>(
            segments: const [
              ButtonSegment(
                value: 'scheduled',
                label: LocalizedText('Upcoming and open'),
              ),
              ButtonSegment(
                value: 'history',
                label: LocalizedText('Session history'),
              ),
            ],
            selected: {_period},
            onSelectionChanged: (value) => setState(() {
              _period = value.single;
              _page = 1;
            }),
          ),
          const SizedBox(height: 12),
          _load(ref, physicalQuery('', period: _period, page: _page), (data) {
            final result = PhysicalPage.fromJson(data);
            return Column(
              children: [
                if (result.items.isEmpty)
                  LocalizedText(
                    _period == 'scheduled'
                        ? 'No upcoming or open sessions.'
                        : 'No completed or cancelled sessions.',
                  ),
                for (final row in result.items)
                  _sessionTile(context, PhysicalSession.fromJson(row)),
                if (_page > 1 || result.hasNext)
                  _pager(result, _page, (page) => setState(() => _page = page)),
              ],
            );
          }),
        ],
      ),
    );
  }

  Widget _sessionTile(BuildContext context, PhysicalSession session) => Card(
    child: ListTile(
      title: Text(session.version['title'] as String),
      subtitle: Text(
        '${_date(context, session.starts)}\n${session.location} · ${_status(context, session.status)}',
      ),
      trailing: const Icon(Icons.chevron_right),
      onTap: () => context.push('$_root/${session.id}'),
    ),
  );
}

class PhysicalSessionDetailScreen extends ConsumerStatefulWidget {
  const PhysicalSessionDetailScreen({required this.sessionId, super.key});
  final int sessionId;

  @override
  ConsumerState<PhysicalSessionDetailScreen> createState() =>
      _PhysicalSessionDetailScreenState();
}

class _PhysicalSessionDetailScreenState
    extends ConsumerState<PhysicalSessionDetailScreen> {
  int _page = 1;
  bool _busy = false;
  bool _posting = false;
  String? _failure;
  AuthState? _actingAccount;

  Future<void> _post(String suffix, PhysicalJson body) async {
    if (!identical(_actingAccount, ref.read(authControllerProvider))) return;
    setState(() => _posting = true);
    final language = ref.read(languageControllerProvider).language;
    await ref
        .read(physicalSessionRepositoryProvider)
        .request(
          '${widget.sessionId}/$suffix',
          method: 'POST',
          data: body,
          language: language,
        );
    if (mounted) ref.invalidate(physicalDataProvider);
  }

  Future<void> _act(Future<void> Function() action) async {
    if (_busy) return;
    _actingAccount = ref.read(authControllerProvider);
    setState(() {
      _busy = true;
      _failure = null;
    });
    try {
      await action();
    } catch (error) {
      if (mounted) setState(() => _failure = _error(error));
    } finally {
      _actingAccount = null;
      if (mounted) {
        setState(() {
          _busy = false;
          _posting = false;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const LocalizedText('Physical training session')),
    body: ListView(
      padding: AppSpacing.pagePadding,
      children: [
        if (_posting) const LinearProgressIndicator(),
        if (_failure case final failure?) LocalizedText(failure),
        _load(
          ref,
          physicalQuery('${widget.sessionId}/'),
          (data) => _detail(PhysicalSession.fromJson(data)),
        ),
      ],
    ),
  );

  Widget _detail(PhysicalSession session) {
    final data = session.data;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          _version(context, session.version),
          style: Theme.of(context).textTheme.titleLarge,
        ),
        Text(_status(context, session.status)),
        Text(
          context.tr('Starts: {time}', {
            'time': _date(context, session.starts),
          }),
        ),
        if (session.ends case final end?)
          Text(context.tr('Ends: {time}', {'time': _date(context, end)})),
        Text(
          context.tr('Location: {location}', {'location': session.location}),
        ),
        Text(context.tr('Trainer: {name}', {'name': session.trainer['name']})),
        for (final (field, label) in [
          ('instructions', 'Instructions'),
          ('remarks', 'Remarks'),
        ])
          if ((data[field] as String).isNotEmpty)
            ListTile(
              contentPadding: EdgeInsets.zero,
              title: LocalizedText(label),
              subtitle: Text(data[field] as String),
            ),
        if (data['attendance_required'] == true)
          Text(
            context.tr('Attendance pending: {count}', {
              'count': context.number(data['attendance_outstanding'] as int),
            }),
          ),
        if (data['practical_required'] == true)
          Text(
            context.tr('Practical evaluations pending: {count}', {
              'count': context.number(data['practical_outstanding'] as int),
            }),
          ),
        if ((data['overlap_count'] as int) > 0)
          Text(
            context.tr('Overlapping sessions: {count}', {
              'count': context.number(data['overlap_count'] as int),
            }),
          ),
        Wrap(
          spacing: 8,
          children: [
            if (session.allows('edit'))
              OutlinedButton(
                onPressed: _busy
                    ? null
                    : () => context.push('$_root/${session.id}/edit'),
                child: LocalizedText(
                  session.allows('reschedule')
                      ? 'Edit or reschedule'
                      : 'Edit remarks',
                ),
              ),
            if (session.allows('complete'))
              OutlinedButton(
                onPressed: _busy ? null : () => _transition('COMPLETED'),
                child: const LocalizedText('Complete session'),
              ),
            if (session.allows('cancel'))
              OutlinedButton(
                onPressed: _busy ? null : () => _transition('CANCELLED'),
                child: const LocalizedText('Cancel session'),
              ),
          ],
        ),
        const Divider(),
        Text(
          context.tr('Participant roster ({count})', {
            'count': context.number(data['participant_count'] as int),
          }),
          style: Theme.of(context).textTheme.titleMedium,
        ),
        if (session.allows('add_participant'))
          TextButton(
            onPressed: _busy ? null : _addParticipant,
            child: const LocalizedText('Add participant'),
          ),
        _load(ref, physicalQuery('${session.id}/participants/', page: _page), (
          data,
        ) {
          final result = PhysicalPage.fromJson(data);
          return Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (result.items.isEmpty)
                const LocalizedText('No participants in this session.'),
              for (final participant in result.items)
                _participant(participant, session),
              if (_page > 1 || result.hasNext)
                _pager(result, _page, (page) => setState(() => _page = page)),
            ],
          );
        }),
      ],
    );
  }

  Widget _participant(PhysicalJson row, PhysicalSession session) {
    final auth = ref.watch(authControllerProvider);
    final attendance = row['attendance'] as String;
    final mayEvaluate =
        auth is AuthAuthenticated &&
        auth.identity.canAccessDevelopmentSection('practical-participants') &&
        row['can_evaluate_practical'] == true;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              '${row['employee_name']} · ${row['employee_code']}',
              style: Theme.of(context).textTheme.titleSmall,
            ),
            Text(
              context.tr('Attendance: {status}', {
                'status': _status(context, attendance),
              }),
            ),
            if (session.data['practical_required'] == true)
              Text(
                context.tr('Practical evaluation: {status}', {
                  'status': _status(
                    context,
                    row['practical_status'] as String? ?? 'PENDING',
                  ),
                }),
              ),
            Wrap(
              spacing: 8,
              children: [
                if (row['can_record_attendance'] == true)
                  for (final (value, label) in [
                    ('PRESENT', 'Mark present'),
                    ('ABSENT', 'Mark absent'),
                  ])
                    if (attendance != value)
                      TextButton(
                        onPressed: _busy
                            ? null
                            : () => _attendance(row, value, label),
                        child: LocalizedText(label),
                      ),
                if (mayEvaluate)
                  TextButton(
                    onPressed: _busy
                        ? null
                        : () async {
                            await context.push(
                              '/development/practical-participants/${row['id']}',
                            );
                            if (mounted) ref.invalidate(physicalDataProvider);
                          },
                    child: const LocalizedText('Practical evaluation'),
                  ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _transition(String status) => _act(() async {
    final complete = status == 'COMPLETED';
    final accepted = await _confirm(
      context,
      complete ? 'Complete this session?' : 'Cancel this session?',
      complete
          ? 'This closes scheduling and preserves the participant history.'
          : 'This closes the session and keeps it in session history.',
      complete ? 'Complete session' : 'Cancel session',
    );
    if (mounted && accepted) await _post('status/', {'status': status});
  });

  Future<void> _attendance(PhysicalJson row, String value, String label) =>
      _act(() async {
        final accepted = await _confirm(
          context,
          label,
          'Save this attendance for the selected participant?',
          'Save attendance',
        );
        if (mounted && accepted) {
          await _post('participants/${row['id']}/attendance/', {
            'attendance': value,
          });
        }
      });

  Future<void> _addParticipant() => _act(() async {
    final row = await _choose(
      context,
      'Add participant',
      '${widget.sessionId}/eligible-assignments/',
      (_, row) => '${row['employee_name']} · ${row['employee_code']}',
      searchable: true,
    );
    if (mounted && row != null) {
      await _post('participants/', {'assignment_id': row['id']});
    }
  });
}

typedef _OptionLabel = String Function(BuildContext context, PhysicalJson row);

Future<PhysicalJson?> _choose(
  BuildContext context,
  String title,
  String path,
  _OptionLabel label, {
  int? version,
  bool searchable = false,
}) => showDialog<PhysicalJson>(
  context: context,
  builder: (_) => _PhysicalOptionDialog(
    title: title,
    path: path,
    label: label,
    version: version,
    searchable: searchable,
  ),
);

class _PhysicalOptionDialog extends ConsumerStatefulWidget {
  const _PhysicalOptionDialog({
    required this.title,
    required this.path,
    required this.label,
    this.version,
    required this.searchable,
  });
  final String title, path;
  final _OptionLabel label;
  final int? version;
  final bool searchable;

  @override
  ConsumerState<_PhysicalOptionDialog> createState() =>
      _PhysicalOptionDialogState();
}

class _PhysicalOptionDialogState extends ConsumerState<_PhysicalOptionDialog> {
  int _page = 1;
  String? _search;

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: LocalizedText(widget.title),
    content: SizedBox(
      width: 420,
      height: 320,
      child: Column(
        children: [
          if (widget.searchable)
            TextField(
              maxLength: 100,
              textInputAction: TextInputAction.search,
              decoration: InputDecoration(
                labelText: context.tr('Search by employee name or code'),
                counterText: '',
              ),
              onSubmitted: (text) => setState(() {
                _search = text.trim();
                _page = 1;
              }),
            ),
          Expanded(
            child: _load(
              ref,
              physicalQuery(
                widget.path,
                page: _page,
                version: widget.version,
                search: _search,
              ),
              (data) {
                final result = PhysicalPage.fromJson(data);
                return ListView(
                  children: [
                    if (result.items.isEmpty)
                      const LocalizedText('No eligible options found.'),
                    for (final row in result.items)
                      ListTile(
                        title: Text(widget.label(context, row)),
                        onTap: () => Navigator.of(context).pop(row),
                      ),
                    if (_page > 1 || result.hasNext)
                      _pager(
                        result,
                        _page,
                        (page) => setState(() => _page = page),
                      ),
                  ],
                );
              },
            ),
          ),
        ],
      ),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.of(context).pop(),
        child: const LocalizedText('Back'),
      ),
    ],
  );
}

class PhysicalSessionEditorScreen extends ConsumerWidget {
  const PhysicalSessionEditorScreen({this.sessionId, super.key});
  final int? sessionId;

  @override
  Widget build(BuildContext context, WidgetRef ref) => Scaffold(
    appBar: AppBar(
      title: LocalizedText(
        sessionId == null ? 'Schedule a session' : 'Edit session',
      ),
    ),
    body: sessionId == null
        ? const _PhysicalEditor()
        : _load(ref, physicalQuery('$sessionId/'), (data) {
            final session = PhysicalSession.fromJson(data);
            return session.allows('edit')
                ? _PhysicalEditor(key: ValueKey(session.id), session: session)
                : const Center(
                    child: LocalizedText('This session is read-only.'),
                  );
          }),
  );
}

String _requestId() {
  final random = Random.secure();
  final bytes = List.generate(16, (_) => random.nextInt(256));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  final hex = bytes
      .map((byte) => byte.toRadixString(16).padLeft(2, '0'))
      .join();
  return '${hex.substring(0, 8)}-${hex.substring(8, 12)}-${hex.substring(12, 16)}-${hex.substring(16, 20)}-${hex.substring(20)}';
}

class _PhysicalEditor extends ConsumerStatefulWidget {
  const _PhysicalEditor({super.key, this.session});
  final PhysicalSession? session;

  @override
  ConsumerState<_PhysicalEditor> createState() => _PhysicalEditorState();
}

class _PhysicalEditorState extends ConsumerState<_PhysicalEditor> {
  final _form = GlobalKey<FormState>();
  late final TextEditingController _location, _instructions, _remarks;
  PhysicalJson? _versionOption, _trainer;
  DateTime? _starts, _ends;
  late String _id;
  bool _saving = false;
  String? _failure;

  @override
  void initState() {
    super.initState();
    final session = widget.session;
    _id = _requestId();
    _versionOption = session?.version;
    _trainer = session?.trainer;
    _starts = session?.starts;
    _ends = session?.ends;
    _location = TextEditingController(text: session?.location);
    _instructions = TextEditingController(
      text: session?.data['instructions'] as String?,
    );
    _remarks = TextEditingController(text: session?.data['remarks'] as String?);
  }

  @override
  void dispose() {
    _location.dispose();
    _instructions.dispose();
    _remarks.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    if (_saving || !_form.currentState!.validate()) return;
    final start = _starts;
    final end = _ends;
    final version = _versionOption;
    final trainer = _trainer;
    if (start == null ||
        version == null ||
        trainer == null ||
        (end != null && !end.isAfter(start))) {
      setState(
        () => _failure = start == null || version == null || trainer == null
            ? 'Select a training version, trainer and start time.'
            : 'End time must be after start time.',
      );
      return;
    }
    setState(() {
      _saving = true;
      _failure = null;
    });
    final session = widget.session;
    final fields = physicalScheduleFields(
      trainerId: trainer['id'] as int,
      starts: start,
      ends: end,
      location: _location.text,
      instructions: _instructions.text,
      remarks: _remarks.text,
    );
    if (session == null) {
      fields['training_version_id'] = version['id'];
      fields['request_id'] = _id;
    } else if (!session.allows('reschedule')) {
      // Keep the exact stored values when the server has frozen scheduling fields.
      fields['location'] = session.location;
      fields['instructions'] = session.data['instructions'];
    }
    try {
      final updated = await ref
          .read(physicalSessionRepositoryProvider)
          .request(
            session == null ? '' : '${session.id}/',
            method: session == null ? 'POST' : 'PUT',
            data: fields,
            language: ref.read(languageControllerProvider).language,
          );
      if (!mounted) return;
      ref.invalidate(physicalDataProvider);
      if (session != null && context.canPop()) {
        context.pop();
      } else {
        context.replace('$_root/${updated['id']}');
      }
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _failure = _error(error);
        // Validation errors cannot have committed a session. A timeout or
        // conflict retains the ID so a retry cannot create a duplicate.
        if (error is ApiError && error.statusCode == 400) _id = _requestId();
      });
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Future<void> _pickVersion() async {
    final option = await _choose(
      context,
      'Choose training version',
      'versions/',
      _version,
    );
    if (mounted && option != null) {
      setState(() {
        if (option['id'] != _versionOption?['id']) _trainer = null;
        _versionOption = option;
      });
    }
  }

  Future<void> _pickTrainer() async {
    final option = await _choose(
      context,
      'Choose trainer',
      'trainers/',
      (_, row) => row['name'] as String,
      version: _versionOption!['id'] as int,
    );
    if (mounted && option != null) setState(() => _trainer = option);
  }

  Future<void> _pickTime({required bool end}) async {
    final initial = (end ? _ends ?? _starts : _starts) ?? DateTime.now();
    final date = await showDatePicker(
      context: context,
      initialDate: initial,
      firstDate: DateTime(min(1900, initial.year)),
      lastDate: DateTime(max(2100, initial.year), 12, 31),
    );
    if (!mounted || date == null) return;
    final time = await showTimePicker(
      context: context,
      initialTime: TimeOfDay.fromDateTime(initial),
    );
    if (!mounted || time == null) return;
    final selected = DateTime(
      date.year,
      date.month,
      date.day,
      time.hour,
      time.minute,
    );
    setState(() {
      if (end) {
        _ends = selected;
      } else {
        _starts = selected;
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final newSession = widget.session == null;
    final scheduling = widget.session?.allows('reschedule') ?? true;
    return Form(
      key: _form,
      child: ListView(
        padding: AppSpacing.pagePadding,
        children: [
          if (_saving) const LinearProgressIndicator(),
          if (_failure case final failure?) LocalizedText(failure),
          ListTile(
            title: const LocalizedText('Training version'),
            subtitle: _versionOption == null
                ? null
                : Text(_version(context, _versionOption!)),
            trailing: newSession ? const Icon(Icons.chevron_right) : null,
            onTap: !_saving && newSession ? _pickVersion : null,
          ),
          ListTile(
            title: const LocalizedText('Trainer'),
            subtitle: _trainer == null
                ? null
                : Text(_trainer!['name'] as String),
            trailing: scheduling ? const Icon(Icons.chevron_right) : null,
            onTap: !_saving && scheduling && _versionOption != null
                ? _pickTrainer
                : null,
          ),
          for (final (end, date, label) in [
            (false, _starts, 'Start date and time'),
            (true, _ends, 'End date and time (optional)'),
          ])
            ListTile(
              title: LocalizedText(label),
              subtitle: date == null ? null : Text(_date(context, date)),
              onTap: !_saving && scheduling ? () => _pickTime(end: end) : null,
              trailing: end && date != null && !_saving && scheduling
                  ? IconButton(
                      tooltip: context.tr('Clear end time'),
                      icon: const Icon(Icons.clear),
                      onPressed: () => setState(() => _ends = null),
                    )
                  : null,
            ),
          TextFormField(
            controller: _location,
            enabled: !_saving && scheduling,
            maxLength: 200,
            decoration: InputDecoration(labelText: context.tr('Location')),
            validator: (value) => value == null || value.trim().isEmpty
                ? context.tr('Enter a location.')
                : null,
          ),
          TextFormField(
            controller: _instructions,
            enabled: !_saving && scheduling,
            maxLines: 3,
            decoration: InputDecoration(labelText: context.tr('Instructions')),
          ),
          TextFormField(
            controller: _remarks,
            enabled: !_saving,
            maxLines: 3,
            decoration: InputDecoration(labelText: context.tr('Remarks')),
          ),
          const SizedBox(height: 12),
          FilledButton(
            onPressed: _saving ? null : _save,
            child: LocalizedText(
              newSession ? 'Schedule a session' : 'Save changes',
            ),
          ),
        ],
      ),
    );
  }
}
