import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/localization/language_controller.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/development/data/development_repository.dart';

import 'development_formatting.dart';
import 'development_widgets.dart';

Future<DevelopmentJson?> showPlanCreateDialog(BuildContext context) {
  return showDialog<DevelopmentJson>(
    context: context,
    builder: (_) => const _PlanCreateDialog(),
  );
}

class _PlanCreateDialog extends ConsumerStatefulWidget {
  const _PlanCreateDialog();

  @override
  ConsumerState<_PlanCreateDialog> createState() => _PlanCreateDialogState();
}

class _PlanCreateDialogState extends ConsumerState<_PlanCreateDialog> {
  final _scrollController = ScrollController();
  final _titleController = TextEditingController();
  final _objectivesController = TextEditingController();

  DevelopmentJson? _employee;
  DevelopmentJson? _reviewer;
  DateTime? _periodStart = DateTime.now();
  DateTime? _periodEnd = DateTime.now().add(const Duration(days: 90));
  Object? _error;
  bool _saving = false;

  @override
  void dispose() {
    _scrollController.dispose();
    _titleController.dispose();
    _objectivesController.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    if (_saving) return;
    if (_employee == null ||
        _reviewer == null ||
        _titleController.text.trim().isEmpty ||
        _objectivesController.text.trim().isEmpty ||
        _periodStart == null ||
        _periodEnd == null) {
      setState(() => _error = 'Complete all development plan fields.');
      return;
    }
    if (_periodEnd!.isBefore(_periodStart!)) {
      setState(() => _error = 'End date must be on or after the start date.');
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
            'plans',
            data: {
              'employee_id': _employee!['id'],
              'reviewer_id': _reviewer!['id'],
              'title': _titleController.text.trim(),
              'objectives': _objectivesController.text.trim(),
              'period_start': developmentIsoDate(_periodStart!),
              'period_end': developmentIsoDate(_periodEnd!),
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
    return AlertDialog(
      title: const LocalizedText('Create development plan'),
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
                    path: 'plan-subjects',
                    subtitleBuilder: (row) =>
                        '${developmentText(row['code'])} · ${developmentText(row['job_role'])}',
                  );
                  if (picked != null && mounted) {
                    setState(() {
                      _employee = picked;
                      _reviewer = null;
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
                          path: 'plan-reviewers',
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
                decoration: InputDecoration(labelText: context.tr('Title')),
              ),
              const SizedBox(height: AppSpacing.sm),
              TextField(
                controller: _objectivesController,
                minLines: 2,
                maxLines: 4,
                decoration: InputDecoration(
                  labelText: context.tr('Objectives'),
                ),
              ),
              const SizedBox(height: AppSpacing.sm),
              DevelopmentDatePickerField(
                label: 'Period start',
                value: _periodStart,
                onChanged: (value) => setState(() => _periodStart = value),
              ),
              const SizedBox(height: AppSpacing.sm),
              DevelopmentDatePickerField(
                label: 'Period end',
                value: _periodEnd,
                onChanged: (value) => setState(() => _periodEnd = value),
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
          child: LocalizedText(_saving ? 'Saving...' : 'Create'),
        ),
      ],
    );
  }
}

class PlanDetailManager extends ConsumerStatefulWidget {
  const PlanDetailManager({
    required this.plan,
    required this.provider,
    super.key,
  });

  final DevelopmentJson plan;
  final FutureProvider<DevelopmentJson> provider;

  @override
  ConsumerState<PlanDetailManager> createState() => _PlanDetailManagerState();
}

class _PlanDetailManagerState extends ConsumerState<PlanDetailManager> {
  Object? _error;
  bool _saving = false;

  int get _planId => widget.plan['id'] as int;
  String? get _versionToken => widget.plan['version_token'] as String?;

  Future<void> _reload() async {
    ref.invalidate(widget.provider);
    ref.invalidate(developmentDataProvider);
  }

  Future<void> _transition(String action) async {
    if (_saving) return;
    final needsNotes = action == 'return' || action == 'cancel';
    String notes = '';
    if (needsNotes || action == 'approve') {
      final result = await showDialog<String>(
        context: context,
        builder: (_) => _TransitionNoteDialog(
          title: _transitionLabel(action),
          requiredNote: needsNotes,
        ),
      );
      if (result == null) return;
      notes = result;
    } else {
      final ok = await confirmDevelopmentAction(
        context,
        title: _transitionLabel(action),
        message: 'Confirm changing this development plan status.',
        confirmLabel: _transitionLabel(action),
      );
      if (!ok) return;
    }
    if (!mounted) return;
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final language = ref.read(
        languageControllerProvider.select((state) => state.language),
      );
      await ref
          .read(developmentRepositoryProvider)
          .request(
            'plans/$_planId/transition',
            data: {
              'action': action,
              'notes': notes,
              if (_versionToken != null && _versionToken!.isNotEmpty)
                'version_token': _versionToken,
            },
            language: language,
          );
      if (!mounted) return;
      setState(() => _saving = false);
      await _reload();
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _error = error;
        _saving = false;
      });
    }
  }

  Future<void> _removeMilestone(int milestoneId) async {
    if (_saving) return;
    final confirmed = await confirmDevelopmentAction(
      context,
      title: 'Remove milestone',
      message: 'Remove this draft milestone from the development plan?',
      confirmLabel: 'Remove',
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final language = ref.read(
        languageControllerProvider.select((state) => state.language),
      );
      await ref
          .read(developmentRepositoryProvider)
          .request(
            'plans/$_planId/milestones/$milestoneId/remove',
            data: {
              if (_versionToken != null && _versionToken!.isNotEmpty)
                'version_token': _versionToken,
            },
            language: language,
          );
      if (!mounted) return;
      setState(() => _saving = false);
      await _reload();
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _error = error;
        _saving = false;
      });
    }
  }

  String _transitionLabel(String action) => switch (action) {
    'submit' => 'Submit for review',
    'approve' => 'Approve plan',
    'return' => 'Return to draft',
    'activate' => 'Activate plan',
    'complete' => 'Complete plan',
    'cancel' => 'Cancel plan',
    _ => action,
  };

  @override
  Widget build(BuildContext context) {
    final plan = widget.plan;
    final transitions =
        (plan['available_transitions'] as List<dynamic>? ?? const [])
            .whereType<String>()
            .toList();
    final milestones = developmentRows(plan, 'milestones');
    final mayEdit = plan['may_edit'] == true;
    final mayAddMilestone = plan['may_add_milestone'] == true;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        DevelopmentMutationBanner(error: _error, onReload: _reload),
        if (plan['owner'] != null || plan['reviewer'] != null)
          Padding(
            padding: const EdgeInsets.only(bottom: AppSpacing.sm),
            child: Text(
              '${context.tr('Owner')}: ${developmentText(plan['owner'])} · ${context.tr('Reviewer')}: ${developmentText(plan['reviewer'])}',
            ),
          ),
        Wrap(
          spacing: AppSpacing.sm,
          runSpacing: AppSpacing.sm,
          children: [
            if (mayEdit)
              OutlinedButton.icon(
                onPressed: _saving
                    ? null
                    : () async {
                        final updated = await showDialog<bool>(
                          context: context,
                          builder: (_) => _PlanDraftEditDialog(plan: plan),
                        );
                        if (updated == true) await _reload();
                      },
                icon: const Icon(Icons.edit_outlined),
                label: const LocalizedText('Edit draft'),
              ),
            if (mayAddMilestone)
              FilledButton.tonalIcon(
                onPressed: _saving
                    ? null
                    : () async {
                        final saved = await showDialog<bool>(
                          context: context,
                          builder: (_) => _MilestoneEditorDialog(
                            planId: _planId,
                            versionToken: _versionToken,
                          ),
                        );
                        if (saved == true) await _reload();
                      },
                icon: const Icon(Icons.add),
                label: const LocalizedText('Add milestone'),
              ),
            for (final action in transitions)
              action == 'cancel'
                  ? OutlinedButton(
                      onPressed: _saving ? null : () => _transition(action),
                      child: LocalizedText(_transitionLabel(action)),
                    )
                  : FilledButton(
                      onPressed: _saving ? null : () => _transition(action),
                      child: LocalizedText(_transitionLabel(action)),
                    ),
          ],
        ),
        if (milestones.isNotEmpty) ...[
          const SizedBox(height: AppSpacing.md),
          Text(
            context.tr('Manage milestones'),
            style: Theme.of(context).textTheme.titleSmall,
          ),
          for (final row in milestones)
            if (row['may_edit'] == true ||
                row['may_remove'] == true ||
                row['may_update_progress'] == true)
              Card(
                child: Padding(
                  padding: const EdgeInsets.symmetric(
                    horizontal: AppSpacing.md,
                    vertical: AppSpacing.sm,
                  ),
                  child: Wrap(
                    alignment: WrapAlignment.spaceBetween,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    spacing: AppSpacing.sm,
                    children: [
                      Text(developmentText(row['title'])),
                      Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          if (row['may_edit'] == true)
                            TextButton(
                              onPressed: _saving
                                  ? null
                                  : () async {
                                      final saved = await showDialog<bool>(
                                        context: context,
                                        builder: (_) => _MilestoneEditorDialog(
                                          planId: _planId,
                                          versionToken: _versionToken,
                                          existing: row,
                                        ),
                                      );
                                      if (saved == true) await _reload();
                                    },
                              child: const LocalizedText('Edit'),
                            ),
                          if (row['may_remove'] == true)
                            TextButton(
                              onPressed: _saving
                                  ? null
                                  : () => _removeMilestone(row['id'] as int),
                              child: const LocalizedText('Remove'),
                            ),
                          if (row['may_update_progress'] == true)
                            TextButton(
                              onPressed: _saving
                                  ? null
                                  : () async {
                                      final saved = await showDialog<bool>(
                                        context: context,
                                        builder: (_) =>
                                            _MilestoneProgressDialog(
                                              planId: _planId,
                                              milestone: row,
                                              versionToken: _versionToken,
                                            ),
                                      );
                                      if (saved == true) await _reload();
                                    },
                              child: const LocalizedText('Update progress'),
                            ),
                        ],
                      ),
                    ],
                  ),
                ),
              ),
        ],
      ],
    );
  }
}

class _TransitionNoteDialog extends StatefulWidget {
  const _TransitionNoteDialog({
    required this.title,
    required this.requiredNote,
  });

  final String title;
  final bool requiredNote;

  @override
  State<_TransitionNoteDialog> createState() => _TransitionNoteDialogState();
}

class _TransitionNoteDialogState extends State<_TransitionNoteDialog> {
  final _notesController = TextEditingController();
  String? _error;

  @override
  void dispose() {
    _notesController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: LocalizedText(widget.title),
      content: TextField(
        controller: _notesController,
        minLines: 2,
        maxLines: 4,
        decoration: InputDecoration(
          labelText: context.tr(
            widget.requiredNote ? 'Reason' : 'Review notes',
          ),
          errorText: _error == null ? null : context.tr(_error!),
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: const LocalizedText('Cancel'),
        ),
        FilledButton(
          onPressed: () {
            final text = _notesController.text.trim();
            if (widget.requiredNote && text.isEmpty) {
              setState(() => _error = 'Enter the reason for this decision.');
              return;
            }
            Navigator.of(context).pop(text);
          },
          child: LocalizedText(widget.title),
        ),
      ],
    );
  }
}

class _PlanDraftEditDialog extends ConsumerStatefulWidget {
  const _PlanDraftEditDialog({required this.plan});

  final DevelopmentJson plan;

  @override
  ConsumerState<_PlanDraftEditDialog> createState() =>
      _PlanDraftEditDialogState();
}

class _PlanDraftEditDialogState extends ConsumerState<_PlanDraftEditDialog> {
  late final TextEditingController _titleController = TextEditingController(
    text: developmentText(widget.plan['title']),
  );
  late final TextEditingController _objectivesController =
      TextEditingController(text: developmentText(widget.plan['objectives']));
  Object? _error;
  bool _saving = false;

  @override
  void dispose() {
    _titleController.dispose();
    _objectivesController.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    if (_saving) return;
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final language = ref.read(
        languageControllerProvider.select((state) => state.language),
      );
      await ref
          .read(developmentRepositoryProvider)
          .request(
            'plans/${widget.plan['id']}',
            data: {
              'title': _titleController.text.trim(),
              'objectives': _objectivesController.text.trim(),
              if (widget.plan['version_token'] != null)
                'version_token': widget.plan['version_token'],
            },
            language: language,
          );
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _error = error;
        _saving = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const LocalizedText('Edit draft'),
      content: SizedBox(
        width: 420,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              DevelopmentMutationBanner(
                error: _error,
                onReload: () async => Navigator.of(context).pop(true),
                confirmDiscardOnReload: true,
              ),
              TextField(
                controller: _titleController,
                decoration: InputDecoration(labelText: context.tr('Title')),
              ),
              const SizedBox(height: AppSpacing.sm),
              TextField(
                controller: _objectivesController,
                minLines: 2,
                maxLines: 4,
                decoration: InputDecoration(
                  labelText: context.tr('Objectives'),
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

class _MilestoneEditorDialog extends ConsumerStatefulWidget {
  const _MilestoneEditorDialog({
    required this.planId,
    required this.versionToken,
    this.existing,
  });

  final int planId;
  final String? versionToken;
  final DevelopmentJson? existing;

  @override
  ConsumerState<_MilestoneEditorDialog> createState() =>
      _MilestoneEditorDialogState();
}

class _MilestoneEditorDialogState
    extends ConsumerState<_MilestoneEditorDialog> {
  final _titleController = TextEditingController();
  final _activityController = TextEditingController();
  DateTime? _targetDate = DateTime.now().add(const Duration(days: 30));
  int? _needId;
  String? _needLabel;
  int? _competencyId;
  String? _competencyLabel;
  int? _trainingId;
  String? _trainingLabel;
  Object? _error;
  bool _saving = false;

  @override
  void initState() {
    super.initState();
    final row = widget.existing;
    if (row != null) {
      _titleController.text = developmentText(row['title']);
      _activityController.text = developmentText(row['activity']);
      _targetDate = DateTime.tryParse(developmentText(row['target_date']));
      _needId = row['training_need_id'] as int?;
      if (_needId != null) _needLabel = developmentText(row['training']);
      _competencyId = row['competency_id'] as int?;
      _competencyLabel = developmentText(row['competency']);
      _trainingId = row['training_id'] as int?;
      _trainingLabel = developmentText(row['training']);
    }
  }

  @override
  void dispose() {
    _titleController.dispose();
    _activityController.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    if (_saving) return;
    if (_titleController.text.trim().isEmpty ||
        _activityController.text.trim().isEmpty ||
        _targetDate == null) {
      setState(() => _error = 'Enter title, activity, and target date.');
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
      await ref
          .read(developmentRepositoryProvider)
          .request(
            'plans/${widget.planId}/milestones',
            data: {
              if (widget.existing != null)
                'milestone_id': widget.existing!['id'],
              'title': _titleController.text.trim(),
              'activity': _activityController.text.trim(),
              'target_date': developmentIsoDate(_targetDate!),
              'competency_id': _competencyId,
              if (_needId == null) 'training_id': _trainingId,
              'training_need_id': _needId,
              if (widget.versionToken != null &&
                  widget.versionToken!.isNotEmpty)
                'version_token': widget.versionToken,
            },
            language: language,
          );
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _error = error;
        _saving = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: LocalizedText(
        widget.existing == null ? 'Add milestone' : 'Edit milestone',
      ),
      content: SizedBox(
        width: 440,
        child: SingleChildScrollView(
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
                DevelopmentMutationBanner(
                  error: _error,
                  onReload: () async => Navigator.of(context).pop(true),
                  confirmDiscardOnReload: true,
                ),
              TextField(
                controller: _titleController,
                decoration: InputDecoration(labelText: context.tr('Title')),
              ),
              const SizedBox(height: AppSpacing.sm),
              TextField(
                controller: _activityController,
                minLines: 2,
                maxLines: 3,
                decoration: InputDecoration(labelText: context.tr('Activity')),
              ),
              const SizedBox(height: AppSpacing.sm),
              DevelopmentDatePickerField(
                label: 'Target date',
                value: _targetDate,
                onChanged: (value) => setState(() => _targetDate = value),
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
                          title: 'Select training need',
                          path: 'plans/${widget.planId}/milestone-options',
                          kind: 'needs',
                          subtitleBuilder: (row) =>
                              '${developmentText(row['subtitle'])} · ${developmentStatus(context, row['status'])}',
                        );
                        if (picked != null && mounted) {
                          setState(() {
                            _needId = picked['id'] as int?;
                            _needLabel = developmentText(picked['title']);
                            _trainingId = picked['training_id'] as int?;
                            _trainingLabel = developmentText(picked['title']);
                          });
                        }
                      },
                      child: Align(
                        alignment: Alignment.centerLeft,
                        child: Text(
                          '${context.tr('Training need')}: ${_needLabel ?? context.tr('None')}',
                        ),
                      ),
                    ),
                  ),
                  if (_needId != null)
                    IconButton(
                      onPressed: () => setState(() {
                        _needId = null;
                        _needLabel = null;
                      }),
                      icon: const Icon(Icons.close),
                    ),
                ],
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
                          path: 'plans/${widget.planId}/milestone-options',
                          kind: 'competencies',
                        );
                        if (picked != null && mounted) {
                          setState(() {
                            _competencyId = picked['id'] as int?;
                            _competencyLabel = developmentText(picked['title']);
                          });
                        }
                      },
                      child: Align(
                        alignment: Alignment.centerLeft,
                        child: Text(
                          '${context.tr('Competency')}: ${_competencyLabel ?? context.tr('None')}',
                        ),
                      ),
                    ),
                  ),
                  if (_competencyId != null)
                    IconButton(
                      onPressed: () => setState(() {
                        _competencyId = null;
                        _competencyLabel = null;
                      }),
                      icon: const Icon(Icons.close),
                    ),
                ],
              ),
              const SizedBox(height: AppSpacing.sm),
              Row(
                children: [
                  Expanded(
                    child: OutlinedButton(
                      onPressed: _needId != null
                          ? null
                          : () async {
                              final picked = await showDevelopmentSearchPicker(
                                context,
                                ref,
                                title: 'Select training course',
                                path:
                                    'plans/${widget.planId}/milestone-options',
                                kind: 'trainings',
                              );
                              if (picked != null && mounted) {
                                setState(() {
                                  _trainingId = picked['id'] as int?;
                                  _trainingLabel = developmentText(
                                    picked['title'],
                                  );
                                });
                              }
                            },
                      child: Align(
                        alignment: Alignment.centerLeft,
                        child: Text(
                          '${context.tr('Training course')}: ${_trainingLabel ?? context.tr('None')}',
                        ),
                      ),
                    ),
                  ),
                  if (_trainingId != null && _needId == null)
                    IconButton(
                      onPressed: () => setState(() {
                        _trainingId = null;
                        _trainingLabel = null;
                      }),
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

class _MilestoneProgressDialog extends ConsumerStatefulWidget {
  const _MilestoneProgressDialog({
    required this.planId,
    required this.milestone,
    required this.versionToken,
  });

  final int planId;
  final DevelopmentJson milestone;
  final String? versionToken;

  @override
  ConsumerState<_MilestoneProgressDialog> createState() =>
      _MilestoneProgressDialogState();
}

class _MilestoneProgressDialogState
    extends ConsumerState<_MilestoneProgressDialog> {
  late String _status = developmentText(widget.milestone['status']);
  late final TextEditingController _notesController = TextEditingController(
    text: developmentText(widget.milestone['progress_notes']),
  );
  int? _assignmentId;
  String? _assignmentLabel;
  Object? _error;
  bool _saving = false;

  @override
  void initState() {
    super.initState();
    _assignmentId = widget.milestone['assignment_id'] as int?;
    if (_assignmentId != null) {
      _assignmentLabel = developmentText(widget.milestone['training']);
    }
  }

  @override
  void dispose() {
    _notesController.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    if (_saving) return;
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final language = ref.read(
        languageControllerProvider.select((state) => state.language),
      );
      await ref
          .read(developmentRepositoryProvider)
          .request(
            'plans/${widget.planId}/milestones/${widget.milestone['id']}/progress',
            data: {
              'status': _status,
              'notes': _notesController.text.trim(),
              'assignment_id': _assignmentId,
              if (widget.versionToken != null &&
                  widget.versionToken!.isNotEmpty)
                'version_token': widget.versionToken,
            },
            language: language,
          );
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _error = error;
        _saving = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const LocalizedText('Update milestone progress'),
      content: SizedBox(
        width: 420,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              DevelopmentMutationBanner(
                error: _error,
                onReload: () async => Navigator.of(context).pop(true),
                confirmDiscardOnReload: true,
              ),
              DropdownButtonFormField<String>(
                initialValue: _status,
                isExpanded: true,
                decoration: InputDecoration(labelText: context.tr('Status')),
                items: [
                  for (final value in ['PLANNED', 'IN_PROGRESS', 'COMPLETED'])
                    DropdownMenuItem(
                      value: value,
                      child: Text(developmentStatus(context, value)),
                    ),
                ],
                onChanged: (value) {
                  if (value != null) setState(() => _status = value);
                },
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
                          title: 'Select training assignment',
                          path: 'plans/${widget.planId}/milestone-options',
                          kind: 'assignments',
                          milestoneId: widget.milestone['id'] as int,
                          subtitleBuilder: (row) =>
                              developmentStatus(context, row['status']),
                        );
                        if (picked != null && mounted) {
                          setState(() {
                            _assignmentId = picked['id'] as int?;
                            _assignmentLabel = developmentText(picked['title']);
                          });
                        }
                      },
                      child: Align(
                        alignment: Alignment.centerLeft,
                        child: Text(
                          '${context.tr('Training assignment')}: ${_assignmentLabel ?? context.tr('None')}',
                        ),
                      ),
                    ),
                  ),
                  if (_assignmentId != null)
                    IconButton(
                      onPressed: () => setState(() {
                        _assignmentId = null;
                        _assignmentLabel = null;
                      }),
                      icon: const Icon(Icons.close),
                    ),
                ],
              ),
              const SizedBox(height: AppSpacing.sm),
              TextField(
                controller: _notesController,
                minLines: 2,
                maxLines: 4,
                decoration: InputDecoration(
                  labelText: context.tr('Progress notes'),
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
