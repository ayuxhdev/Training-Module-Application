import 'package:flutter/material.dart';
import 'package:training_app/core/localization/app_localizations.dart';

typedef ProfileFields = Map<String, Object?>;

Iterable<String> employeeFormMessages(Object? value) sync* {
  switch (value) {
    case String() when value.isNotEmpty:
      yield value;
    case Map():
      yield* value.values.expand(employeeFormMessages);
    case List():
      yield* value.expand(employeeFormMessages);
  }
}

/// Keeps existing dropdown interactions and adds search for larger directories.
class SearchableEmployeeChoice extends StatelessWidget {
  const SearchableEmployeeChoice({
    super.key,
    required this.initialValue,
    required this.decoration,
    required this.items,
    required this.onChanged,
    this.validator,
  });

  final int? initialValue;
  final InputDecoration decoration;
  final List<DropdownMenuItem<int>> items;
  final ValueChanged<int?>? onChanged;
  final FormFieldValidator<int>? validator;

  Future<void> _select(BuildContext context) async {
    var search = '';
    String label(Widget child) => switch (child) {
      Text(:final data) => data ?? '',
      LocalizedText(:final message) => context.tr(message),
      _ => '',
    };
    final value = await showDialog<int>(
      context: context,
      builder: (dialog) => StatefulBuilder(
        builder: (context, setState) {
          final matches = items
              .where((item) => label(item.child).toLowerCase().contains(search))
              .toList();
          return AlertDialog(
            title: Text(decoration.labelText ?? ''),
            content: SizedBox(
              width: 360,
              height: 320,
              child: Column(
                children: [
                  TextField(
                    decoration: InputDecoration(
                      labelText: context.tr('Search options'),
                    ),
                    onChanged: (value) =>
                        setState(() => search = value.trim().toLowerCase()),
                  ),
                  Expanded(
                    child: matches.isEmpty
                        ? const Center(
                            child: LocalizedText('No matching options.'),
                          )
                        : ListView.builder(
                            itemCount: matches.length,
                            itemBuilder: (context, index) => ListTile(
                              title: matches[index].child,
                              selected: matches[index].value == initialValue,
                              onTap: () =>
                                  Navigator.of(dialog)
                                      .pop(matches[index].value),
                            ),
                          ),
                  ),
                ],
              ),
            ),
            actions: [
              TextButton(
                onPressed: () => Navigator.of(dialog).pop(),
                child: const LocalizedText('Cancel'),
              ),
            ],
          );
        },
      ),
    );
    if (context.mounted && value != null) onChanged?.call(value);
  }

  @override
  Widget build(BuildContext context) => DropdownButtonFormField<int>(
    key: ValueKey(initialValue),
    initialValue: initialValue,
    isExpanded: true,
    decoration: decoration.copyWith(
      suffixIcon: IconButton(
        onPressed: onChanged == null || items.isEmpty
            ? null
            : () => _select(context),
        tooltip: context.tr('Search options'),
        icon: const Icon(Icons.search),
      ),
    ),
    items: items,
    onChanged: onChanged,
    validator: validator,
  );
}

String _dateValue(DateTime date) => date.toIso8601String().split('T').first;

class _ProfileDateField extends StatelessWidget {
  const _ProfileDateField(
    this.label,
    this.value,
    this.onChanged, {
    this.required = false,
    this.birth = false,
  });
  final String label;
  final String? value;
  final ValueChanged<String?>? onChanged;
  final bool required, birth;

  @override
  Widget build(BuildContext context) => FormField<String>(
    key: ValueKey(value),
    initialValue: value,
    validator: (value) =>
        required && value == null ? context.tr('Choose date') : null,
    builder: (field) => InputDecorator(
      decoration: InputDecoration(
        labelText: context.tr(label),
        errorText: field.errorText,
      ),
      child: Row(
        children: [
          Expanded(
            child: TextButton(
              onPressed: onChanged == null
                  ? null
                  : () async {
                      final initial =
                          DateTime.tryParse(value ?? '') ?? DateTime.now();
                      final now = DateTime.now();
                      final date = await showDatePicker(
                        context: context,
                        firstDate: initial.year < 1900
                            ? DateTime(initial.year)
                            : DateTime(1900),
                        lastDate: birth
                            ? now
                            : DateTime(
                                initial.year > 2100 ? initial.year : 2100,
                                12,
                                31,
                              ),
                        initialDate: birth && initial.isAfter(now)
                            ? now
                            : initial,
                      );
                      if (context.mounted && date != null) {
                        onChanged?.call(_dateValue(date));
                      }
                    },
              child: Text(value ?? context.tr('Choose date')),
            ),
          ),
          if (!required && value != null)
            IconButton(
              onPressed: onChanged == null ? null : () => onChanged!(null),
              tooltip: context.tr('Clear date'),
              icon: const Icon(Icons.clear),
            ),
        ],
      ),
    ),
  );
}

class EmployeePrivateFields extends StatefulWidget {
  const EmployeePrivateFields({
    super.key,
    this.initial = const {},
    required this.onChanged,
    required this.enabled,
  });
  final ProfileFields initial;
  final ValueChanged<ProfileFields> onChanged;
  final bool enabled;

  @override
  State<EmployeePrivateFields> createState() => _EmployeePrivateFieldsState();
}

class _EmployeePrivateFieldsState extends State<EmployeePrivateFields> {
  late final ProfileFields _values = {...widget.initial};
  final Map<String, List<ProfileFields>> _edits = {};

  void _emit() {
    widget.onChanged({
      for (final key in ['date_of_birth', 'personal_email', 'personal_phone'])
        if (_values[key] != widget.initial[key]) key: _values[key],
      for (final entry in _edits.entries)
        if (entry.value.isNotEmpty)
          entry.key: List<ProfileFields>.of(entry.value),
    });
  }

  List<ProfileFields> _rows(String section) {
    final edits = _edits[section] ?? [];
    final byId = {
      for (final edit in edits)
        if (edit['id'] != null) edit['id']: edit,
    };
    return [
      for (final row
          in (widget.initial[section] as List? ?? []).cast<ProfileFields>())
        byId[row['id']] ?? row,
      ...edits.where((row) => row['id'] == null),
    ].where((row) => row['delete'] != true).toList();
  }

  void _replace(String section, ProfileFields? old, ProfileFields value) {
    setState(() {
      final edits = _edits.putIfAbsent(section, () => []);
      edits.removeWhere(
        (row) =>
            identical(row, old) ||
            (old?['id'] != null && row['id'] == old?['id']),
      );
      if (value.isNotEmpty) edits.add(value);
    });
    _emit();
  }

  Future<void> _edit(String section, [ProfileFields? row]) async {
    final updated = await showDialog<ProfileFields>(
      context: context,
      builder: (_) => _ProfileRecordDialog(
        qualification: section == 'qualifications',
        initial: row ?? const {},
      ),
    );
    if (mounted && updated != null) _replace(section, row, updated);
  }

  Widget _records(String section, String title, String add, String titleKey) =>
      Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          LocalizedText(title, style: Theme.of(context).textTheme.titleSmall),
          for (final row in _rows(section))
            ListTile(
              contentPadding: EdgeInsets.zero,
              title: Text(row[titleKey] as String),
              onTap: widget.enabled ? () => _edit(section, row) : null,
              trailing: IconButton(
                tooltip: context.tr('Remove profile record'),
                icon: const Icon(Icons.remove_circle_outline),
                onPressed: widget.enabled
                    ? () => _replace(
                        section,
                        row,
                        row['id'] == null
                            ? {}
                            : {'id': row['id'], 'delete': true},
                      )
                    : null,
              ),
            ),
          TextButton.icon(
            icon: const Icon(Icons.add),
            onPressed: widget.enabled ? () => _edit(section) : null,
            label: LocalizedText(add),
          ),
        ],
      );

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      const SizedBox(height: 16),
      LocalizedText(
        'Personal information',
        style: Theme.of(context).textTheme.titleMedium,
      ),
      _ProfileDateField(
        'Date of birth',
        _values['date_of_birth'] as String?,
        widget.enabled
            ? (value) {
                setState(() => _values['date_of_birth'] = value);
                _emit();
              }
            : null,
        birth: true,
      ),
      for (final (key, label, limit, keyboard) in [
        ('personal_email', 'Personal email', 254, TextInputType.emailAddress),
        ('personal_phone', 'Personal phone', 40, TextInputType.phone),
      ])
        TextFormField(
          initialValue: _values[key] as String?,
          decoration: InputDecoration(labelText: context.tr(label)),
          keyboardType: keyboard,
          maxLength: limit,
          enabled: widget.enabled,
          onChanged: (value) {
            _values[key] = value.trim();
            _emit();
          },
        ),
      _records(
        'qualifications',
        'Qualifications',
        'Add qualification',
        'title',
      ),
      _records(
        'experiences',
        'Professional experience',
        'Add experience',
        'job_title',
      ),
    ],
  );
}

class _ProfileRecordDialog extends StatefulWidget {
  const _ProfileRecordDialog({
    required this.qualification,
    required this.initial,
  });
  final bool qualification;
  final ProfileFields initial;

  @override
  State<_ProfileRecordDialog> createState() => _ProfileRecordDialogState();
}

class _ProfileRecordDialogState extends State<_ProfileRecordDialog> {
  final _form = GlobalKey<FormState>();
  late final ProfileFields _values = {
    ...widget.initial,
    if (widget.qualification && !widget.initial.containsKey('kind'))
      'kind': 'EDUCATION',
  };

  Widget _input(
    String key,
    String label, {
    bool required = false,
    int? limit,
    bool year = false,
  }) => TextFormField(
    initialValue: _values[key]?.toString(),
    maxLength: limit,
    decoration: InputDecoration(labelText: context.tr(label)),
    keyboardType: year ? TextInputType.number : null,
    validator: (value) {
      final text = value?.trim() ?? '';
      if (required && text.isEmpty) {
        return context.tr('This field is required.');
      }
      if (year && text.isNotEmpty && int.tryParse(text) == null) {
        return context.tr('Enter a whole year.');
      }
      return null;
    },
    onChanged: (value) =>
        _values[key] = year ? int.tryParse(value.trim()) : value.trim(),
  );

  @override
  Widget build(BuildContext context) => AlertDialog(
    scrollable: true,
    title: LocalizedText(
      widget.qualification ? 'Qualification details' : 'Experience details',
    ),
    content: Form(
      key: _form,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (widget.qualification) ...[
            DropdownButtonFormField<String>(
              initialValue: _values['kind'] as String,
              isExpanded: true,
              decoration: InputDecoration(
                labelText: context.tr('Qualification type'),
              ),
              items: const [
                DropdownMenuItem(
                  value: 'EDUCATION',
                  child: LocalizedText('Education'),
                ),
                DropdownMenuItem(
                  value: 'PROFESSIONAL',
                  child: LocalizedText('Professional qualification'),
                ),
              ],
              onChanged: (value) => _values['kind'] = value,
            ),
            _input('title', 'Qualification title', required: true, limit: 150),
            _input('institution', 'Institution', limit: 150),
            _input('year_awarded', 'Award year', year: true, limit: 4),
          ] else ...[
            _input('employer', 'Employer', required: true, limit: 150),
            _input('job_title', 'Job title', required: true, limit: 150),
            for (final (key, label, required) in [
              ('started_on', 'Start date', true),
              ('ended_on', 'End date', false),
            ])
              _ProfileDateField(
                label,
                _values[key] as String?,
                (value) => setState(() => _values[key] = value),
                required: required,
              ),
            _input('description', 'Description'),
          ],
        ],
      ),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.of(context).pop(),
        child: const LocalizedText('Cancel'),
      ),
      FilledButton(
        onPressed: () {
          if (_form.currentState!.validate()) {
            Navigator.of(context).pop(_values);
          }
        },
        child: const LocalizedText('Save changes'),
      ),
    ],
  );
}
