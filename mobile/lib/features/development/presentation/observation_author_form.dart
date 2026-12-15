import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/localization/language_controller.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/development/data/development_repository.dart';

import 'development_formatting.dart';
import 'development_widgets.dart';

Future<bool?> showObservationFormDialog(
  BuildContext context, {
  DevelopmentJson? correction,
}) {
  return showDialog<bool>(
    context: context,
    builder: (_) => _ObservationAuthorDialog(correction: correction),
  );
}

class _ObservationAuthorDialog extends ConsumerStatefulWidget {
  const _ObservationAuthorDialog({this.correction});

  final DevelopmentJson? correction;

  @override
  ConsumerState<_ObservationAuthorDialog> createState() =>
      _ObservationAuthorDialogState();
}

class _ObservationAuthorDialogState
    extends ConsumerState<_ObservationAuthorDialog> {
  final _scrollController = ScrollController();
  final _notesController = TextEditingController();

  DevelopmentJson? _assignment;
  DevelopmentJson? _competency;
  String _phase = 'POST';
  int? _rating;
  DateTime? _evaluatedOn = DateTime.now();
  Object? _error;
  bool _saving = false;
  bool _dirty = false;

  bool get _isCorrection => widget.correction != null;

  @override
  void initState() {
    super.initState();
    final item = widget.correction;
    if (item != null) {
      _phase = developmentText(item['phase']);
      _rating = item['observed_value'] as int?;
      _evaluatedOn = DateTime.tryParse(developmentText(item['evaluated_on']));
      _notesController.text = developmentText(item['observations']);
    }
  }

  @override
  void dispose() {
    _scrollController.dispose();
    _notesController.dispose();
    super.dispose();
  }

  List<DevelopmentJson> get _eligibleCompetencies {
    if (_assignment == null) return const [];
    return developmentRows(_assignment!, 'eligible_competencies');
  }

  List<DevelopmentJson> get _ratingOptions {
    if (_isCorrection) {
      return developmentRows(widget.correction!, 'rating_options');
    }
    if (_competency == null) return const [];
    return developmentRows(_competency!, 'rating_options');
  }

  Future<void> _pickAssignment() async {
    final picked = await showDevelopmentSearchPicker(
      context,
      ref,
      title: 'Select training assignment',
      path: 'observation-targets',
      labelBuilder: (row) =>
          '${developmentText(row['employee'])} · ${developmentText(row['training_title'])}',
      subtitleBuilder: (row) =>
          '${developmentText(row['job_role'])} · ${developmentStatus(context, row['status'])}',
    );
    if (picked == null || !mounted) return;
    final eligible = developmentRows(picked, 'eligible_competencies');
    setState(() {
      _dirty = true;
      _assignment = picked;
      _competency = eligible.length == 1 ? eligible.first : null;
      _rating = null;
      if (picked['completed_at'] == null) {
        _phase = 'BASELINE';
      }
    });
  }

  Future<void> _save() async {
    if (_saving) return;
    final assignmentId = _isCorrection
        ? widget.correction!['assignment_id'] as int?
        : _assignment?['id'] as int?;
    final competencyId = _isCorrection
        ? widget.correction!['competency_id'] as int?
        : _competency?['id'] as int?;
    if (assignmentId == null ||
        competencyId == null ||
        _rating == null ||
        _evaluatedOn == null) {
      setState(() {
        _error = 'Select the assignment, competency, observed level, and date.';
      });
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    final payload = <String, Object?>{
      'assignment_id': assignmentId,
      'competency_id': competencyId,
      'phase': _phase,
      'rating': _rating,
      'evaluated_on': developmentIsoDate(_evaluatedOn!),
      'observations': _notesController.text.trim(),
      if (_isCorrection) 'corrects_id': widget.correction!['id'],
    };
    try {
      final language = ref.read(
        languageControllerProvider.select((state) => state.language),
      );
      await ref
          .read(developmentRepositoryProvider)
          .request('observations', data: payload, language: language);
      if (!mounted) return;
      Navigator.of(context).pop(true);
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
    final competencies = _eligibleCompetencies;
    final options = _ratingOptions;
    final today = DateTime.now();
    return AlertDialog(
      title: LocalizedText(
        _isCorrection
            ? 'Correct training evaluation'
            : 'Record training evaluation',
      ),
      content: SizedBox(
        width: 440,
        child: SingleChildScrollView(
          controller: _scrollController,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              DevelopmentMutationBanner(
                error: _error,
                onReload: _isCorrection
                    ? () async => Navigator.of(context).pop(true)
                    : null,
                confirmDiscardOnReload: _dirty,
              ),
              if (_error is String)
                Padding(
                  padding: const EdgeInsets.only(bottom: AppSpacing.sm),
                  child: Text(
                    context.tr(_error as String),
                    style: TextStyle(
                      color: Theme.of(context).colorScheme.error,
                    ),
                  ),
                ),
              if (_isCorrection) ...[
                Text(
                  '${developmentText(widget.correction!['employee'])} · ${developmentText(widget.correction!['training'])}',
                  style: Theme.of(context).textTheme.titleSmall,
                ),
                const SizedBox(height: AppSpacing.xs),
                Text(
                  '${developmentText(widget.correction!['competency'])} · ${developmentStatus(context, _phase)}',
                ),
              ] else ...[
                OutlinedButton(
                  onPressed: _pickAssignment,
                  child: Align(
                    alignment: Alignment.centerLeft,
                    child: Text(
                      _assignment == null
                          ? context.tr('Select training assignment')
                          : '${developmentText(_assignment!['employee'])} · ${developmentText(_assignment!['training_title'])}',
                    ),
                  ),
                ),
                const SizedBox(height: AppSpacing.sm),
                if (_assignment != null && competencies.isEmpty)
                  Text(
                    context.tr(
                      'Configure a rating target for this competency and the assignment job role.',
                    ),
                    style: TextStyle(
                      color: Theme.of(context).colorScheme.error,
                    ),
                  )
                else
                  DropdownButtonFormField<int>(
                    key: ValueKey(('competency', _assignment?['id'])),
                    initialValue: _competency?['id'] as int?,
                    isExpanded: true,
                    decoration: InputDecoration(
                      labelText: context.tr('Competency'),
                    ),
                    items: [
                      for (final row in competencies)
                        DropdownMenuItem<int>(
                          value: row['id'] as int,
                          child: Text(
                            '${row['name']} (${context.tr('Expected')}: ${row['expected_level']})',
                          ),
                        ),
                    ],
                    onChanged: (value) => setState(() {
                      _dirty = true;
                      _competency = competencies.firstWhere(
                        (row) => row['id'] == value,
                      );
                      _rating = null;
                    }),
                  ),
                const SizedBox(height: AppSpacing.sm),
                DropdownButtonFormField<String>(
                  key: ValueKey(('phase', _assignment?['id'])),
                  initialValue: _phase,
                  isExpanded: true,
                  decoration: InputDecoration(
                    labelText: context.tr('Evaluation stage'),
                  ),
                  items: [
                    DropdownMenuItem(
                      value: 'BASELINE',
                      child: Text(developmentStatus(context, 'BASELINE')),
                    ),
                    DropdownMenuItem(
                      value: 'POST',
                      child: Text(developmentStatus(context, 'POST')),
                    ),
                  ],
                  onChanged: (value) {
                    if (value != null) {
                      setState(() {
                        _dirty = true;
                        _phase = value;
                      });
                    }
                  },
                ),
              ],
              const SizedBox(height: AppSpacing.sm),
              DropdownButtonFormField<int>(
                key: ValueKey((
                  'rating',
                  _competency?['id'],
                  widget.correction?['id'],
                )),
                initialValue: options.any((item) => item['value'] == _rating)
                    ? _rating
                    : null,
                isExpanded: true,
                decoration: InputDecoration(
                  labelText: context.tr('Observed level'),
                ),
                items: [
                  for (final option in options)
                    DropdownMenuItem<int>(
                      value: option['value'] as int,
                      child: Text(developmentText(option['label'])),
                    ),
                ],
                onChanged: (value) => setState(() {
                  _dirty = true;
                  _rating = value;
                }),
              ),
              const SizedBox(height: AppSpacing.sm),
              DevelopmentDatePickerField(
                label: 'Evaluation date',
                value: _evaluatedOn,
                firstDate: DateTime(2020),
                lastDate: DateTime(today.year, today.month, today.day),
                onChanged: (value) => setState(() {
                  _dirty = true;
                  _evaluatedOn = value;
                }),
              ),
              const SizedBox(height: AppSpacing.sm),
              TextField(
                controller: _notesController,
                minLines: 2,
                maxLines: 4,
                onChanged: (_) => _dirty = true,
                decoration: InputDecoration(
                  labelText: context.tr('Supporting observations'),
                ),
              ),
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.of(context).pop(false),
          child: const LocalizedText('Cancel'),
        ),
        FilledButton(
          onPressed: _saving ? null : _save,
          child: LocalizedText(_saving ? 'Saving...' : 'Save'),
        ),
      ],
    );
  }
}
