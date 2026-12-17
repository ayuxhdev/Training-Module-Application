import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/localization/language_controller.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/development/data/development_repository.dart';

import 'development_formatting.dart';
import 'development_widgets.dart';

Future<DevelopmentJson?> showFollowupCreateDialog(BuildContext context) {
  return showDialog<DevelopmentJson>(
    context: context,
    builder: (_) => const _FollowupCreateDialog(),
  );
}

class _FollowupCreateDialog extends ConsumerStatefulWidget {
  const _FollowupCreateDialog();

  @override
  ConsumerState<_FollowupCreateDialog> createState() =>
      _FollowupCreateDialogState();
}

class _FollowupCreateDialogState extends ConsumerState<_FollowupCreateDialog> {
  final _scrollController = ScrollController();
  final _titleController = TextEditingController();
  final _objectiveController = TextEditingController();
  final _intervalController = TextEditingController(text: '30');

  DevelopmentJson? _employee;
  DevelopmentJson? _reviewer;
  DevelopmentJson? _competency;
  DevelopmentJson? _assignment;
  bool _useInterval = true;
  DateTime? _scheduledFor = DateTime.now().add(const Duration(days: 30));
  Object? _error;
  bool _saving = false;

  @override
  void dispose() {
    _scrollController.dispose();
    _titleController.dispose();
    _objectiveController.dispose();
    _intervalController.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    if (_saving) return;
    final days = _useInterval
        ? int.tryParse(_intervalController.text.trim())
        : null;
    if (_employee == null ||
        _reviewer == null ||
        _titleController.text.trim().isEmpty ||
        _objectiveController.text.trim().isEmpty ||
        (_useInterval && (days == null || days < 1 || days > 3650)) ||
        (!_useInterval && _scheduledFor == null)) {
      setState(
        () => _error = 'Enter employee, reviewer, subject, objective, and review schedule.',
      );
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final language = ref.read(
        languageControllerProvider.select((state) => state.language),
      );
      final created = await ref
          .read(developmentRepositoryProvider)
          .request(
            'follow-ups',
            data: {
              'employee_id': _employee!['id'],
              'reviewer_id': _reviewer!['id'],
              'title': _titleController.text.trim(),
              'objective': _objectiveController.text.trim(),
              if (_useInterval)
                'interval_days': days
              else
                'scheduled_for': developmentIsoDate(_scheduledFor!),
              'competency_id': _competency?['id'],
              'assignment_id': _assignment?['id'],
            },
            language: language,
          );
      if (!mounted) return;
      Navigator.of(context).pop(created);
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _error = error;
        _saving = false;
      });
      if (_scrollController.hasClients) {
        _scrollController.animateTo(
          0,
          duration: const Duration(milliseconds: 200),
          curve: Curves.easeOut,
        );
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final today = DateTime.now();
    return AlertDialog(
      title: const LocalizedText('Schedule follow-up'),
      content: SizedBox(
        width: 440,
        child: SingleChildScrollView(
          controller: _scrollController,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (_error is String)
                Padding(
                  padding: const EdgeInsets.only(bottom: AppSpacing.sm),
                  child: Text(
                    context.tr(_error as String),
                    style: TextStyle(
                      color: Theme.of(context).colorScheme.error,
                    ),
                  ),
                )
              else
                DevelopmentMutationBanner(error: _error),
              OutlinedButton(
                onPressed: () async {
                  final picked = await showDevelopmentSearchPicker(
                    context,
                    ref,
                    title: 'Select employee',
                    path: 'followup-subjects',
                    subtitleBuilder: (row) =>
                        '${developmentText(row['code'])} · ${developmentText(row['job_role'])}',
                  );
                  if (picked != null && mounted) {
                    setState(() {
                      _employee = picked;
                      _reviewer = null;
                      _assignment = null;
                    });
                  }
                },
                child: Align(
                  alignment: Alignment.centerLeft,
                  child: Text(
                    _employee == null
                        ? context.tr('Select employee')
                        : developmentText(_employee!['title']),
                  ),
                ),
              ),
              const SizedBox(height: AppSpacing.sm),
              OutlinedButton(
                onPressed: _employee == null
                    ? null
                    : () async {
                        final picked = await showDevelopmentSearchPicker(
                          context,
                          ref,
                          title: 'Select reviewer',
                          path: 'followup-reviewers',
                          employeeId: _employee!['id'] as int?,
                        );
                        if (picked != null && mounted) {
                          setState(() => _reviewer = picked);
                        }
                      },
                child: Align(
                  alignment: Alignment.centerLeft,
                  child: Text(
                    _reviewer == null
                        ? context.tr('Select reviewer')
                        : developmentText(_reviewer!['title']),
                  ),
                ),
              ),
              const SizedBox(height: AppSpacing.sm),
              TextField(
                controller: _titleController,
                decoration: InputDecoration(
                  labelText: context.tr('Follow-up subject'),
                ),
              ),
              const SizedBox(height: AppSpacing.sm),
              TextField(
                controller: _objectiveController,
                minLines: 2,
                maxLines: 4,
                decoration: InputDecoration(labelText: context.tr('Objective')),
              ),
              const SizedBox(height: AppSpacing.sm),
              SegmentedButton<bool>(
                segments: [
                  ButtonSegment(
                    value: true,
                    label: LocalizedText('Days until review'),
                  ),
                  ButtonSegment(
                    value: false,
                    label: LocalizedText('Review date'),
                  ),
                ],
                selected: {_useInterval},
                onSelectionChanged: (selection) {
                  setState(() => _useInterval = selection.first);
                },
              ),
              const SizedBox(height: AppSpacing.sm),
              if (_useInterval) ...[
                TextField(
                  controller: _intervalController,
                  keyboardType: TextInputType.number,
                  decoration: InputDecoration(
                    labelText: context.tr('Days until review'),
                  ),
                ),
                const SizedBox(height: AppSpacing.xs),
                Wrap(
                  spacing: AppSpacing.xs,
                  children: [
                    for (final days in [30, 60, 90])
                      ActionChip(
                        label: Text(
                          context.tr('{days} days', {
                            'days': context.number(days),
                          }),
                        ),
                        onPressed: () =>
                            setState(() => _intervalController.text = '$days'),
                      ),
                  ],
                ),
              ] else
                DevelopmentDatePickerField(
                  label: 'Review date',
                  value: _scheduledFor,
                  firstDate: DateTime(today.year, today.month, today.day),
                  onChanged: (value) => setState(() => _scheduledFor = value),
                ),
              const SizedBox(height: AppSpacing.sm),
              Row(
                children: [
                  Expanded(
                    child: OutlinedButton(
                      onPressed: () async {
                        final picked = await showDevelopmentSearchPicker(
                          context,
                          ref,
                          title: 'Select competency',
                          path: 'followup-options',
                          kind: 'competencies',
                        );
                        if (picked != null && mounted) {
                          setState(() => _competency = picked);
                        }
                      },
                      child: Align(
                        alignment: Alignment.centerLeft,
                        child: Text(
                          '${context.tr('Competency')}: ${_competency == null ? context.tr('None') : developmentText(_competency!['title'])}',
                        ),
                      ),
                    ),
                  ),
                  if (_competency != null)
                    IconButton(
                      onPressed: () => setState(() => _competency = null),
                      icon: const Icon(Icons.close),
                    ),
                ],
              ),
              const SizedBox(height: AppSpacing.sm),
              Row(
                children: [
                  Expanded(
                    child: OutlinedButton(
                      onPressed: _employee == null
                          ? null
                          : () async {
                              final picked = await showDevelopmentSearchPicker(
                                context,
                                ref,
                                title: 'Select training assignment',
                                path: 'followup-options',
                                kind: 'assignments',
                                employeeId: _employee!['id'] as int?,
                                subtitleBuilder: (row) =>
                                    developmentStatus(context, row['status']),
                              );
                              if (picked != null && mounted) {
                                setState(() => _assignment = picked);
                              }
                            },
                      child: Align(
                        alignment: Alignment.centerLeft,
                        child: Text(
                          '${context.tr('Training assignment')}: ${_assignment == null ? context.tr('None') : developmentText(_assignment!['title'])}',
                        ),
                      ),
                    ),
                  ),
                  if (_assignment != null)
                    IconButton(
                      onPressed: () => setState(() => _assignment = null),
                      icon: const Icon(Icons.close),
                    ),
                ],
              ),
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.of(context).pop(),
          child: const LocalizedText('Cancel'),
        ),
        FilledButton(
          onPressed: _saving ? null : _save,
          child: LocalizedText(_saving ? 'Saving...' : 'Schedule'),
        ),
      ],
    );
  }
}
