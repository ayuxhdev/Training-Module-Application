import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/localization/language_controller.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/development/data/development_repository.dart';

import 'development_formatting.dart';

class TrainingRequestForm extends StatefulWidget {
  const TrainingRequestForm({super.key});

  @override
  State<TrainingRequestForm> createState() => _TrainingRequestFormState();
}

class _TrainingRequestFormState extends State<TrainingRequestForm> {
  int? _employee;
  int? _training;
  final _title = TextEditingController();
  final _justification = TextEditingController();

  @override
  void dispose() {
    _title.dispose();
    _justification.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => ListView(
    padding: const EdgeInsets.all(AppSpacing.md),
    children: [
      _RecordPicker(
        label: 'Employee',
        path: 'request-subjects',
        onSelected: (id) => setState(() => _employee = id),
      ),
      _RecordPicker(
        label: 'Training',
        path: 'request-training',
        onSelected: (id) => setState(() => _training = id),
      ),
      if (_training == null)
        _field(
          context,
          _title,
          'Requested course or development need',
          length: 160,
        ),
      _field(context, _justification, 'Business justification'),
      _WriteAction(
        path: 'requests',
        label: 'Send training request',
        buildPayload: () =>
            _employee == null ||
                _justification.text.trim().isEmpty ||
                (_training == null && _title.text.trim().isEmpty)
            ? null
            : {
                'employee_id': _employee,
                if (_training != null) 'training_id': _training,
                if (_training == null) 'requested_title': _title.text.trim(),
                'justification': _justification.text.trim(),
              },
        onSaved: () {
          if (context.canPop()) {
            context.pop(true);
          } else {
            context.go('/development/requests');
          }
        },
      ),
    ],
  );
}

class RequestReviewForm extends StatefulWidget {
  const RequestReviewForm({
    required this.path,
    required this.record,
    super.key,
  });

  final String path;
  final DevelopmentJson record;

  @override
  State<RequestReviewForm> createState() => _RequestReviewFormState();
}

class _RequestReviewFormState extends State<RequestReviewForm> {
  final _reason = TextEditingController();
  bool _approve = true;
  int? _training;
  DateTime? _dueDate;

  @override
  void dispose() {
    _reason.dispose();
    super.dispose();
  }

  Future<void> _chooseDate() async {
    final today = DateUtils.dateOnly(DateTime.now());
    final chosen = await showDatePicker(
      context: context,
      initialDate: _dueDate ?? today,
      firstDate: today,
      lastDate: DateTime(today.year + 10),
    );
    if (mounted && chosen != null) setState(() => _dueDate = chosen);
  }

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      DropdownButtonFormField<bool>(
        initialValue: _approve,
        decoration: InputDecoration(labelText: context.tr('Decision')),
        items: const [
          DropdownMenuItem(value: true, child: LocalizedText('Approve')),
          DropdownMenuItem(value: false, child: LocalizedText('Reject')),
        ],
        onChanged: (value) => setState(() => _approve = value ?? true),
      ),
      if (_approve && widget.record['training_id'] == null)
        _RecordPicker(
          label: 'Training',
          path: 'request-training',
          onSelected: (id) => setState(() => _training = id),
        ),
      if (_approve &&
          (_training != null || widget.record['training_id'] != null))
        Wrap(
          spacing: AppSpacing.sm,
          children: [
            OutlinedButton(
              onPressed: _chooseDate,
              child: _dueDate == null
                  ? const LocalizedText('Choose deadline')
                  : Text(
                      MaterialLocalizations.of(context)
                          .formatMediumDate(_dueDate!),
                    ),
            ),
            if (_dueDate != null)
              TextButton(
                onPressed: () => setState(() => _dueDate = null),
                child: const LocalizedText('Clear deadline'),
              ),
          ],
        ),
      _field(context, _reason, 'Decision reason'),
      _WriteAction(
        path: widget.path,
        label: 'Save decision',
        buildPayload: () => _reason.text.trim().isEmpty
            ? null
            : {
                'approve': _approve,
                'reason': _reason.text.trim(),
                if (_approve && _training != null) 'training_id': _training,
                if (_approve && _dueDate != null)
                  'due_date': developmentIsoDate(_dueDate!),
              },
      ),
    ],
  );
}

class FollowupForm extends StatefulWidget {
  const FollowupForm({required this.path, required this.record, super.key});

  final String path;
  final DevelopmentJson record;

  @override
  State<FollowupForm> createState() => _FollowupFormState();
}

class _FollowupFormState extends State<FollowupForm> {
  final _observations = TextEditingController();
  final _recommendation = TextEditingController();
  String? _action;

  @override
  void dispose() {
    _observations.dispose();
    _recommendation.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final actions = {
      if (widget.record['may_complete'] == true)
        'complete': 'Complete follow-up',
      if (widget.record['may_cancel'] == true) 'cancel': 'Cancel follow-up',
    };
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        DropdownButtonFormField<String>(
          initialValue: _action,
          decoration: InputDecoration(labelText: context.tr('Decision')),
          items: [
            for (final entry in actions.entries)
              DropdownMenuItem(
                value: entry.key,
                child: LocalizedText(entry.value),
              ),
          ],
          onChanged: (value) => setState(() => _action = value),
        ),
        _field(
          context,
          _observations,
          'Review observations or cancellation reason',
        ),
        if (_action == 'complete')
          _field(context, _recommendation, 'Additional recommendation'),
        _WriteAction(
          path: widget.path,
          label: 'Save follow-up',
          buildPayload: () =>
              _action == null || _observations.text.trim().isEmpty
              ? null
              : {
                  'action': _action,
                  'observations': _observations.text.trim(),
                  if (_action == 'complete')
                    'recommendation': _recommendation.text.trim(),
                },
        ),
      ],
    );
  }
}

class DeliveryResponseForm extends StatefulWidget {
  const DeliveryResponseForm({
    required this.path,
    required this.record,
    required this.practical,
    super.key,
  });

  final String path;
  final DevelopmentJson record;
  final bool practical;

  @override
  State<DeliveryResponseForm> createState() => _DeliveryResponseFormState();
}

class _DeliveryResponseFormState extends State<DeliveryResponseForm> {
  late final _answers = Map<String, Object?>.from(
    widget.record['answers'] as Map? ?? const {},
  );
  late final _marks = TextEditingController(
    text: developmentText(widget.record['marks_obtained']),
  );
  late final _remarks = TextEditingController(
    text: developmentText(widget.record['remarks']),
  );
  bool _finalize = false;

  @override
  void dispose() {
    _marks.dispose();
    _remarks.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final questions = developmentRows(
      widget.record,
      widget.practical ? 'criteria' : 'questions',
    );
    if (!widget.practical && questions.isEmpty) {
      return const LocalizedText(
        'Feedback is unavailable for this training version.',
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (!widget.practical)
          const LocalizedText(
            'Feedback is optional. Authorized reviewers can see your name and responses.',
          ),
        for (final question in questions) _question(context, question),
        if (widget.practical) ...[
          _field(context, _marks, 'Awarded marks', length: 12, numeric: true),
          _field(context, _remarks, 'Evaluator remarks'),
          CheckboxListTile(
            contentPadding: EdgeInsets.zero,
            value: _finalize,
            title: const LocalizedText('Finalize practical evaluation'),
            onChanged: (value) => setState(() => _finalize = value ?? false),
          ),
        ],
        _WriteAction(
          path: widget.path,
          label: widget.practical
              ? 'Save practical evaluation'
              : 'Submit feedback',
          buildPayload: () {
            final answers = Map<String, Object?>.of(_answers)
              ..removeWhere(
                (_, value) =>
                    value == null || (value is String && value.trim().isEmpty),
              );
            if ((!widget.practical || _finalize) &&
                questions.any(
                  (item) =>
                      item['required'] == true &&
                      !answers.containsKey(item['id'].toString()),
                )) {
              return null;
            }
            if (!widget.practical) return {'answers': answers};
            return {
              'checklist_answers': answers,
              'marks_obtained': _marks.text.trim().isEmpty
                  ? null
                  : _marks.text.trim(),
              'remarks': _remarks.text.trim(),
              'finalize': _finalize,
            };
          },
        ),
      ],
    );
  }

  Widget _question(BuildContext context, DevelopmentJson question) {
    final id = question['id'].toString();
    final prompt = developmentText(question['prompt']);
    final label = question['required'] == true
        ? '$prompt (${context.tr('Required')})'
        : prompt;
    final choices = switch (question['kind']) {
      'COMPLETION' => <Object, String>{
        true: context.tr('Completed'),
        false: context.tr('Not completed'),
      },
      'RATING' => <Object, String>{
        for (
          var value = widget.practical ? 0 : 1;
          value <= (question['maximum_rating'] as int? ?? 0);
          value++
        )
          value: context.number(value),
      },
      _ => const <Object, String>{},
    };
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: AppSpacing.sm),
      child: choices.isNotEmpty
          ? DropdownButtonFormField<Object>(
              initialValue: choices.containsKey(_answers[id])
                  ? _answers[id]
                  : null,
              isExpanded: true,
              decoration: InputDecoration(labelText: label),
              items: [
                DropdownMenuItem<Object>(
                  child: Text(context.tr('No response')),
                ),
                for (final item in choices.entries)
                  DropdownMenuItem(value: item.key, child: Text(item.value)),
              ],
              onChanged: (value) => _answers[id] = value,
            )
          : TextFormField(
              initialValue: developmentText(_answers[id]),
              decoration: InputDecoration(
                labelText: label,
                alignLabelWithHint: true,
              ),
              maxLength: 2000,
              minLines: 2,
              maxLines: 5,
              onChanged: (value) => _answers[id] = value,
            ),
    );
  }
}

Widget _field(
  BuildContext context,
  TextEditingController controller,
  String label, {
  int length = 4000,
  bool numeric = false,
}) => Padding(
  padding: const EdgeInsets.symmetric(vertical: AppSpacing.sm),
  child: TextField(
    controller: controller,
    maxLength: length,
    minLines: 1,
    maxLines: numeric ? 1 : 4,
    keyboardType: numeric
        ? const TextInputType.numberWithOptions(decimal: true)
        : TextInputType.multiline,
    decoration: InputDecoration(
      labelText: context.tr(label),
      alignLabelWithHint: true,
    ),
  ),
);

class _RecordPicker extends ConsumerStatefulWidget {
  const _RecordPicker({
    required this.label,
    required this.path,
    required this.onSelected,
  });

  final String label;
  final String path;
  final ValueChanged<int?> onSelected;

  @override
  ConsumerState<_RecordPicker> createState() => _RecordPickerState();
}

class _RecordPickerState extends ConsumerState<_RecordPicker> {
  int? _selected;
  DevelopmentJson? _selectedItem;
  String _search = '';

  @override
  Widget build(BuildContext context) {
    final provider = developmentDataProvider(
      developmentQuery(widget.path, search: _search),
    );
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: AppSpacing.sm),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          TextField(
            textInputAction: TextInputAction.search,
            decoration: InputDecoration(
              labelText: context.tr(widget.label),
              hintText: context.tr('Type a name and press Search'),
            ),
            onSubmitted: (value) => setState(() => _search = value.trim()),
          ),
          ref
              .watch(provider)
              .when(
                loading: () => const LinearProgressIndicator(),
                error: (error, _) => developmentError(
                  context,
                  error,
                  onRetry: () => ref.invalidate(provider),
                ),
                data: (result) {
                  final rows = developmentRows(
                    result,
                    'results',
                  ).where((row) => row['id'] is int).toList();
                  final selected = _selectedItem;
                  if (selected != null &&
                      !rows.any((row) => row['id'] == selected['id'])) {
                    rows.insert(0, selected);
                  }
                  return DropdownButtonFormField<int>(
                    key: ValueKey(_search),
                    initialValue: _selected,
                    isExpanded: true,
                    decoration: InputDecoration(
                      labelText: context.tr(widget.label),
                    ),
                    items: [
                      const DropdownMenuItem<int>(child: LocalizedText('None')),
                      for (final row in rows)
                        DropdownMenuItem(
                          value: row['id'] as int,
                          child: Text(
                            developmentText(row['title']),
                            overflow: TextOverflow.ellipsis,
                          ),
                        ),
                    ],
                    onChanged: (id) {
                      final item = id == null
                          ? null
                          : rows.firstWhere((row) => row['id'] == id);
                      setState(() {
                        _selected = id;
                        _selectedItem = item;
                      });
                      widget.onSelected(id);
                    },
                  );
                },
              ),
        ],
      ),
    );
  }
}

class _WriteAction extends ConsumerStatefulWidget {
  const _WriteAction({
    required this.path,
    required this.label,
    required this.buildPayload,
    this.onSaved,
  });

  final String path;
  final String label;
  final Map<String, Object?>? Function() buildPayload;
  final VoidCallback? onSaved;

  @override
  ConsumerState<_WriteAction> createState() => _WriteActionState();
}

class _WriteActionState extends ConsumerState<_WriteAction> {
  bool _saving = false;
  String? _error;

  Future<void> _save() async {
    if (_saving) return;
    final payload = widget.buildPayload();
    if (payload == null) {
      setState(() => _error = 'Complete all required fields.');
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    final owner = ref.read(authControllerProvider);
    try {
      await ref
          .read(developmentRepositoryProvider)
          .request(
            widget.path,
            data: payload,
            language: ref.read(languageControllerProvider).language,
          );
      if (!mounted || !identical(owner, ref.read(authControllerProvider))) {
        return;
      }
      setState(() => _saving = false);
      if (widget.onSaved case final callback?) {
        callback();
      } else {
        ref.invalidate(developmentDataProvider(developmentQuery(widget.path)));
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text(context.tr('Changes saved.'))));
      }
    } catch (error) {
      if (!mounted || !identical(owner, ref.read(authControllerProvider))) {
        return;
      }
      setState(() {
        _saving = false;
        _error =
            error is ApiError &&
                {'timeout', 'network_failure'}.contains(error.code)
            ? context.tr(
                'Refresh and check the current result before trying again.',
              )
            : developmentErrorMessage(
                context,
                error,
                fallback: 'Could not save changes.',
              );
      });
    }
  }

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      if (_error case final error?)
        Semantics(
          liveRegion: true,
          child: Text(
            context.tr(error),
            style: TextStyle(color: Theme.of(context).colorScheme.error),
          ),
        ),
      FilledButton(
        onPressed: _saving ? null : _save,
        child: LocalizedText(_saving ? 'Saving changes' : widget.label),
      ),
    ],
  );
}
