import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/localization/language_controller.dart';
import 'package:training_app/core/presentation/components/empty_view.dart';
import 'package:training_app/core/presentation/components/gardens_need_logo.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/development/data/development_repository.dart';

import 'development_formatting.dart';
import 'development_widgets.dart';

const _configSections = [
  ('rating-scales', 'Rating scales'),
  ('rating-levels', 'Rating levels'),
  ('competencies', 'Competencies'),
  ('role-targets', 'Job-role targets'),
  ('training-mappings', 'Training mappings'),
];

class CompetencyConfigScreen extends ConsumerStatefulWidget {
  const CompetencyConfigScreen({super.key});

  @override
  ConsumerState<CompetencyConfigScreen> createState() =>
      _CompetencyConfigScreenState();
}

class _CompetencyConfigScreenState
    extends ConsumerState<CompetencyConfigScreen> {
  String _section = 'rating-scales';
  String _search = '';
  int _page = 1;
  final _searchController = TextEditingController();

  @override
  void dispose() {
    _searchController.dispose();
    super.dispose();
  }

  DevelopmentQuery get _query => developmentQuery(
    'competency-config/$_section',
    page: _page,
    search: _search.trim().isEmpty ? null : _search.trim(),
  );

  Future<void> _openEditor([DevelopmentJson? record]) async {
    final saved = await showDialog<bool>(
      context: context,
      builder: (_) =>
          _CompetencyConfigEditorDialog(section: _section, existing: record),
    );
    if (saved == true && mounted) {
      ref.invalidate(developmentDataProvider);
    }
  }

  @override
  Widget build(BuildContext context) {
    final provider = developmentDataProvider(_query);
    return Scaffold(
      appBar: AppBar(
        title: const LocalizedText('Competency configuration'),
        actions: [
          IconButton(
            tooltip: context.tr('Add'),
            onPressed: () => _openEditor(),
            icon: const Icon(Icons.add),
          ),
          const GardensNeedHeaderMark(),
        ],
      ),
      body: Column(
        children: [
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.fromLTRB(
              AppSpacing.md,
              AppSpacing.sm,
              AppSpacing.md,
              0,
            ),
            child: Row(
              children: [
                for (final entry in _configSections)
                  Padding(
                    padding: const EdgeInsets.only(right: AppSpacing.xs),
                    child: ChoiceChip(
                      label: LocalizedText(entry.$2),
                      selected: _section == entry.$1,
                      onSelected: (_) => setState(() {
                        _section = entry.$1;
                        _page = 1;
                      }),
                    ),
                  ),
              ],
            ),
          ),
          Padding(
            padding: const EdgeInsets.all(AppSpacing.md),
            child: Row(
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
                        message: context.tr('No configuration records found.'),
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
                              title: Text(_rowTitle(row)),
                              subtitle: Text(_rowSubtitle(context, row)),
                              trailing: const Icon(Icons.edit_outlined),
                              onTap: () => _openEditor(row),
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
      ),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: () => _openEditor(),
        icon: const Icon(Icons.add),
        label: const LocalizedText('Create'),
      ),
    );
  }

  String _rowTitle(DevelopmentJson row) => switch (_section) {
    'rating-levels' =>
      '${row['scale_name']}: ${row['label']} (${row['value']})',
    'role-targets' => '${row['job_role_name']} — ${row['competency_name']}',
    'training-mappings' =>
      '${row['competency_name']} — ${row['training_title']}',
    _ => developmentText(row['name']),
  };

  String _rowSubtitle(BuildContext context, DevelopmentJson row) {
    final parts = <String>[
      if (_section == 'role-targets')
        developmentText(row['expected_level_label']),
      if (row['description'] case final String text when text.isNotEmpty) text,
      if (row.containsKey('is_active'))
        context.statusLabel(row['is_active'] == true ? 'ACTIVE' : 'INACTIVE'),
    ];
    return parts.where((entry) => entry.isNotEmpty).join(' · ');
  }
}

class _CompetencyConfigEditorDialog extends ConsumerStatefulWidget {
  const _CompetencyConfigEditorDialog({required this.section, this.existing});

  final String section;
  final DevelopmentJson? existing;

  @override
  ConsumerState<_CompetencyConfigEditorDialog> createState() =>
      _CompetencyConfigEditorDialogState();
}

class _CompetencyConfigEditorDialogState
    extends ConsumerState<_CompetencyConfigEditorDialog> {
  final _scrollController = ScrollController();
  final _nameController = TextEditingController();
  final _descriptionController = TextEditingController();
  final _valueController = TextEditingController();

  bool _isActive = true;
  int? _scaleId;
  String? _scaleLabel;
  int? _jobRoleId;
  String? _jobRoleLabel;
  int? _competencyId;
  String? _competencyLabel;
  int? _expectedLevelId;
  String? _expectedLevelLabel;
  int? _trainingId;
  String? _trainingLabel;
  String? _versionToken;
  Object? _error;
  bool _saving = false;
  bool _dirty = false;

  bool get _isEdit => widget.existing != null;

  @override
  void initState() {
    super.initState();
    _applyRecord(widget.existing);
  }

  void _applyRecord(DevelopmentJson? row) {
    if (row == null) return;
    _versionToken = row['version_token'] as String?;
    _isActive = row['is_active'] as bool? ?? true;
    _nameController.text = developmentText(row['name'] ?? row['label']);
    _descriptionController.text = developmentText(row['description']);
    if (row['value'] != null) {
      _valueController.text = '${row['value']}';
    }
    _scaleId = row['scale_id'] as int?;
    _scaleLabel = developmentText(row['scale_name']);
    _jobRoleId = row['job_role_id'] as int?;
    _jobRoleLabel = developmentText(row['job_role_name']);
    _competencyId = row['competency_id'] as int?;
    _competencyLabel = developmentText(row['competency_name']);
    _expectedLevelId = row['expected_level_id'] as int?;
    _expectedLevelLabel = developmentText(row['expected_level_label']);
    _trainingId = row['training_id'] as int?;
    _trainingLabel = developmentText(row['training_title']);
  }

  @override
  void dispose() {
    _scrollController.dispose();
    _nameController.dispose();
    _descriptionController.dispose();
    _valueController.dispose();
    super.dispose();
  }

  Future<void> _reloadCurrent() async {
    final existing = widget.existing;
    if (existing == null) return;
    final language = ref.read(
      languageControllerProvider.select((state) => state.language),
    );
    try {
      final fresh = await ref
          .read(developmentRepositoryProvider)
          .request(
            'competency-config/${widget.section}/${existing['id']}',
            language: language,
          );
      if (!mounted) return;
      setState(() {
        _applyRecord(fresh);
        _error = null;
        _dirty = false;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() => _error = error);
    }
  }

  Future<void> _pick(
    String kind,
    String title,
    void Function(DevelopmentJson picked) onSelected,
  ) async {
    final picked = await showDevelopmentSearchPicker(
      context,
      ref,
      title: title,
      path: 'competency-config-options',
      kind: kind,
    );
    if (picked != null && mounted) {
      setState(() {
        _dirty = true;
        onSelected(picked);
      });
    }
  }

  Future<void> _save() async {
    if (_saving) return;
    setState(() {
      _saving = true;
      _error = null;
    });
    final payload = <String, Object?>{};
    switch (widget.section) {
      case 'rating-scales':
      case 'competencies':
        payload['name'] = _nameController.text.trim();
        payload['description'] = _descriptionController.text.trim();
        payload['is_active'] = _isActive;
      case 'rating-levels':
        if (!_isEdit) {
          payload['scale_id'] = _scaleId;
          payload['value'] = int.tryParse(_valueController.text.trim());
        }
        payload['label'] = _nameController.text.trim();
      case 'role-targets':
        if (!_isEdit) {
          payload['job_role_id'] = _jobRoleId;
          payload['competency_id'] = _competencyId;
        }
        payload['expected_level_id'] = _expectedLevelId;
        payload['is_active'] = _isActive;
      case 'training-mappings':
        if (!_isEdit) {
          payload['training_id'] = _trainingId;
          payload['competency_id'] = _competencyId;
        }
        payload['is_active'] = _isActive;
    }
    if (_isEdit && _versionToken != null && _versionToken!.isNotEmpty) {
      payload['version_token'] = _versionToken;
    }
    final path = _isEdit
        ? 'competency-config/${widget.section}/${widget.existing!['id']}'
        : 'competency-config/${widget.section}';
    try {
      final language = ref.read(
        languageControllerProvider.select((state) => state.language),
      );
      await ref
          .read(developmentRepositoryProvider)
          .request(path, data: payload, language: language);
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
    return AlertDialog(
      title: LocalizedText(
        _isEdit ? 'Edit configuration' : 'New configuration',
      ),
      content: SizedBox(
        width: 420,
        child: SingleChildScrollView(
          controller: _scrollController,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              DevelopmentMutationBanner(
                error: _error,
                onReload: _isEdit ? _reloadCurrent : null,
                confirmDiscardOnReload: _dirty,
              ),
              if (widget.section == 'rating-scales' ||
                  widget.section == 'competencies') ...[
                TextField(
                  controller: _nameController,
                  onChanged: (_) => _dirty = true,
                  decoration: InputDecoration(labelText: context.tr('Name')),
                ),
                const SizedBox(height: AppSpacing.sm),
                TextField(
                  controller: _descriptionController,
                  minLines: 2,
                  maxLines: 4,
                  onChanged: (_) => _dirty = true,
                  decoration: InputDecoration(
                    labelText: context.tr('Description'),
                  ),
                ),
                SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  value: _isActive,
                  onChanged: (val) => setState(() {
                    _dirty = true;
                    _isActive = val;
                  }),
                  title: const LocalizedText('Active'),
                ),
              ] else if (widget.section == 'rating-levels') ...[
                _SelectorRow(
                  label: 'Rating scale',
                  value: _scaleLabel,
                  readOnly: _isEdit,
                  onTap: () => _pick('scales', 'Select rating scale', (row) {
                    _scaleId = row['id'] as int?;
                    _scaleLabel = developmentText(row['title']);
                  }),
                ),
                const SizedBox(height: AppSpacing.sm),
                TextField(
                  controller: _valueController,
                  readOnly: _isEdit,
                  keyboardType: TextInputType.number,
                  onChanged: (_) => _dirty = true,
                  decoration: InputDecoration(
                    labelText: context.tr('Numeric value'),
                  ),
                ),
                const SizedBox(height: AppSpacing.sm),
                TextField(
                  controller: _nameController,
                  onChanged: (_) => _dirty = true,
                  decoration: InputDecoration(labelText: context.tr('Label')),
                ),
              ] else if (widget.section == 'role-targets') ...[
                _SelectorRow(
                  label: 'Job role',
                  value: _jobRoleLabel,
                  readOnly: _isEdit,
                  onTap: () => _pick('job_roles', 'Select job role', (row) {
                    _jobRoleId = row['id'] as int?;
                    _jobRoleLabel = developmentText(row['title']);
                  }),
                ),
                const SizedBox(height: AppSpacing.sm),
                _SelectorRow(
                  label: 'Competency',
                  value: _competencyLabel,
                  readOnly: _isEdit,
                  onTap: () =>
                      _pick('competencies', 'Select competency', (row) {
                        _competencyId = row['id'] as int?;
                        _competencyLabel = developmentText(row['title']);
                      }),
                ),
                const SizedBox(height: AppSpacing.sm),
                _SelectorRow(
                  label: 'Expected level',
                  value: _expectedLevelLabel,
                  onTap: () => _pick('levels', 'Select expected level', (row) {
                    _expectedLevelId = row['id'] as int?;
                    _expectedLevelLabel = developmentText(row['title']);
                  }),
                ),
                SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  value: _isActive,
                  onChanged: (val) => setState(() {
                    _dirty = true;
                    _isActive = val;
                  }),
                  title: const LocalizedText('Active'),
                ),
              ] else ...[
                _SelectorRow(
                  label: 'Training course',
                  value: _trainingLabel,
                  readOnly: _isEdit,
                  onTap: () =>
                      _pick('trainings', 'Select training course', (row) {
                        _trainingId = row['id'] as int?;
                        _trainingLabel = developmentText(row['title']);
                      }),
                ),
                const SizedBox(height: AppSpacing.sm),
                _SelectorRow(
                  label: 'Competency',
                  value: _competencyLabel,
                  readOnly: _isEdit,
                  onTap: () =>
                      _pick('competencies', 'Select competency', (row) {
                        _competencyId = row['id'] as int?;
                        _competencyLabel = developmentText(row['title']);
                      }),
                ),
                SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  value: _isActive,
                  onChanged: (val) => setState(() {
                    _dirty = true;
                    _isActive = val;
                  }),
                  title: const LocalizedText('Active'),
                ),
              ],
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

class _SelectorRow extends StatelessWidget {
  const _SelectorRow({
    required this.label,
    required this.value,
    required this.onTap,
    this.readOnly = false,
  });

  final String label;
  final String? value;
  final VoidCallback onTap;
  final bool readOnly;

  @override
  Widget build(BuildContext context) {
    final text = value != null && value!.isNotEmpty
        ? value!
        : context.tr('Select');
    return OutlinedButton(
      onPressed: readOnly ? null : onTap,
      child: Align(
        alignment: Alignment.centerLeft,
        child: Text('${context.tr(label)}: $text'),
      ),
    );
  }
}
