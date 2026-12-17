import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/presentation/components/api_error_view.dart';
import 'package:training_app/core/presentation/components/cinematic_components.dart';
import 'package:training_app/core/presentation/components/content_skeleton.dart';
import 'package:training_app/core/presentation/components/custom_card.dart';
import 'package:training_app/core/presentation/components/empty_view.dart';
import 'package:training_app/core/presentation/components/status_badge.dart';
import 'package:training_app/core/theme/app_colors.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/domain/models/management_models.dart';
import 'package:training_app/features/management/presentation/controllers/assignment_report_export_controller.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';
import 'package:training_app/features/management/presentation/widgets/management_metrics.dart';
import 'package:training_app/features/management/presentation/widgets/period_filter_bar.dart';

class DepartmentSummaryScreen extends ConsumerStatefulWidget {
  const DepartmentSummaryScreen({super.key});

  @override
  ConsumerState<DepartmentSummaryScreen> createState() =>
      _DepartmentSummaryScreenState();
}

class _DepartmentSummaryScreenState
    extends ConsumerState<DepartmentSummaryScreen> {
  DashboardPeriodQuery _periodQuery = const DashboardPeriodQuery();

  Future<void> _refresh() => ref
      .refresh(departmentSummaryProvider(_periodQuery).future)
      .then<void>((_) {});

  @override
  Widget build(BuildContext context) {
    final auth = ref.watch(authControllerProvider);
    if (auth is! AuthAuthenticated ||
        !canViewDepartmentSummary(auth.identity)) {
      return Scaffold(
        appBar: AppBar(title: const LocalizedText('Department summary')),
        body: const Center(
          child: LocalizedText(
            'You do not have permission to view departmental summary reports.',
          ),
        ),
      );
    }

    ref.listen<AssignmentReportExportState>(
      assignmentReportExportControllerProvider,
      (_, next) {
        if (!mounted) return;
        switch (next) {
          case AssignmentReportExportSuccess(:final itemCount):
            ScaffoldMessenger.of(context).showSnackBar(
              SnackBar(
                content: LocalizedText(
                  itemCount == 1
                      ? 'Department summary exported ({count} department).'
                      : 'Department summary exported ({count} departments).',
                  values: {'count': itemCount.toString()},
                ),
                backgroundColor: AppColors.statusSuccess,
              ),
            );
          case AssignmentReportExportCancelled():
            ScaffoldMessenger.of(context).showSnackBar(
              const SnackBar(content: LocalizedText('Export cancelled.')),
            );
          case AssignmentReportExportEmpty():
            ScaffoldMessenger.of(context).showSnackBar(
              const SnackBar(
                content: LocalizedText('No records available to export.'),
              ),
            );
          case AssignmentReportExportError(:final message):
            ScaffoldMessenger.of(context).showSnackBar(
              SnackBar(
                content: Text(context.tr(message)),
                backgroundColor: AppColors.error,
              ),
            );
          case AssignmentReportExportIdle():
          case AssignmentReportExportInProgress():
            break;
        }
      },
    );

    final summaryAsync = ref.watch(departmentSummaryProvider(_periodQuery));
    final canExport = canExportDepartmentSummary(auth.identity);
    final isExporting = ref.watch(
      assignmentReportExportControllerProvider,
    ) is AssignmentReportExportInProgress;

    return Scaffold(
      appBar: AppBar(
        title: const LocalizedText('Department summary'),
        actions: [
          if (canExport)
            IconButton(
              tooltip: context.tr('Export CSV'),
              icon: isExporting
                  ? const SizedBox(
                      width: 20,
                      height: 20,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Icon(Icons.download_rounded),
              onPressed: (isExporting || summaryAsync.isLoading)
                  ? null
                  : () => ref
                        .read(assignmentReportExportControllerProvider.notifier)
                        .exportDepartmentSummary(_periodQuery),
            ),
          IconButton(
            tooltip: context.tr('Refresh'),
            icon: const Icon(Icons.refresh),
            onPressed: summaryAsync.isLoading ? null : _refresh,
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _refresh,
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.all(AppSpacing.md),
          children: [
            PeriodFilterBar(
              query: _periodQuery,
              onChanged: (next) => setState(() => _periodQuery = next),
            ),
            const SizedBox(height: AppSpacing.md),
            ...summaryAsync.when<List<Widget>>(
              skipLoadingOnReload: false,
              skipLoadingOnRefresh: false,
              loading: () => const [
                CardListSkeleton(
                  message: 'Loading department summary...',
                  compact: true,
                ),
              ],
              error: (error, _) => [
                ApiErrorView(error: error, onRetry: _refresh),
              ],
              data: (page) {
                final metrics = page.metrics;
                return [
                  CinematicHero(
                    eyebrow: page.isCompany
                        ? 'Company workspace'
                        : 'Team workspace',
                    title: page.isCompany
                        ? 'Company department summary'
                        : 'Team department summary',
                    subtitle: page.isAggregateOnly
                        ? 'Aggregate completion metrics by historical department at assignment. Active employee headcount reflects current department staffing.'
                        : 'Departmental completion breakdown based on historical department at assignment.',
                    icon: Icons.bar_chart_outlined,
                    child: StatusBadge(
                      text: page.isAggregateOnly
                          ? 'Aggregate only'
                          : 'Operational',
                      status: BadgeStatus.info,
                    ),
                  ),
                  const SizedBox(height: AppSpacing.md),
                  ManagementMetricGrid(
                    highlightOverdue: metrics.overdue > 0,
                    values: {
                      context.tr('Total assignments'): '${metrics.total}',
                      context.tr('Completed'): '${metrics.completed}',
                      context.tr('In progress'): '${metrics.inProgress}',
                      context.tr('Overdue'): '${metrics.overdue}',
                      context.tr('Completion %'):
                          '${metrics.completionPercent.toStringAsFixed(1)}%',
                    },
                  ),
                  const SizedBox(height: AppSpacing.md),
                  SectionHeading(context.tr('Departments')),
                  if (page.results.isEmpty)
                    const EmptyView(
                      icon: Icons.apartment_outlined,
                      title: 'No departmental records',
                      message: 'No departments or assignments match the selected period.',
                    ),
                  for (final row in page.results)
                    Padding(
                      padding: const EdgeInsets.only(bottom: AppSpacing.md),
                      child: CustomCard(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Row(
                              children: [
                                Expanded(
                                  child: Text(
                                    row.departmentCode.isNotEmpty
                                        ? '${row.departmentName} (${row.departmentCode})'
                                        : row.departmentName,
                                    style: Theme.of(context)
                                        .textTheme
                                        .titleMedium,
                                  ),
                                ),
                                StatusBadge(
                                  text: row.isActive ? 'Active' : 'Inactive',
                                  status: row.isActive
                                      ? BadgeStatus.success
                                      : BadgeStatus.neutral,
                                ),
                              ],
                            ),
                            const SizedBox(height: AppSpacing.xs),
                            Text(
                              '${context.tr('Active employees')}: ${row.activeEmployeeCount} · ${context.tr('Completion %')}: ${row.completionPercent.toStringAsFixed(1)}%',
                              style: Theme.of(context).textTheme.bodyMedium,
                            ),
                            const SizedBox(height: AppSpacing.xs),
                            Wrap(
                              spacing: AppSpacing.sm,
                              runSpacing: AppSpacing.xs,
                              children: [
                                Text('${context.tr('Total')}: ${row.total}'),
                                Text(
                                  '${context.tr('Assigned')}: ${row.assigned}',
                                ),
                                Text(
                                  '${context.tr('In progress')}: ${row.inProgress}',
                                ),
                                Text(
                                  '${context.tr('Completed')}: ${row.completed}',
                                ),
                                Text(
                                  '${context.tr('Cancelled')}: ${row.cancelled}',
                                ),
                                Text(
                                  '${context.tr('Overdue')}: ${row.overdue}',
                                ),
                              ],
                            ),
                          ],
                        ),
                      ),
                    ),
                ];
              },
            ),
          ],
        ),
      ),
    );
  }
}
