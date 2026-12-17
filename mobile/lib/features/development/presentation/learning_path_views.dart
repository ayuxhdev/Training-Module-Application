import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/localization/language_controller.dart';
import 'package:training_app/core/presentation/components/empty_view.dart';
import 'package:training_app/core/presentation/components/gardens_need_logo.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/development/data/development_repository.dart';

import 'development_formatting.dart';
import 'development_widgets.dart';

class LearningPathCatalogBody extends ConsumerStatefulWidget {
  const LearningPathCatalogBody({super.key});

  @override
  ConsumerState<LearningPathCatalogBody> createState() =>
      _LearningPathCatalogBodyState();
}

class _LearningPathCatalogBodyState
    extends ConsumerState<LearningPathCatalogBody> {
  final _searchController = TextEditingController();
  String _search = '';
  String? _status;
  int _page = 1;

  @override
  void dispose() {
    _searchController.dispose();
    super.dispose();
  }

  DevelopmentQuery get _query => developmentQuery(
    'path-catalog',
    page: _page,
    search: _search.trim().isEmpty ? null : _search.trim(),
    status: _status,
  );

  @override
  Widget build(BuildContext context) {
    final auth = ref.watch(authControllerProvider);
    final canConfigure =
        auth is AuthAuthenticated && auth.identity.canConfigureLearningPaths;
    final provider = developmentDataProvider(_query);

    return Column(
      children: [
        Padding(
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
                  if (canConfigure) ...[
                    const SizedBox(width: AppSpacing.xs),
                    FilledButton.icon(
                      onPressed: () async {
                        final created = await showDialog<DevelopmentJson>(
                          context: context,
                          builder: (_) => const _LearningPathDraftDialog(),
                        );
                        if (created != null && context.mounted) {
                          ref.invalidate(developmentDataProvider);
                          context.push(
                            '/development/path-catalog/${created['id']}',
                          );
                        }
                      },
                      icon: const Icon(Icons.add),
                      label: const LocalizedText('Create'),
                    ),
                  ],
                ],
              ),
              if (canConfigure)
                SingleChildScrollView(
                  scrollDirection: Axis.horizontal,
                  padding: const EdgeInsets.only(top: AppSpacing.xs),
                  child: Row(
                    children: [
                      for (final entry in [
                        (null, 'All'),
                        ('DRAFT', 'Draft'),
                        ('PUBLISHED', 'Published'),
                        ('RETIRED', 'Retired'),
                      ])
                        Padding(
                          padding: const EdgeInsets.only(right: AppSpacing.xs),
                          child: ChoiceChip(
                            label: LocalizedText(entry.$2),
                            selected: _status == entry.$1,
                            onSelected: (_) => setState(() {
                              _status = entry.$1;
                              _page = 1;
                            }),
                          ),
                        ),
                    ],
                  ),
                ),
            ],
          ),
        ),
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
                data: (payload) {
                  final rows = developmentRows(payload, 'results');
                  if (rows.isEmpty) {
                    return EmptyView(
                      message: context.tr('No learning paths found.'),
                    );
                  }
                  return ListView(
                    padding: const EdgeInsets.all(AppSpacing.md),
                    children: [
                      for (final row in rows)
                        Card(
                          child: ListTile(
                            title: Text(developmentText(row['title'])),
                            subtitle: Text(
                              [
                                developmentStatus(context, row['status']),
                                if (row['eligible_role'] != null)
                                  developmentText(row['eligible_role']),
                                context.tr('{steps} steps', {
                                  'steps': context.number(
                                    row['step_count'] as int? ?? 0,
                                  ),
                                }),
                              ].join(' · '),
                            ),
                            trailing: const Icon(Icons.chevron_right),
                            onTap: () => context.push(
                              '/development/path-catalog/${row['id']}',
                            ),
                          ),
                        ),
                      DevelopmentPager(
                        page: _page,
                        hasPrevious: payload['previous'] != null,
                        hasNext: payload['next'] != null,
                        onPageChanged: (next) => setState(() => _page = next),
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

class LearningPathCatalogDetailScreen extends ConsumerStatefulWidget {
  const LearningPathCatalogDetailScreen({required this.pathId, super.key});

  final int pathId;

  @override
  ConsumerState<LearningPathCatalogDetailScreen> createState() =>
      _LearningPathCatalogDetailScreenState();
}

class _LearningPathCatalogDetailScreenState
    extends ConsumerState<LearningPathCatalogDetailScreen> {
  Object? _error;
  bool _saving = false;

  DevelopmentQuery get _query =>
      developmentQuery('path-catalog/${widget.pathId}');

  Future<void> _reload() async {
    ref.invalidate(developmentDataProvider);
  }

  Future<void> _transition(String action, String? versionToken) async {
    if (_saving) return;
    final confirmed = await confirmDevelopmentAction(
      context,
      title: action == 'publish'
          ? 'Publish learning path'
          : 'Retire learning path',
      message: action == 'publish'
          ? 'Publishing locks the learning path steps and enables eligible employee enrollment.'
          : 'Retiring keeps existing enrollments intact while blocking new enrollments.',
      confirmLabel: action == 'publish' ? 'Publish' : 'Retire',
      destructive: action == 'retire',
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
            'path-catalog/${widget.pathId}/transition',
            data: {
              'action': action,
              if (versionToken != null && versionToken.isNotEmpty)
                'version_token': versionToken,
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

  Future<void> _removeStep(int stepId, String? versionToken) async {
    if (_saving) return;
    final confirmed = await confirmDevelopmentAction(
      context,
      title: 'Remove learning step',
      message: 'Remove this step from the draft learning path?',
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
            'path-catalog/${widget.pathId}/steps/$stepId/remove',
            data: {
              if (versionToken != null && versionToken.isNotEmpty)
                'version_token': versionToken,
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

  Future<void> _enrollEmployee() async {
    final picked = await showDevelopmentSearchPicker(
      context,
      ref,
      title: 'Enroll employee',
      path: 'path-catalog/${widget.pathId}/enroll-subjects',
      subtitleBuilder: (row) => [
        developmentText(row['code']),
        developmentText(row['job_role']),
        if (row['already_enrolled'] == true) context.tr('Already enrolled'),
      ].where((part) => part.isNotEmpty).join(' · '),
    );
    if (picked == null || !mounted) return;
    final confirmed = await confirmDevelopmentAction(
      context,
      title: 'Enroll in learning path',
      message: context.tr('Enroll {employee} in this learning path?', {
        'employee': developmentText(picked['title']),
      }),
      confirmLabel: 'Enroll',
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
      final enrollment = await ref
          .read(developmentRepositoryProvider)
          .request(
            'path-catalog/${widget.pathId}/enroll',
            data: {'employee_id': picked['id']},
            language: language,
          );
      if (!mounted) return;
      setState(() => _saving = false);
      await _reload();
      if (mounted && enrollment['id'] != null) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: LocalizedText('Employee enrolled in learning path.'),
          ),
        );
      }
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
    final provider = developmentDataProvider(_query);
    return Scaffold(
      appBar: AppBar(
        title: const LocalizedText('Learning path'),
        actions: const [GardensNeedHeaderMark()],
      ),
      body: ref
          .watch(provider)
          .when(
            loading: developmentLoading,
            error: (error, _) => developmentError(
              context,
              error,
              onRetry: () => ref.invalidate(provider),
            ),
            data: (path) {
              final token = path['version_token'] as String?;
              final steps = developmentRows(path, 'steps');
              final enrollments = developmentRows(path, 'enrollments');
              return ListView(
                padding: const EdgeInsets.all(AppSpacing.md),
                children: [
                  DevelopmentMutationBanner(error: _error, onReload: _reload),
                  Text(
                    developmentText(path['title']),
                    style: Theme.of(context).textTheme.titleLarge,
                  ),
                  const SizedBox(height: AppSpacing.xs),
                  Text(
                    [
                      developmentStatus(context, path['status']),
                      if (path['eligible_role'] != null)
                        developmentText(path['eligible_role']),
                    ].join(' · '),
                  ),
                  if (path['description'] case final String desc
                      when desc.isNotEmpty) ...[
                    const SizedBox(height: AppSpacing.sm),
                    Text(desc),
                  ],
                  const SizedBox(height: AppSpacing.md),
                  Wrap(
                    spacing: AppSpacing.sm,
                    runSpacing: AppSpacing.sm,
                    children: [
                      if (path['may_edit'] == true) ...[
                        OutlinedButton.icon(
                          onPressed: _saving
                              ? null
                              : () async {
                                  final saved =
                                      await showDialog<DevelopmentJson>(
                                        context: context,
                                        builder: (_) =>
                                            _LearningPathDraftDialog(
                                              existing: path,
                                            ),
                                      );
                                  if (saved != null) await _reload();
                                },
                          icon: const Icon(Icons.edit_outlined),
                          label: const LocalizedText('Edit draft'),
                        ),
                        FilledButton.tonalIcon(
                          onPressed: _saving
                              ? null
                              : () async {
                                  final saved = await showDialog<bool>(
                                    context: context,
                                    builder: (_) => _LearningPathStepDialog(
                                      pathId: widget.pathId,
                                      versionToken: token,
                                      nextPosition: steps.length + 1,
                                    ),
                                  );
                                  if (saved == true) await _reload();
                                },
                          icon: const Icon(Icons.add),
                          label: const LocalizedText('Add learning step'),
                        ),
                      ],
                      if (path['may_publish'] == true)
                        FilledButton(
                          onPressed: _saving
                              ? null
                              : () => _transition('publish', token),
                          child: const LocalizedText('Publish learning path'),
                        ),
                      if (path['may_retire'] == true)
                        OutlinedButton(
                          onPressed: _saving
                              ? null
                              : () => _transition('retire', token),
                          child: const LocalizedText('Retire learning path'),
                        ),
                      if (path['may_enroll'] == true)
                        FilledButton.icon(
                          onPressed: _saving ? null : _enrollEmployee,
                          icon: const Icon(Icons.person_add_outlined),
                          label: const LocalizedText('Enroll employee'),
                        ),
                    ],
                  ),
                  const SizedBox(height: AppSpacing.lg),
                  Text(
                    context.tr('Learning steps'),
                    style: Theme.of(context).textTheme.titleSmall,
                  ),
                  const SizedBox(height: AppSpacing.xs),
                  if (steps.isEmpty)
                    const LocalizedText('No learning steps added yet.')
                  else
                    for (final step in steps)
                      Card(
                        child: ListTile(
                          title: Text(
                            '${step['position']}. ${developmentText(step['training_title'])} · v${step['version_number']}',
                          ),
                          subtitle: Text(
                            [
                              context.tr(
                                step['is_required'] == true
                                    ? 'Required'
                                    : 'Optional',
                              ),
                              developmentText(step['version_title']),
                            ].where((part) => part.isNotEmpty).join(' · '),
                          ),
                          trailing: path['may_edit'] == true
                              ? Row(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    IconButton(
                                      tooltip: context.tr('Edit'),
                                      onPressed: _saving
                                          ? null
                                          : () async {
                                              final saved =
                                                  await showDialog<bool>(
                                                    context: context,
                                                    builder: (_) =>
                                                        _LearningPathStepDialog(
                                                          pathId: widget.pathId,
                                                          versionToken: token,
                                                          nextPosition:
                                                              step['position']
                                                                  as int? ??
                                                              1,
                                                          existing: step,
                                                        ),
                                                  );
                                              if (saved == true) {
                                                await _reload();
                                              }
                                            },
                                      icon: const Icon(Icons.edit_outlined),
                                    ),
                                    IconButton(
                                      tooltip: context.tr('Remove'),
                                      onPressed: _saving
                                          ? null
                                          : () => _removeStep(
                                              step['id'] as int,
                                              token,
                                            ),
                                      icon: const Icon(Icons.delete_outline),
                                    ),
                                  ],
                                )
                              : null,
                        ),
                      ),
                  if (enrollments.isNotEmpty) ...[
                    const SizedBox(height: AppSpacing.lg),
                    Text(
                      context.tr('Enrollments'),
                      style: Theme.of(context).textTheme.titleSmall,
                    ),
                    const SizedBox(height: AppSpacing.xs),
                    for (final row in enrollments)
                      Card(
                        child: ListTile(
                          title: Text(developmentText(row['employee'])),
                          subtitle: Text(
                            [
                              developmentText(row['employee_code']),
                              developmentDate(context, row['enrolled_at']),
                            ].where((part) => part.isNotEmpty).join(' · '),
                          ),
                          trailing: const Icon(Icons.chevron_right),
                          onTap: () =>
                              context.push('/development/paths/${row['id']}'),
                        ),
                      ),
                  ],
                ],
              );
            },
          ),
    );
  }
}

class _LearningPathDraftDialog extends ConsumerStatefulWidget {
  const _LearningPathDraftDialog({this.existing});

  final DevelopmentJson? existing;

  @override
  ConsumerState<_LearningPathDraftDialog> createState() =>
      _LearningPathDraftDialogState();
}

class _LearningPathDraftDialogState
    extends ConsumerState<_LearningPathDraftDialog> {
  final _titleController = TextEditingController();
  final _descriptionController = TextEditingController();
  final _titleHiController = TextEditingController();
  final _descriptionHiController = TextEditingController();
  int? _eligibleRoleId;
  String? _eligibleRoleLabel;
  int? _previousRevisionId;
  String? _previousRevisionTitle;
  Object? _error;
  bool _saving = false;

  bool get _isEdit => widget.existing != null;

  @override
  void initState() {
    super.initState();
    final row = widget.existing;
    if (row != null) {
      _titleController.text = developmentText(row['raw_title'] ?? row['title']);
      _descriptionController.text = developmentText(
        row['raw_description'] ?? row['description'],
      );
      _titleHiController.text = developmentText(row['title_hi']);
      _descriptionHiController.text = developmentText(row['description_hi']);
      _eligibleRoleId = row['eligible_role_id'] as int?;
      _eligibleRoleLabel = developmentText(row['eligible_role']);
      _previousRevisionId = row['previous_revision_id'] as int?;
      _previousRevisionTitle = developmentText(row['previous_revision_title']);
    }
  }

  @override
  void dispose() {
    _titleController.dispose();
    _descriptionController.dispose();
    _titleHiController.dispose();
    _descriptionHiController.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    if (_saving) return;
    setState(() {
      _saving = true;
      _error = null;
    });
    final path = _isEdit
        ? 'path-catalog/${widget.existing!['id']}'
        : 'path-catalog';
    try {
      final language = ref.read(
        languageControllerProvider.select((state) => state.language),
      );
      final saved = await ref
          .read(developmentRepositoryProvider)
          .request(
            path,
            data: {
              'title': _titleController.text.trim(),
              'description': _descriptionController.text.trim(),
              'title_hi': _titleHiController.text.trim(),
              'description_hi': _descriptionHiController.text.trim(),
              'eligible_role_id': _eligibleRoleId,
              if (!_isEdit) 'previous_revision_id': _previousRevisionId,
              if (_isEdit && widget.existing!['version_token'] != null)
                'version_token': widget.existing!['version_token'],
            },
            language: language,
          );
      if (!mounted) return;
      Navigator.of(context).pop(saved);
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
        _isEdit ? 'Edit learning path' : 'New learning path',
      ),
      content: SizedBox(
        width: 440,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              DevelopmentMutationBanner(
                error: _error,
                onReload: _isEdit
                    ? () async =>
                          Navigator.of(context)
                              .pop({'id': widget.existing!['id']})
                    : null,
                confirmDiscardOnReload: _isEdit,
              ),
              TextField(
                controller: _titleController,
                decoration: InputDecoration(labelText: context.tr('Title')),
              ),
              const SizedBox(height: AppSpacing.sm),
              TextField(
                controller: _descriptionController,
                minLines: 2,
                maxLines: 3,
                decoration: InputDecoration(
                  labelText: context.tr('Description'),
                ),
              ),
              const SizedBox(height: AppSpacing.sm),
              TextField(
                controller: _titleHiController,
                decoration: InputDecoration(
                  labelText: context.tr('Hindi title'),
                ),
              ),
              const SizedBox(height: AppSpacing.sm),
              TextField(
                controller: _descriptionHiController,
                minLines: 2,
                maxLines: 3,
                decoration: InputDecoration(
                  labelText: context.tr('Hindi description'),
                ),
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
                          title: 'Select job role',
                          path: 'path-options',
                          kind: 'roles',
                        );
                        if (picked != null && mounted) {
                          setState(() {
                            _eligibleRoleId = picked['id'] as int?;
                            _eligibleRoleLabel = developmentText(
                              picked['title'],
                            );
                          });
                        }
                      },
                      child: Align(
                        alignment: Alignment.centerLeft,
                        child: Text(
                          '${context.tr('Eligible job role')}: ${_eligibleRoleLabel ?? context.tr('All roles')}',
                        ),
                      ),
                    ),
                  ),
                  if (_eligibleRoleId != null)
                    IconButton(
                      onPressed: () => setState(() {
                        _eligibleRoleId = null;
                        _eligibleRoleLabel = null;
                      }),
                      icon: const Icon(Icons.close),
                    ),
                ],
              ),
              if (!_isEdit) ...[
                const SizedBox(height: AppSpacing.sm),
                Row(
                  children: [
                    Expanded(
                      child: OutlinedButton(
                        onPressed: () async {
                          final picked = await showDevelopmentSearchPicker(
                            context,
                            ref,
                            title: 'Previous revision',
                            path: 'path-options',
                            kind: 'revisions',
                            subtitleBuilder: (row) =>
                                developmentStatus(context, row['status']),
                          );
                          if (picked != null && mounted) {
                            setState(() {
                              _previousRevisionId = picked['id'] as int?;
                              _previousRevisionTitle = developmentText(
                                picked['title'],
                              );
                            });
                          }
                        },
                        child: Align(
                          alignment: Alignment.centerLeft,
                          child: Text(
                            '${context.tr('Previous revision')}: ${_previousRevisionTitle ?? context.tr('None')}',
                          ),
                        ),
                      ),
                    ),
                    if (_previousRevisionId != null)
                      IconButton(
                        onPressed: () => setState(() {
                          _previousRevisionId = null;
                          _previousRevisionTitle = null;
                        }),
                        icon: const Icon(Icons.close),
                      ),
                  ],
                ),
              ],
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
          child: LocalizedText(_saving ? 'Saving...' : 'Save'),
        ),
      ],
    );
  }
}

class _LearningPathStepDialog extends ConsumerStatefulWidget {
  const _LearningPathStepDialog({
    required this.pathId,
    required this.versionToken,
    required this.nextPosition,
    this.existing,
  });

  final int pathId;
  final String? versionToken;
  final int nextPosition;
  final DevelopmentJson? existing;

  @override
  ConsumerState<_LearningPathStepDialog> createState() =>
      _LearningPathStepDialogState();
}

class _LearningPathStepDialogState
    extends ConsumerState<_LearningPathStepDialog> {
  late final TextEditingController _positionController = TextEditingController(
    text: '${widget.nextPosition}',
  );
  int? _versionId;
  String? _versionLabel;
  bool _isRequired = true;
  Object? _error;
  bool _saving = false;

  @override
  void initState() {
    super.initState();
    final row = widget.existing;
    if (row != null) {
      _versionId = row['training_version_id'] as int?;
      _versionLabel =
          '${developmentText(row['training_title'])} · v${row['version_number']}';
      _isRequired = row['is_required'] as bool? ?? true;
    }
  }

  @override
  void dispose() {
    _positionController.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    if (_saving) return;
    final position = int.tryParse(_positionController.text.trim());
    if (_versionId == null || position == null || position < 1) {
      setState(() => _error = 'Choose a published training version and order.');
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
            'path-catalog/${widget.pathId}/steps',
            data: {
              if (widget.existing != null) 'step_id': widget.existing!['id'],
              'training_version_id': _versionId,
              'position': position,
              'is_required': _isRequired,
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
        widget.existing == null ? 'Add learning step' : 'Edit learning step',
      ),
      content: SizedBox(
        width: 420,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (_error is String)
              Padding(
                padding: const EdgeInsets.only(bottom: AppSpacing.sm),
                child: Text(
                  context.tr(_error as String),
                  style: TextStyle(color: Theme.of(context).colorScheme.error),
                ),
              )
            else
              DevelopmentMutationBanner(
                error: _error,
                onReload: () async => Navigator.of(context).pop(true),
                confirmDiscardOnReload: true,
              ),
            OutlinedButton(
              onPressed: () async {
                final picked = await showDevelopmentSearchPicker(
                  context,
                  ref,
                  title: 'Select training version',
                  path: 'path-options',
                  kind: 'versions',
                  subtitleBuilder: (row) => [
                    developmentText(row['version_title']),
                    if (row['is_latest'] == true) context.tr('Latest'),
                  ].where((part) => part.isNotEmpty).join(' · '),
                );
                if (picked != null && mounted) {
                  setState(() {
                    _versionId = picked['id'] as int?;
                    _versionLabel = developmentText(picked['title']);
                  });
                }
              },
              child: Align(
                alignment: Alignment.centerLeft,
                child: Text(
                  _versionLabel ?? context.tr('Published training version'),
                ),
              ),
            ),
            const SizedBox(height: AppSpacing.sm),
            TextField(
              controller: _positionController,
              keyboardType: TextInputType.number,
              decoration: InputDecoration(labelText: context.tr('Step order')),
            ),
            SwitchListTile(
              contentPadding: EdgeInsets.zero,
              value: _isRequired,
              onChanged: (value) => setState(() => _isRequired = value),
              title: const LocalizedText('Required step'),
            ),
          ],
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

class PrerequisiteManagementScreen extends StatelessWidget {
  const PrerequisiteManagementScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const LocalizedText('Training prerequisites'),
        actions: const [GardensNeedHeaderMark()],
      ),
      body: const PrerequisiteCatalogBody(),
    );
  }
}

class PrerequisiteCatalogBody extends ConsumerStatefulWidget {
  const PrerequisiteCatalogBody({super.key});

  @override
  ConsumerState<PrerequisiteCatalogBody> createState() =>
      _PrerequisiteCatalogBodyState();
}

class _PrerequisiteCatalogBodyState
    extends ConsumerState<PrerequisiteCatalogBody> {
  final _searchController = TextEditingController();
  String _search = '';
  int _page = 1;
  Object? _error;

  @override
  void dispose() {
    _searchController.dispose();
    super.dispose();
  }

  DevelopmentQuery get _query => developmentQuery(
    'prerequisites',
    page: _page,
    search: _search.trim().isEmpty ? null : _search.trim(),
  );

  Future<void> _disable(DevelopmentJson row) async {
    final confirmed = await confirmDevelopmentAction(
      context,
      title: 'Disable prerequisite',
      message: context.tr('Disable prerequisite {required} for {training}?', {
        'required': developmentText(row['required_training']),
        'training': developmentText(row['training']),
      }),
      confirmLabel: 'Disable',
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    try {
      final language = ref.read(
        languageControllerProvider.select((state) => state.language),
      );
      await ref
          .read(developmentRepositoryProvider)
          .request(
            'prerequisites/${row['id']}/disable',
            data: const {},
            language: language,
          );
      if (mounted) ref.invalidate(developmentDataProvider);
    } catch (error) {
      if (mounted) setState(() => _error = error);
    }
  }

  @override
  Widget build(BuildContext context) {
    final provider = developmentDataProvider(_query);
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.all(AppSpacing.md),
          child: Column(
            children: [
              DevelopmentMutationBanner(error: _error),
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
                  const SizedBox(width: AppSpacing.xs),
                  FilledButton.icon(
                    onPressed: () async {
                      final saved = await showDialog<bool>(
                        context: context,
                        builder: (_) => const _PrerequisiteCreateDialog(),
                      );
                      if (saved == true && mounted) {
                        ref.invalidate(developmentDataProvider);
                      }
                    },
                    icon: const Icon(Icons.add),
                    label: const LocalizedText('Add'),
                  ),
                ],
              ),
            ],
          ),
        ),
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
                data: (payload) {
                  final rows = developmentRows(payload, 'results');
                  if (rows.isEmpty) {
                    return EmptyView(
                      message: context.tr(
                        'No training prerequisites configured.',
                      ),
                    );
                  }
                  return ListView(
                    padding: const EdgeInsets.symmetric(
                      horizontal: AppSpacing.md,
                    ),
                    children: [
                      for (final row in rows)
                        Card(
                          child: ListTile(
                            title: Text(developmentText(row['training'])),
                            subtitle: Text(
                              '${context.tr('Required training')}: ${developmentText(row['required_training'])} · ${context.statusLabel(row['is_active'] == true ? 'ACTIVE' : 'INACTIVE')}',
                            ),
                            trailing: row['is_active'] == true
                                ? TextButton(
                                    onPressed: () => _disable(row),
                                    child: const LocalizedText('Disable'),
                                  )
                                : null,
                          ),
                        ),
                      DevelopmentPager(
                        page: _page,
                        hasPrevious: payload['previous'] != null,
                        hasNext: payload['next'] != null,
                        onPageChanged: (next) => setState(() => _page = next),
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

class _PrerequisiteCreateDialog extends ConsumerStatefulWidget {
  const _PrerequisiteCreateDialog();

  @override
  ConsumerState<_PrerequisiteCreateDialog> createState() =>
      _PrerequisiteCreateDialogState();
}

class _PrerequisiteCreateDialogState
    extends ConsumerState<_PrerequisiteCreateDialog> {
  int? _trainingId;
  String? _trainingLabel;
  int? _requiredTrainingId;
  String? _requiredTrainingLabel;
  Object? _error;
  bool _saving = false;

  Future<void> _save() async {
    if (_saving) return;
    if (_trainingId == null || _requiredTrainingId == null) {
      setState(
        () => _error = 'Select both target and required training courses.',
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
      await ref
          .read(developmentRepositoryProvider)
          .request(
            'prerequisites',
            data: {
              'training_id': _trainingId,
              'required_training_id': _requiredTrainingId,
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
      title: const LocalizedText('Add prerequisite'),
      content: SizedBox(
        width: 420,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (_error is String)
              Padding(
                padding: const EdgeInsets.only(bottom: AppSpacing.sm),
                child: Text(
                  context.tr(_error as String),
                  style: TextStyle(color: Theme.of(context).colorScheme.error),
                ),
              )
            else
              DevelopmentMutationBanner(error: _error),
            OutlinedButton(
              onPressed: () async {
                final picked = await showDevelopmentSearchPicker(
                  context,
                  ref,
                  title: 'Training course',
                  path: 'prerequisite-options',
                  kind: 'trainings',
                );
                if (picked != null && mounted) {
                  setState(() {
                    _trainingId = picked['id'] as int?;
                    _trainingLabel = developmentText(picked['title']);
                  });
                }
              },
              child: Align(
                alignment: Alignment.centerLeft,
                child: Text(
                  '${context.tr('Training course')}: ${_trainingLabel ?? context.tr('Select')}',
                ),
              ),
            ),
            const SizedBox(height: AppSpacing.sm),
            OutlinedButton(
              onPressed: () async {
                final picked = await showDevelopmentSearchPicker(
                  context,
                  ref,
                  title: 'Required training',
                  path: 'prerequisite-options',
                  kind: 'required_trainings',
                );
                if (picked != null && mounted) {
                  setState(() {
                    _requiredTrainingId = picked['id'] as int?;
                    _requiredTrainingLabel = developmentText(picked['title']);
                  });
                }
              },
              child: Align(
                alignment: Alignment.centerLeft,
                child: Text(
                  '${context.tr('Required training')}: ${_requiredTrainingLabel ?? context.tr('Select')}',
                ),
              ),
            ),
          ],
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
