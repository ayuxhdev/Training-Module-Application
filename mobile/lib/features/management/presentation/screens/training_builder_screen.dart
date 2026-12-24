import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/localization/language_controller.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/data/repositories/management_repository.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';

typedef BuilderJson = Map<String, dynamic>;
typedef BuilderQuery = ({String path, int? page});

const trainingBuilderRoute = '/workspace/training/builder';
String _api(int id, [String section = '']) => 'versions/$id/builder/$section';
List<BuilderJson> _rows(Object? data) =>
    (data as List? ?? []).cast<BuilderJson>();

final trainingBuilderData = FutureProvider.autoDispose
    .family<BuilderJson, BuilderQuery>((ref, query) {
      final auth = ref.watch(authControllerProvider);
      if (auth is! AuthAuthenticated || !canUseTrainingBuilder(auth.identity)) {
        throw ApiError(
          message: 'You do not have permission for this builder action.',
          statusCode: 403,
        );
      }
      final token = CancelToken();
      ref.onDispose(token.cancel);
      final language = ref.watch(
        languageControllerProvider.select((state) => state.language),
      );
      return ref
          .watch(managementRepositoryProvider)
          .builderRequest(
            query.path,
            page: query.page,
            cancelToken: token,
            language: language,
          );
    }, retry: (_, _) => null);

bool _retryRequired(Object? error) =>
    error is ApiError &&
    error.statusCode == 401 &&
    error.code == 'authentication_retry_required';

bool _unauthorized(Object? error) =>
    error is ApiError && error.statusCode == 401;

String _error(Object error) =>
    switch (error is ApiError ? error.statusCode : null) {
      400 => 'Check the entered values and try again.',
      401 =>
        _retryRequired(error)
            ? (error as ApiError).message
            : 'Your session has ended. Sign in again to continue.',
      403 => 'You do not have permission for this builder action.',
      404 => 'This builder section is no longer available.',
      409 => 'The draft or translation changed. Refresh before trying again.',
      _ => 'Could not load or save training. Try again.',
    };

List<String> _messages(Object? value) => switch (value) {
  Map() => value.values.expand(_messages).toList(),
  List() => value.expand(_messages).toList(),
  String() when value.isNotEmpty => [value],
  _ => const [],
};

String _delivery(String type) => switch (type) {
  'PHYSICAL' => 'Physical',
  'HYBRID' => 'Hybrid',
  _ => 'Digital',
};

Widget _load(
  WidgetRef ref,
  String path,
  Widget Function(BuilderJson) builder, {
  int? page,
}) {
  final query = trainingBuilderData((path: path, page: page));
  return ref
      .watch(query)
      .when(
        data: builder,
        loading: () => const Center(child: CircularProgressIndicator()),
        error: (error, _) => Center(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              _Failure(error: error, onReload: () => ref.invalidate(query)),
              if (error is! ApiError || error.statusCode != 401)
                TextButton(
                  onPressed: () => ref.invalidate(query),
                  child: const LocalizedText('Retry'),
                ),
            ],
          ),
        ),
      );
}

Future<bool> _confirm(
  BuildContext context,
  String title,
  String message,
  String action,
) async =>
    await showDialog<bool>(
      context: context,
      builder: (dialog) => AlertDialog(
        scrollable: true,
        title: LocalizedText(title),
        content: LocalizedText(message),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(dialog).pop(false),
            child: const LocalizedText('Cancel'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(dialog).pop(true),
            child: LocalizedText(action),
          ),
        ],
      ),
    ) ??
    false;

Future<BuilderJson> _write(
  WidgetRef ref,
  String path,
  String method,
  BuilderJson data,
  CancelToken token,
) => ref
    .read(managementRepositoryProvider)
    .builderRequest(
      path,
      method: method,
      data: data,
      cancelToken: token,
      language: ref.read(languageControllerProvider).language,
    );

void _refreshBuilder(WidgetRef ref, int versionId) {
  ref.invalidate(trainingBuilderData);
  ref.invalidate(managedVersionDetailProvider(versionId));
  ref.invalidate(managedTrainingVersionsProvider);
  ref.invalidate(managedTrainingDetailProvider);
  ref.invalidate(managedTrainingsProvider);
  ref.invalidate(allTrainingVersionsProvider);
  ref.invalidate(assignableTrainingVersionsProvider);
  ref.invalidate(managementDashboardProvider);
}

class BuilderVersionDirectoryScreen extends ConsumerStatefulWidget {
  const BuilderVersionDirectoryScreen({super.key});

  @override
  ConsumerState<BuilderVersionDirectoryScreen> createState() =>
      _DirectoryState();
}

class _DirectoryState extends ConsumerState<BuilderVersionDirectoryScreen> {
  int _page = 1;

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const LocalizedText('Training builder')),
    body: _load(
      ref,
      'builder-versions/',
      (data) => ListView(
        padding: AppSpacing.pagePadding,
        children: [
          if (_rows(data['results']).isEmpty)
            const LocalizedText('No training versions available.'),
          for (final row in _rows(data['results']))
            ListTile(
              title: Text(row['title'] as String),
              subtitle: Text(
                '${row['training_title']} · ${context.statusLabel(row['status'] as String)}',
              ),
              trailing: const Icon(Icons.chevron_right),
              onTap: () {
                final auth = ref.read(authControllerProvider);
                final full =
                    auth is AuthAuthenticated && canViewVersions(auth.identity);
                context.push(
                  full
                      ? '/workspace/training/versions/${row['id']}'
                      : '$trainingBuilderRoute/${row['id']}',
                );
              },
            ),
          _pager(data, _page, (value) => setState(() => _page = value)),
        ],
      ),
      page: _page,
    ),
  );
}

Widget _pager(BuilderJson data, int page, ValueChanged<int> select) => Wrap(
  children: [
    if (page > 1)
      TextButton(
        onPressed: () => select(page - 1),
        child: const LocalizedText('Previous page'),
      ),
    if (data['next'] != null)
      TextButton(
        onPressed: () => select(page + 1),
        child: const LocalizedText('Next page'),
      ),
  ],
);

/// The same sections are embedded in version detail for authors and shown on
/// their own for accounts with only translation/checklist/feedback grants.
class TrainingBuilderSections extends ConsumerWidget {
  const TrainingBuilderSections({
    super.key,
    required this.versionId,
    this.standalone = false,
  });
  final int versionId;
  final bool standalone;

  @override
  Widget build(
    BuildContext context,
    WidgetRef ref,
  ) => _load(ref, _api(versionId), (data) {
    final route = '$trainingBuilderRoute/$versionId';
    final draft = data['status'] == 'DRAFT';
    final count = data['checklist_count'] as int?;
    final feedback = data['feedback_count'] as int?;
    final children = [
      ListTile(
        contentPadding: EdgeInsets.zero,
        title: standalone
            ? Text(data['title'] as String)
            : const LocalizedText('Training builder'),
        subtitle: Text(
          '${context.tr(_delivery(data['delivery_type'] as String))} · ${context.statusLabel(data['status'] as String)}',
        ),
      ),
      if (data['can_edit'] == true)
        _link(
          context,
          route,
          'settings',
          'Course and delivery settings',
          Icons.tune,
        ),
      if (data['has_online_content'] == true)
        const LocalizedText(
          'This physical draft still contains online curriculum. Choose Hybrid to keep it.',
        ),
      if (data['can_remove_online_content'] == true)
        _BuilderAction(
          versionId: versionId,
          action: 'remove-online-content',
          label: 'Remove online curriculum',
          question: 'Remove online curriculum from this draft?',
          explanation: 'This removes the draft modules, lessons, quizzes and final examination.',
          data: {'version_lock_token': data['version_lock_token']},
        ),
      if (data['can_configure_checklist'] == true)
        _link(
          context,
          route,
          'checklists',
          'Configure practical checklist',
          Icons.checklist,
          subtitle: count == null
              ? null
              : context.tr('{count} saved items', {
                  'count': context.number(count),
                }),
        ),
      if (data['can_configure_feedback'] == true)
        _link(
          context,
          route,
          'feedback',
          'Configure feedback',
          Icons.rate_review_outlined,
          subtitle: feedback == null
              ? null
              : context.tr('{count} saved items', {
                  'count': context.number(feedback),
                }),
        ),
      if (data['can_translate'] == true)
        _link(
          context,
          route,
          'translation',
          'Hindi translation',
          Icons.translate,
        ),
      if (data['can_preview'] == true)
        _link(
          context,
          route,
          'preview',
          'Preview training',
          Icons.preview_outlined,
        ),
      if (data['can_publish'] == true)
        _link(
          context,
          route,
          'readiness',
          'Review publication readiness',
          Icons.fact_check_outlined,
        ),
      if (data['can_clone'] == true)
        _BuilderAction(
          versionId: versionId,
          action: 'clone',
          label: 'Clone to a draft',
          question: 'Clone this training version?',
          explanation:
              'If this course already has a draft, that draft will open.',
        ),
      if (standalone && !draft)
        const LocalizedText('This version is read-only.'),
    ];
    return standalone
        ? ListView(padding: AppSpacing.pagePadding, children: children)
        : Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: children,
          );
  });

  Widget _link(
    BuildContext context,
    String route,
    String section,
    String title,
    IconData icon, {
    String? subtitle,
  }) => ListTile(
    contentPadding: EdgeInsets.zero,
    leading: Icon(icon),
    title: LocalizedText(title),
    subtitle: subtitle == null ? null : Text(subtitle),
    trailing: const Icon(Icons.chevron_right),
    onTap: () => context.push('$route/$section'),
  );
}

class TrainingBuilderSectionScreen extends ConsumerWidget {
  const TrainingBuilderSectionScreen({
    super.key,
    required this.versionId,
    required this.section,
  });
  final int versionId;
  final String section;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final title = switch (section) {
      'settings' => 'Course and delivery settings',
      'translation' => 'Hindi translation',
      'checklists' => 'Configure practical checklist',
      'feedback' => 'Configure feedback',
      'preview' => 'Preview training',
      'readiness' => 'Review publication readiness',
      _ => 'Training builder',
    };
    return Scaffold(
      appBar: AppBar(title: LocalizedText(title)),
      body: switch (section) {
        'settings' => _load(
          ref,
          _api(versionId),
          (data) => data['can_edit'] == true
              ? _SettingsEditor(versionId: versionId, data: data)
              : const Center(
                  child: LocalizedText('This version is read-only.'),
                ),
        ),
        'translation' => _load(
          ref,
          _api(versionId, 'translation/'),
          (data) => _TranslationEditor(
            key: ValueKey((
              data['revision'],
              data['source_digest'],
              data['status'],
            )),
            versionId: versionId,
            data: data,
          ),
        ),
        'checklists' ||
        'feedback' => _DeliveryQuestions(versionId: versionId, mode: section),
        'preview' => _load(
          ref,
          _api(versionId, 'preview/'),
          (data) => _Preview(data: data),
        ),
        'readiness' => _load(
          ref,
          _api(versionId, 'readiness/'),
          (data) => _Readiness(versionId: versionId, data: data),
        ),
        _ => TrainingBuilderSections(versionId: versionId, standalone: true),
      },
    );
  }
}

class _Readiness extends ConsumerWidget {
  const _Readiness({required this.versionId, required this.data});
  final int versionId;
  final BuilderJson data;

  @override
  Widget build(BuildContext context, WidgetRef ref) => ListView(
    padding: AppSpacing.pagePadding,
    children: [
      LocalizedText(
        data['ready'] == true
            ? 'Saved draft is ready for publication.'
            : 'Complete these checks before publishing.',
      ),
      for (final issue in _rows(data['issues'])) ...[
        LocalizedText(switch (issue['section']) {
          'assessments' => 'Assessment checks',
          'freeze' => 'Publishing requires permission to freeze the attached question revisions.',
          _ => 'Curriculum and delivery checks',
        }, style: Theme.of(context).textTheme.titleMedium),
        for (final message in _messages(issue['messages']))
          LocalizedText(message),
      ],
      TextButton.icon(
        onPressed: () => ref.invalidate(
          trainingBuilderData((
            path: _api(versionId, 'readiness/'),
            page: null,
          )),
        ),
        icon: const Icon(Icons.refresh),
        label: const LocalizedText('Refresh'),
      ),
      if (data['publication_revision'] case final String revision
          when data['ready'] == true && revision.isNotEmpty)
        _BuilderAction(
          versionId: versionId,
          action: 'publish',
          data: {'publication_revision': revision},
          label: 'Publish training',
          question: 'Publish this version?',
          explanation: 'Publishing locks the version. Existing assignments keep their original version.',
        ),
    ],
  );
}

class _BuilderAction extends ConsumerStatefulWidget {
  const _BuilderAction({
    required this.versionId,
    required this.action,
    required this.label,
    required this.question,
    required this.explanation,
    this.data = const {},
  });
  final int versionId;
  final String action, label, question, explanation;
  final BuilderJson data;

  @override
  ConsumerState<_BuilderAction> createState() => _BuilderActionState();
}

class _BuilderActionState extends ConsumerState<_BuilderAction> {
  CancelToken? _request;
  Object? _failure;

  @override
  void dispose() {
    _request?.cancel();
    super.dispose();
  }

  Future<void> _reload() async {
    final section = switch (widget.action) {
      'publish' => 'readiness/',
      'translation/approve' => 'translation/',
      _ => '',
    };
    final query = trainingBuilderData((
      path: _api(widget.versionId, section),
      page: null,
    ));
    ref.invalidate(query);
    try {
      await ref.read(query.future);
      if (mounted) setState(() => _failure = null);
    } catch (_) {
      // The section displays the read failure. Keep the write blocked until
      // the current status is fetched successfully.
    }
  }

  Future<void> _submit() async {
    final account = managementAccount(ref.read(authControllerProvider));
    if (account == null ||
        !await _confirm(
          context,
          widget.question,
          widget.explanation,
          widget.label,
        ) ||
        !mounted ||
        account != managementAccount(ref.read(authControllerProvider)) ||
        _request != null) {
      return;
    }
    final request = CancelToken();
    setState(() {
      _request = request;
      _failure = null;
    });
    try {
      final response = await _write(
        ref,
        _api(widget.versionId, '${widget.action}/'),
        'POST',
        widget.data,
        request,
      );
      if (!mounted ||
          account != managementAccount(ref.read(authControllerProvider))) {
        return;
      }
      _refreshBuilder(ref, widget.versionId);
      if (widget.action == 'clone') {
        final version = response['version'] as BuilderJson;
        context.push('/workspace/training/versions/${version['id']}');
      } else if (widget.action == 'publish') {
        if (context.canPop()) {
          context.pop();
        } else {
          context.go('/workspace/training/versions/${widget.versionId}');
        }
      }
    } catch (error) {
      if (mounted &&
          account == managementAccount(ref.read(authControllerProvider))) {
        setState(() => _failure = error);
      }
    } finally {
      if (mounted) setState(() => _request = null);
    }
  }

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      if (_failure case final failure?)
        _Failure(error: failure, onReload: _reload),
      FilledButton(
        onPressed: _request == null && !_unauthorized(_failure)
            ? _submit
            : null,
        child: LocalizedText(widget.label),
      ),
      if (_request != null) const LinearProgressIndicator(),
    ],
  );
}

class _Failure extends ConsumerWidget {
  const _Failure({required this.error, this.onReload});
  final Object error;
  final VoidCallback? onReload;

  @override
  Widget build(BuildContext context, WidgetRef ref) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      LocalizedText(_error(error)),
      if (error case ApiError(
        statusCode: 400,
        :final details,
        :final message,
      )) ...[
        for (final fieldMessage in _messages(details))
          LocalizedText(fieldMessage),
        if (_messages(details).isEmpty &&
            message != 'Invalid input.' &&
            message != context.tr('Invalid input.') &&
            message != 'An API error occurred.')
          LocalizedText(message),
      ],
      if (_retryRequired(error) && onReload != null)
        TextButton(
          onPressed: onReload,
          child: const LocalizedText('Reload current status'),
        ),
      if (error case ApiError(statusCode: 401) when !_retryRequired(error))
        TextButton(
          onPressed: () => ref.read(authControllerProvider.notifier).logout(),
          child: const LocalizedText('Sign in'),
        ),
    ],
  );
}

class _Preview extends StatelessWidget {
  const _Preview({required this.data});
  final BuilderJson data;

  @override
  Widget build(BuildContext context) => ListView(
    padding: AppSpacing.pagePadding,
    children: [
      Text(
        data['title'] as String,
        style: Theme.of(context).textTheme.headlineSmall,
      ),
      const LocalizedText('Learner preview'),
      if (data['description'] case final String description
          when description.isNotEmpty)
        Text(description),
      if (data['learning_objectives'] case final String objectives
          when objectives.isNotEmpty) ...[
        const LocalizedText('Learning objectives'),
        Text(objectives),
      ],
      if (data['delivery_type'] != 'DIGITAL') ...[
        if ((data['physical_delivery_notes'] as String).isNotEmpty) ...[
          const LocalizedText('Physical training instructions'),
          Text(data['physical_delivery_notes'] as String),
        ],
        if (data['attendance_required'] == true)
          const LocalizedText('Attendance required'),
        if ((data['practical_evaluation_criteria'] as String).isNotEmpty) ...[
          const LocalizedText('Practical evaluation criteria'),
          Text(data['practical_evaluation_criteria'] as String),
        ],
      ],
      for (final module in _rows(data['modules']))
        ExpansionTile(
          title: Text(module['title'] as String),
          children: [
            if ((module['description'] as String).isNotEmpty)
              Text(module['description'] as String),
            for (final lesson in _rows(module['lessons']))
              ListTile(
                title: Text(lesson['title'] as String),
                subtitle: lesson['content_type'] == 'VIDEO'
                    ? LocalizedText(
                        lesson['has_video'] == true
                            ? 'Protected video attached'
                            : 'No video attached',
                      )
                    : Text(lesson['body'] as String),
              ),
            if (module['quiz'] case final BuilderJson quiz) _assessment(quiz),
          ],
        ),
      if (data['final_assessment'] case final BuilderJson finalExam)
        _assessment(finalExam),
      if (_rows(data['modules']).isEmpty && data['delivery_type'] != 'PHYSICAL')
        const LocalizedText('No modules saved yet.'),
    ],
  );

  Widget _assessment(BuilderJson item) => ExpansionTile(
    title: Text(item['title'] as String),
    subtitle: item['is_required'] is bool
        ? LocalizedText(item['is_required'] == true ? 'Required' : 'Optional')
        : null,
    children: [
      for (final question in _rows(item['questions']))
        ListTile(
          title: Text(question['prompt'] as String? ?? ''),
          subtitle: Text(
            _rows(question['options'])
                .map((option) => option['text'])
                .join('\n'),
          ),
        ),
    ],
  );
}

typedef _FormBody = List<Widget> Function(
  BuildContext,
  BuilderJson,
  void Function(String, Object?),
);

class _BuilderForm extends ConsumerStatefulWidget {
  const _BuilderForm({
    super.key,
    required this.versionId,
    required this.path,
    required this.method,
    required this.initial,
    required this.body,
    required this.payload,
    this.afterSave,
  });
  final int versionId;
  final String path, method;
  final BuilderJson initial;
  final _FormBody body;
  final BuilderJson Function(BuilderJson values) payload;
  final VoidCallback? afterSave;

  @override
  ConsumerState<_BuilderForm> createState() => _FormState();
}

class _FormState extends ConsumerState<_BuilderForm> {
  final _form = GlobalKey<FormState>();
  late final BuilderJson _values = {...widget.initial};
  late final String? _account = managementAccount(
    ref.read(authControllerProvider),
  );
  CancelToken? _request;
  Object? _failure;
  bool _discarding = false;
  bool _saved = false;

  bool get _dirty => !_saved && !mapEquals(widget.initial, _values);

  @override
  void dispose() {
    _request?.cancel();
    super.dispose();
  }

  Future<void> _leave({bool reload = false}) async {
    if (_request != null || _discarding) return;
    _discarding = true;
    final confirmed = await _confirm(
      context,
      'Discard changes?',
      'Your unsaved builder changes will be lost.',
      'Discard',
    );
    _discarding = false;
    if (mounted && confirmed) {
      if (reload) _refreshBuilder(ref, widget.versionId);
      if (context.canPop()) {
        context.pop();
      } else {
        context.go('$trainingBuilderRoute/${widget.versionId}');
      }
    }
  }

  Future<void> _save() async {
    if (_request != null ||
        !_form.currentState!.validate() ||
        _account != managementAccount(ref.read(authControllerProvider))) {
      return;
    }
    final request = CancelToken();
    setState(() {
      _request = request;
      _failure = null;
    });
    try {
      await _write(
        ref,
        widget.path,
        widget.method,
        widget.payload(_values),
        request,
      );
      if (!mounted ||
          _account != managementAccount(ref.read(authControllerProvider))) {
        return;
      }
      setState(() => _saved = true);
      if (widget.afterSave == null && context.canPop()) context.pop();
      widget.afterSave?.call();
      if (mounted) _refreshBuilder(ref, widget.versionId);
    } catch (error) {
      if (mounted &&
          _account == managementAccount(ref.read(authControllerProvider))) {
        setState(() => _failure = error);
      }
    } finally {
      if (mounted) setState(() => _request = null);
    }
  }

  @override
  Widget build(BuildContext context) {
    ref.listen(authControllerProvider, (_, next) {
      if (managementAccount(next) != _account) _request?.cancel();
    });
    return PopScope(
      canPop: !_dirty && _request == null,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) _leave();
      },
      child: Form(
        key: _form,
        child: ListView(
          padding: AppSpacing.pagePadding,
          children: [
            if (_failure case final failure?)
              _Failure(error: failure, onReload: () => _leave(reload: true)),
            if (_request != null) const LinearProgressIndicator(),
            AbsorbPointer(
              absorbing: _request != null,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: widget.body(
                  context,
                  _values,
                  (key, value) => setState(() {
                    _saved = false;
                    _values[key] = value;
                  }),
                ),
              ),
            ),
            const SizedBox(height: 12),
            FilledButton(
              onPressed:
                  _request == null &&
                      !(_failure is ApiError &&
                          (_failure as ApiError).statusCode == 401)
                  ? _save
                  : null,
              child: const LocalizedText('Save changes'),
            ),
          ],
        ),
      ),
    );
  }
}

Widget _field(
  BuildContext context,
  BuilderJson values,
  void Function(String, Object?) update,
  String key,
  String label, {
  int? limit,
  bool required = false,
  int lines = 1,
  bool decimal = false,
  String? source,
}) => Padding(
  padding: const EdgeInsets.only(bottom: 10),
  child: TextFormField(
    key: ValueKey(key),
    initialValue: values[key]?.toString() ?? '',
    decoration: InputDecoration(
      labelText: context.tr(label),
      helperText: source,
      helperMaxLines: 4,
    ),
    maxLength: limit,
    minLines: lines,
    maxLines: lines == 1 ? 1 : 6,
    keyboardType: decimal
        ? const TextInputType.numberWithOptions(decimal: true)
        : null,
    validator: (value) {
      final text = value?.trim() ?? '';
      if (required && text.isEmpty) return context.tr('Enter a value.');
      if (decimal &&
          text.isNotEmpty &&
          !RegExp(r'^[0-9]+(\.[0-9]{1,2})?$').hasMatch(text)) {
        return context.tr('Enter a number with up to two decimal places.');
      }
      return null;
    },
    onChanged: (value) => update(key, value),
  ),
);

class _SettingsEditor extends StatelessWidget {
  const _SettingsEditor({required this.versionId, required this.data});
  final int versionId;
  final BuilderJson data;

  @override
  Widget build(BuildContext context) {
    final version = data['settings'] as BuilderJson;
    final course = data['course_settings'] as BuilderJson?;
    return _BuilderForm(
      key: ValueKey(data['version_lock_token']),
      versionId: versionId,
      path: _api(versionId),
      method: 'PATCH',
      initial: {...version, ...?course},
      payload: (values) => {
        'version_lock_token': data['version_lock_token'],
        'version': {
          for (final key in version.keys)
            if (version[key] != values[key])
              key: key.endsWith('_marks') && values[key] == ''
                  ? null
                  : values[key],
        },
        if (course != null &&
            course.keys.any((key) => course[key] != values[key]))
          'training': {
            for (final key in course.keys)
              if (course[key] != values[key]) key: values[key],
          },
      },
      body: (context, values, update) {
        final physical = values['delivery_type'] != 'DIGITAL';
        final selected = (values['target_job_role_ids'] as List? ?? [])
            .cast<int>();
        return [
          _field(
            context,
            values,
            update,
            'title',
            'Training title',
            required: true,
            limit: 200,
          ),
          _field(
            context,
            values,
            update,
            'description',
            'Training description',
            lines: 2,
          ),
          _field(
            context,
            values,
            update,
            'learning_objectives',
            'Learning objectives',
            lines: 2,
          ),
          _field(
            context,
            values,
            update,
            'change_summary',
            'Change summary',
            lines: 2,
          ),
          DropdownButtonFormField<String>(
            initialValue: values['delivery_type'] as String,
            decoration: InputDecoration(labelText: context.tr('Delivery mode')),
            items: [
              for (final type in ['DIGITAL', 'PHYSICAL', 'HYBRID'])
                DropdownMenuItem(
                  value: type,
                  child: LocalizedText(_delivery(type)),
                ),
            ],
            onChanged: (value) => update('delivery_type', value),
          ),
          if (physical) ...[
            _field(
              context,
              values,
              update,
              'physical_delivery_notes',
              'Physical training instructions',
              lines: 2,
            ),
            SwitchListTile(
              contentPadding: EdgeInsets.zero,
              title: const LocalizedText('Attendance required'),
              value: values['attendance_required'] == true,
              onChanged: (value) => update('attendance_required', value),
            ),
            _field(
              context,
              values,
              update,
              'practical_evaluation_criteria',
              'Practical evaluation criteria',
              lines: 2,
            ),
            _field(
              context,
              values,
              update,
              'practical_maximum_marks',
              'Practical maximum marks',
              decimal: true,
            ),
            _field(
              context,
              values,
              update,
              'practical_passing_marks',
              'Practical passing marks',
              decimal: true,
            ),
          ],
          if (course != null) ...[
            const SizedBox(height: 12),
            _field(context, values, update, 'category', 'Category', limit: 120),
            const LocalizedText('Target job roles'),
            for (final role in _rows(data['role_options']))
              CheckboxListTile(
                contentPadding: EdgeInsets.zero,
                title: Text(role['name'] as String),
                value: selected.contains(role['id']),
                onChanged: (checked) => update(
                  'target_job_role_ids',
                  checked == true
                      ? [...selected, role['id'] as int]
                      : selected.where((id) => id != role['id']).toList(),
                ),
              ),
          ],
        ];
      },
    );
  }
}

class _TranslationEditor extends ConsumerWidget {
  const _TranslationEditor({
    super.key,
    required this.versionId,
    required this.data,
  });
  final int versionId;
  final BuilderJson data;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final rows = _rows(data['rows']);
    final heading = LocalizedText(switch (data['status']) {
      'APPROVED' => 'Translation approved',
      'STALE' => 'English content changed',
      'DRAFT' => 'Translation draft',
      _ => 'Translation not started',
    });
    final approval = _BuilderAction(
      versionId: versionId,
      action: 'translation/approve',
      label: 'Approve Hindi translation',
      question: 'Approve this Hindi translation?',
      explanation:
          'Confirm that the Hindi text matches the saved English content.',
      data: {'revision': data['revision']},
    );
    if (data['can_edit'] != true) {
      return ListView(
        padding: AppSpacing.pagePadding,
        children: [
          heading,
          if (data['complete'] != true)
            const LocalizedText('Some Hindi fields are incomplete.'),
          if (data['can_approve'] == true) approval,
          for (final row in rows)
            ListTile(
              title: Text(row['label'] as String),
              subtitle: Text('${row['source']}\n${row['text']}'),
            ),
        ],
      );
    }
    return _BuilderForm(
      versionId: versionId,
      path: _api(versionId, 'translation/'),
      method: 'PUT',
      initial: {for (final row in rows) row['key'] as String: row['text']},
      payload: (values) => {
        'content': values,
        'revision': data['revision'],
        'source_digest': data['source_digest'],
      },
      afterSave: () {},
      body: (context, values, update) => [
        heading,
        if (data['complete'] != true)
          const LocalizedText('Some Hindi fields are incomplete.'),
        if (data['can_approve'] == true &&
            rows.every((row) => row['text'] == values[row['key']]))
          approval,
        for (final row in rows) ...[
          const SizedBox(height: 8),
          SelectableText(row['source'] as String),
          _field(
            context,
            values,
            update,
            row['key'] as String,
            row['label'] as String,
            limit: row['max_length'] as int,
            lines: (row['max_length'] as int) > 200 ? 2 : 1,
          ),
        ],
      ],
    );
  }
}

class _DeliveryQuestions extends ConsumerStatefulWidget {
  const _DeliveryQuestions({required this.versionId, required this.mode});
  final int versionId;
  final String mode;

  @override
  ConsumerState<_DeliveryQuestions> createState() => _DeliveryQuestionsState();
}

class _DeliveryQuestionsState extends ConsumerState<_DeliveryQuestions> {
  int _page = 1;
  String get _path => _api(widget.versionId, 'config/${widget.mode}/');
  bool get _checklist => widget.mode == 'checklists';

  Future<void> _edit(BuilderJson row) => Navigator.of(context).push<void>(
    MaterialPageRoute(
      builder: (context) {
        final id = row['id'];
        return Scaffold(
          appBar: AppBar(
            title: LocalizedText(
              _checklist ? 'Checklist criterion' : 'Feedback question',
            ),
          ),
          body: _BuilderForm(
            versionId: widget.versionId,
            path: id == null ? _path : '$_path$id/',
            method: id == null ? 'POST' : 'PATCH',
            initial: {...row}..remove('id'),
            payload: (values) {
              final rated = values['kind'] == 'RATING';
              return {
                ...values,
                'maximum_rating': rated ? values['maximum_rating'] : null,
                if (_checklist)
                  'minimum_rating': rated && values['minimum_rating'] != ''
                      ? values['minimum_rating']
                      : null,
              };
            },
            body: (context, values, update) => [
              _field(
                context,
                values,
                update,
                'position',
                'Position',
                required: true,
                decimal: true,
              ),
              _field(
                context,
                values,
                update,
                'prompt',
                'English prompt',
                required: true,
                limit: 250,
              ),
              _field(
                context,
                values,
                update,
                'prompt_hi',
                'Hindi prompt',
                limit: 250,
              ),
              DropdownButtonFormField<String>(
                initialValue: values['kind'] as String,
                decoration: InputDecoration(
                  labelText: context.tr('Response type'),
                ),
                items: [
                  if (_checklist)
                    const DropdownMenuItem(
                      value: 'COMPLETION',
                      child: LocalizedText('Completed or not completed'),
                    ),
                  const DropdownMenuItem(
                    value: 'RATING',
                    child: LocalizedText('Rating'),
                  ),
                  DropdownMenuItem(
                    value: 'OBSERVATION',
                    child: LocalizedText(
                      _checklist ? 'Evaluator observation' : 'Written response',
                    ),
                  ),
                ],
                onChanged: (value) => update('kind', value),
              ),
              if (values['kind'] == 'RATING') ...[
                _field(
                  context,
                  values,
                  update,
                  'maximum_rating',
                  'Maximum rating',
                  decimal: true,
                  required: true,
                ),
                if (_checklist)
                  _field(
                    context,
                    values,
                    update,
                    'minimum_rating',
                    'Minimum qualifying rating',
                    decimal: true,
                  ),
              ],
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const LocalizedText('Required response'),
                value: values['required'] == true,
                onChanged: (value) => update('required', value),
              ),
            ],
          ),
        );
      },
    ),
  );

  @override
  Widget build(BuildContext context) => _load(
    ref,
    _path,
    (data) => ListView(
      padding: AppSpacing.pagePadding,
      children: [
        FilledButton.icon(
          onPressed: () => _edit({
            'kind': _checklist ? 'COMPLETION' : 'OBSERVATION',
            'position': 1,
          }),
          icon: const Icon(Icons.add),
          label: LocalizedText(
            _checklist ? 'Add criterion' : 'Add feedback question',
          ),
        ),
        if (_rows(data['results']).isEmpty)
          const LocalizedText('No items configured.'),
        for (final row in _rows(data['results']))
          ListTile(
            title: Text(row['prompt'] as String),
            subtitle: (row['prompt_hi'] as String).isEmpty
                ? null
                : Text(row['prompt_hi'] as String),
            leading: Text(context.number(row['position'] as int)),
            trailing: const Icon(Icons.edit_outlined),
            onTap: () => _edit(row),
          ),
        _pager(data, _page, (value) => setState(() => _page = value)),
      ],
    ),
    page: _page,
  );
}
