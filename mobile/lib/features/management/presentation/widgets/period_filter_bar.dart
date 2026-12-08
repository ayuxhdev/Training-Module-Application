import 'package:flutter/material.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/presentation/components/custom_card.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/management/domain/models/management_models.dart';

class PeriodFilterBar extends StatelessWidget {
  final DashboardPeriodQuery query;
  final ValueChanged<DashboardPeriodQuery> onChanged;

  const PeriodFilterBar({
    super.key,
    required this.query,
    required this.onChanged,
  });

  static const dateBasisOptions = <MapEntry<String, String>>[
    MapEntry('assigned_at', 'Assigned date'),
    MapEntry('due_at', 'Deadline'),
    MapEntry('completed_at', 'Completed date'),
  ];

  static const periodOptions = <MapEntry<String, String>>[
    MapEntry('', 'All dates'),
    MapEntry('7d', 'Last 7 days'),
    MapEntry('30d', 'Last 30 days'),
    MapEntry('90d', 'Last 90 days'),
    MapEntry('ytd', 'Year to date'),
    MapEntry('custom', 'Custom range'),
  ];

  static String formatIsoDate(DateTime date) {
    final y = date.year.toString().padLeft(4, '0');
    final m = date.month.toString().padLeft(2, '0');
    final d = date.day.toString().padLeft(2, '0');
    return '$y-$m-$d';
  }

  Future<void> _pickDate(
    BuildContext context, {
    required bool isStart,
  }) async {
    final now = DateTime.now();
    final currentRaw = isStart ? query.dateFrom : query.dateTo;
    final initial = currentRaw != null ? DateTime.tryParse(currentRaw) : null;
    final firstDate = !isStart && query.dateFrom != null
        ? (DateTime.tryParse(query.dateFrom!) ?? DateTime(2020))
        : DateTime(2020);
    final lastDate = DateTime(now.year + 2, 12, 31);
    final safeInitial = () {
      final candidate = initial ?? now;
      if (candidate.isBefore(firstDate)) return firstDate;
      if (candidate.isAfter(lastDate)) return lastDate;
      return candidate;
    }();
    final picked = await showDatePicker(
      context: context,
      initialDate: safeInitial,
      firstDate: firstDate,
      lastDate: lastDate,
    );
    if (picked == null) return;
    final formatted = formatIsoDate(picked);
    if (isStart) {
      var nextTo = query.dateTo;
      if (nextTo != null) {
        final parsedTo = DateTime.tryParse(nextTo);
        if (parsedTo != null && parsedTo.isBefore(picked)) {
          nextTo = formatted;
        }
      }
      onChanged(
        query.copyWith(
          period: 'custom',
          dateFrom: formatted,
          dateTo: nextTo,
        ),
      );
    } else {
      onChanged(
        query.copyWith(
          period: 'custom',
          dateTo: formatted,
        ),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    final activePeriod = query.period ?? '';
    return CustomCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          LayoutBuilder(
            builder: (context, constraints) => Wrap(
              spacing: AppSpacing.sm,
              runSpacing: AppSpacing.sm,
              alignment: WrapAlignment.spaceBetween,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                ConstrainedBox(
                  constraints: BoxConstraints(maxWidth: constraints.maxWidth),
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      const Icon(Icons.date_range_outlined, size: 18),
                      const SizedBox(width: AppSpacing.xs),
                      Flexible(
                        child: Text(
                          context.tr('Period filter'),
                          style: Theme.of(context).textTheme.titleSmall,
                        ),
                      ),
                    ],
                  ),
                ),
                if (!query.isDefault)
                  TextButton.icon(
                    icon: const Icon(Icons.clear_all, size: 16),
                    label: const LocalizedText('Clear period'),
                    onPressed: () => onChanged(const DashboardPeriodQuery()),
                  ),
              ],
            ),
          ),
          const SizedBox(height: AppSpacing.sm),
          LayoutBuilder(
            builder: (context, constraints) {
              final narrow = constraints.maxWidth < 420;
              final basisField = DropdownButtonFormField<String>(
                isExpanded: true,
                initialValue: query.dateBasis,
                decoration: InputDecoration(
                  labelText: context.tr('Date field'),
                  isDense: true,
                ),
                items: dateBasisOptions
                    .map(
                      (entry) => DropdownMenuItem(
                        value: entry.key,
                        child: Text(
                          context.tr(entry.value),
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                    )
                    .toList(),
                onChanged: (val) {
                  if (val == null) return;
                  onChanged(query.copyWith(dateBasis: val));
                },
              );
              final periodField = DropdownButtonFormField<String>(
                isExpanded: true,
                initialValue: activePeriod,
                decoration: InputDecoration(
                  labelText: context.tr('Period'),
                  isDense: true,
                ),
                items: periodOptions
                    .map(
                      (entry) => DropdownMenuItem(
                        value: entry.key,
                        child: Text(
                          context.tr(entry.value),
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                    )
                    .toList(),
                onChanged: (val) {
                  if (val == null) return;
                  if (val == 'custom') {
                    onChanged(query.copyWith(period: 'custom'));
                  } else {
                    onChanged(
                      query.copyWith(
                        period: val,
                        clearDateFrom: true,
                        clearDateTo: true,
                      ),
                    );
                  }
                },
              );
              if (narrow) {
                return Column(
                  children: [
                    basisField,
                    const SizedBox(height: AppSpacing.sm),
                    periodField,
                  ],
                );
              }
              return Row(
                children: [
                  Expanded(child: basisField),
                  const SizedBox(width: AppSpacing.sm),
                  Expanded(child: periodField),
                ],
              );
            },
          ),
          if (activePeriod == 'custom' ||
              (query.dateFrom?.isNotEmpty ?? false) ||
              (query.dateTo?.isNotEmpty ?? false)) ...[
            const SizedBox(height: AppSpacing.sm),
            LayoutBuilder(
              builder: (context, constraints) => Wrap(
                spacing: AppSpacing.sm,
                runSpacing: AppSpacing.xs,
                children: [
                  ConstrainedBox(
                    constraints: BoxConstraints(maxWidth: constraints.maxWidth),
                    child: OutlinedButton(
                      onPressed: () => _pickDate(context, isStart: true),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          const Icon(Icons.calendar_today_outlined, size: 16),
                          const SizedBox(width: AppSpacing.xs),
                          Flexible(
                            child: Text(
                              query.dateFrom?.isNotEmpty == true
                                  ? '${context.tr('From date')}: ${query.dateFrom}'
                                  : context.tr('From date'),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                  ConstrainedBox(
                    constraints: BoxConstraints(maxWidth: constraints.maxWidth),
                    child: OutlinedButton(
                      onPressed: () => _pickDate(context, isStart: false),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          const Icon(Icons.event_outlined, size: 16),
                          const SizedBox(width: AppSpacing.xs),
                          Flexible(
                            child: Text(
                              query.dateTo?.isNotEmpty == true
                                  ? '${context.tr('To date')}: ${query.dateTo}'
                                  : context.tr('To date'),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ],
        ],
      ),
    );
  }
}
