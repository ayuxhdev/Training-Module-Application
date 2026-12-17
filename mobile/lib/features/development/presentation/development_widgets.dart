import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/localization/language_controller.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/development/data/development_repository.dart';

import 'development_formatting.dart';

String? describeDevelopmentMutationError(
  BuildContext context,
  Object error, {
  String fallback = 'Could not save changes.',
}) {
  if (error is ApiError) {
    if (error.statusCode == 400) {
      return developmentErrorMessage(context, error, fallback: fallback);
    }
    if (error.statusCode == 401) {
      return context.tr(error.message);
    }
    if (error.statusCode == 403) {
      return context.tr('You do not have permission for this action.');
    }
    if (error.statusCode == 404) {
      return context.tr('This record is no longer available.');
    }
    if (error.statusCode == 409) {
      return context.tr(
        error.message.isNotEmpty && error.message != 'An API error occurred.'
            ? error.message
            : 'This record changed. Reload the current details before saving.',
      );
    }
    if (error.code == 'network_failure' || error.code == 'timeout') {
      return context.tr(error.message);
    }
    return context.tr(error.message);
  }
  return context.tr(fallback);
}

class DevelopmentMutationBanner extends ConsumerStatefulWidget {
  const DevelopmentMutationBanner({
    required this.error,
    this.onReload,
    this.confirmDiscardOnReload = false,
    super.key,
  });

  final Object? error;
  final Future<void> Function()? onReload;
  final bool confirmDiscardOnReload;

  @override
  ConsumerState<DevelopmentMutationBanner> createState() =>
      _DevelopmentMutationBannerState();
}

class _DevelopmentMutationBannerState
    extends ConsumerState<DevelopmentMutationBanner> {
  @override
  void initState() {
    super.initState();
    _revealError();
  }

  @override
  void didUpdateWidget(DevelopmentMutationBanner oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.error != widget.error) _revealError();
  }

  void _revealError() {
    if (widget.error == null) return;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && widget.error != null) {
        Scrollable.ensureVisible(
          context,
          duration: const Duration(milliseconds: 180),
        );
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final err = widget.error;
    if (err == null) return const SizedBox.shrink();
    final api = err is ApiError ? err : null;
    final retryAuthRequired =
        api?.statusCode == 401 && api?.code == 'authentication_retry_required';
    final sessionEnded = api?.statusCode == 401 && !retryAuthRequired;
    final conflict = api?.statusCode == 409;
    final message =
        describeDevelopmentMutationError(context, err) ??
        context.tr('Could not save changes.');

    return Card(
      color: Theme.of(context).colorScheme.errorContainer,
      margin: const EdgeInsets.only(bottom: AppSpacing.md),
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.sm),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Semantics(
              liveRegion: true,
              child: Text(
                message,
                style: TextStyle(
                  color: Theme.of(context).colorScheme.onErrorContainer,
                ),
              ),
            ),
            if (sessionEnded) ...[
              const SizedBox(height: AppSpacing.xs),
              TextButton(
                onPressed: () =>
                    ref.read(authControllerProvider.notifier).logout(),
                child: const LocalizedText('Sign in'),
              ),
            ],
            if ((conflict || retryAuthRequired) && widget.onReload != null) ...[
              const SizedBox(height: AppSpacing.xs),
              TextButton(
                onPressed: () async {
                  if (widget.confirmDiscardOnReload) {
                    final confirmed = await confirmDevelopmentAction(
                      context,
                      title: 'Reload current details?',
                      message: 'Your unsaved changes will be discarded.',
                      confirmLabel: 'Reload',
                    );
                    if (!confirmed || !context.mounted) return;
                  }
                  await widget.onReload!();
                },
                child: const LocalizedText('Reload'),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

Future<bool> confirmDevelopmentAction(
  BuildContext context, {
  required String title,
  required String message,
  required String confirmLabel,
  bool destructive = false,
}) async {
  final result = await showDialog<bool>(
    context: context,
    builder: (dialogContext) => AlertDialog(
      title: LocalizedText(title),
      content: LocalizedText(message),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(dialogContext).pop(false),
          child: const LocalizedText('Cancel'),
        ),
        FilledButton(
          style: destructive
              ? FilledButton.styleFrom(
                  backgroundColor: Theme.of(dialogContext).colorScheme.error,
                )
              : null,
          onPressed: () => Navigator.of(dialogContext).pop(true),
          child: LocalizedText(confirmLabel),
        ),
      ],
    ),
  );
  return result == true;
}

class DevelopmentPager extends StatelessWidget {
  const DevelopmentPager({
    required this.page,
    required this.hasPrevious,
    required this.hasNext,
    required this.onPageChanged,
    super.key,
  });

  final int page;
  final bool hasPrevious;
  final bool hasNext;
  final ValueChanged<int> onPageChanged;

  @override
  Widget build(BuildContext context) {
    if (!hasPrevious && !hasNext) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(top: AppSpacing.md),
      child: Wrap(
        alignment: WrapAlignment.spaceBetween,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          TextButton(
            onPressed: hasPrevious ? () => onPageChanged(page - 1) : null,
            child: const LocalizedText('Previous'),
          ),
          Text(context.tr('Page {page}', {'page': context.number(page)})),
          TextButton(
            onPressed: hasNext ? () => onPageChanged(page + 1) : null,
            child: const LocalizedText('Next'),
          ),
        ],
      ),
    );
  }
}

class DevelopmentDatePickerField extends StatelessWidget {
  const DevelopmentDatePickerField({
    required this.label,
    required this.value,
    required this.onChanged,
    this.firstDate,
    this.lastDate,
    this.allowClear = false,
    this.enabled = true,
    super.key,
  });

  final String label;
  final DateTime? value;
  final ValueChanged<DateTime?> onChanged;
  final DateTime? firstDate;
  final DateTime? lastDate;
  final bool allowClear;
  final bool enabled;

  @override
  Widget build(BuildContext context) {
    final text = value == null
        ? context.tr('Not selected')
        : MaterialLocalizations.of(context).formatMediumDate(value!);
    return Row(
      children: [
        Expanded(
          child: OutlinedButton.icon(
            onPressed: enabled
                ? () async {
                    final now = DateTime.now();
                    final initial =
                        value ?? DateTime(now.year, now.month, now.day);
                    final min = firstDate ?? DateTime(2000);
                    final max = lastDate ?? DateTime(2100);
                    final clamped = initial.isBefore(min)
                        ? min
                        : initial.isAfter(max)
                        ? max
                        : initial;
                    final picked = await showDatePicker(
                      context: context,
                      initialDate: clamped,
                      firstDate: min,
                      lastDate: max,
                    );
                    if (context.mounted && picked != null) onChanged(picked);
                  }
                : null,
            icon: const Icon(Icons.calendar_today_outlined, size: 18),
            label: Text('${context.tr(label)}: $text'),
          ),
        ),
        if (allowClear && value != null && enabled)
          IconButton(
            tooltip: context.tr('Clear'),
            onPressed: () => onChanged(null),
            icon: const Icon(Icons.close),
          ),
      ],
    );
  }
}

Future<DevelopmentJson?> showDevelopmentSearchPicker(
  BuildContext context,
  WidgetRef ref, {
  required String title,
  required String path,
  String? kind,
  int? employeeId,
  int? milestoneId,
  String Function(DevelopmentJson row)? labelBuilder,
  String? Function(DevelopmentJson row)? subtitleBuilder,
  Future<DevelopmentJson> Function(
    Map<String, Object> query,
    String language,
    CancelToken request,
  )?
  fetch,
}) {
  return showDialog<DevelopmentJson>(
    context: context,
    builder: (_) => _SearchPickerDialog(
      title: title,
      path: path,
      kind: kind,
      employeeId: employeeId,
      milestoneId: milestoneId,
      labelBuilder: labelBuilder,
      subtitleBuilder: subtitleBuilder,
      fetch: fetch,
    ),
  );
}

class _SearchPickerDialog extends ConsumerStatefulWidget {
  const _SearchPickerDialog({
    required this.title,
    required this.path,
    this.kind,
    this.employeeId,
    this.milestoneId,
    this.labelBuilder,
    this.subtitleBuilder,
    this.fetch,
  });

  final String title;
  final String path;
  final String? kind;
  final int? employeeId;
  final int? milestoneId;
  final String Function(DevelopmentJson row)? labelBuilder;
  final String? Function(DevelopmentJson row)? subtitleBuilder;
  final Future<DevelopmentJson> Function(
    Map<String, Object>,
    String,
    CancelToken,
  )?
  fetch;

  @override
  ConsumerState<_SearchPickerDialog> createState() =>
      _SearchPickerDialogState();
}

class _SearchPickerDialogState extends ConsumerState<_SearchPickerDialog> {
  final _searchController = TextEditingController();
  String _search = '';
  int _page = 1;
  bool _loading = true;
  Object? _error;
  List<DevelopmentJson> _items = const [];
  bool _hasNext = false;
  bool _hasPrevious = false;
  CancelToken? _request;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _request?.cancel();
    _searchController.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    _request?.cancel();
    final request = CancelToken();
    _request = request;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final language = ref.read(
        languageControllerProvider.select((state) => state.language),
      );
      final query = <String, Object>{
        'kind': ?widget.kind,
        'employee_id': ?widget.employeeId,
        'milestone_id': ?widget.milestoneId,
        if (_search.trim().isNotEmpty) 'search': _search.trim(),
        if (_page > 1) 'page': _page,
      };
      final fetch = widget.fetch;
      final data = fetch != null
          ? await fetch(query, language, request)
          : await ref
                .read(developmentRepositoryProvider)
                .request(
                  widget.path,
                  language: language,
                  cancelToken: request,
                  query: query,
                );
      if (!mounted || request != _request) return;
      setState(() {
        _items = developmentRows(data, 'results');
        _hasNext = data['next'] != null;
        _hasPrevious = data['previous'] != null;
        _loading = false;
      });
    } catch (error) {
      if (!mounted || request != _request) return;
      if (isInvalidDevelopmentPageError(error, _page)) {
        _page = 1;
        await _load();
        return;
      }
      setState(() {
        _error = error;
        _loading = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: LocalizedText(widget.title),
      content: SizedBox(
        width: 420,
        height: 360,
        child: Column(
          children: [
            TextField(
              controller: _searchController,
              decoration: InputDecoration(
                labelText: context.tr('Search'),
                prefixIcon: const Icon(Icons.search),
                suffixIcon: IconButton(
                  tooltip: context.tr('Search'),
                  onPressed: () {
                    _search = _searchController.text;
                    _page = 1;
                    _load();
                  },
                  icon: const Icon(Icons.arrow_forward),
                ),
              ),
              textInputAction: TextInputAction.search,
              onSubmitted: (value) {
                _search = value;
                _page = 1;
                _load();
              },
            ),
            const SizedBox(height: AppSpacing.sm),
            Expanded(
              child: _loading
                  ? const Center(child: CircularProgressIndicator())
                  : _error != null
                  ? Center(
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Text(
                            describeDevelopmentMutationError(
                                  context,
                                  _error!,
                                  fallback: 'Could not load options.',
                                ) ??
                                '',
                            textAlign: TextAlign.center,
                          ),
                          TextButton(
                            onPressed: _load,
                            child: const LocalizedText('Retry'),
                          ),
                        ],
                      ),
                    )
                  : _items.isEmpty
                  ? const Center(
                      child: LocalizedText('No matching records found.'),
                    )
                  : ListView.builder(
                      itemCount: _items.length,
                      itemBuilder: (context, index) {
                        final row = _items[index];
                        final titleText = widget.labelBuilder != null
                            ? widget.labelBuilder!(row)
                            : developmentText(
                                row['title'] ?? row['name'] ?? row['employee'],
                              );
                        final subtitleText = widget.subtitleBuilder != null
                            ? widget.subtitleBuilder!(row)
                            : developmentText(
                                row['subtitle'] ??
                                    row['code'] ??
                                    row['job_role'] ??
                                    row['description'],
                              );
                        return ListTile(
                          title: Text(titleText),
                          subtitle:
                              subtitleText != null && subtitleText.isNotEmpty
                              ? Text(subtitleText)
                              : null,
                          onTap: () => Navigator.of(context).pop(row),
                        );
                      },
                    ),
            ),
            DevelopmentPager(
              page: _page,
              hasPrevious: _hasPrevious,
              hasNext: _hasNext,
              onPageChanged: (nextPage) {
                _page = nextPage;
                _load();
              },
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
}
