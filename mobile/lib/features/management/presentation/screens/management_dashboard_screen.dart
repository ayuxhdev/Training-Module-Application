import 'package:flutter/material.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/presentation/components/gardens_need_logo.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/presentation/components/cinematic_components.dart';
import 'package:training_app/core/presentation/components/content_skeleton.dart';
import 'package:training_app/core/presentation/components/custom_card.dart';
import 'package:training_app/core/presentation/components/status_badge.dart';
import 'package:training_app/core/theme/app_colors.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/core/presentation/formatters/date_labels.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/domain/models/authenticated_identity.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/domain/models/management_models.dart';
import 'package:training_app/features/management/presentation/controllers/assignment_report_export_controller.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';
import 'package:training_app/features/management/presentation/widgets/read_only_page.dart';
import 'package:training_app/features/management/presentation/widgets/management_metrics.dart';
import 'package:training_app/features/management/presentation/widgets/period_filter_bar.dart';

class ManagementDashboardScreen extends ConsumerStatefulWidget {
  const ManagementDashboardScreen({super.key});

  @override
  ConsumerState<ManagementDashboardScreen> createState() =>
      _ManagementDashboardScreenState();
}

class _ManagementDashboardScreenState
    extends ConsumerState<ManagementDashboardScreen> {
  DashboardPeriodQuery _periodQuery = const DashboardPeriodQuery();

  Widget _buildPreviewAction({
    required double maxWidth,
    required Widget icon,
    required String label,
    required VoidCallback? onPressed,
  }) {
    return ConstrainedBox(
      constraints: BoxConstraints(maxWidth: maxWidth),
      child: OutlinedButton(
        onPressed: onPressed,
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            icon,
            const SizedBox(width: AppSpacing.xs),
            Flexible(child: LocalizedText(label)),
          ],
        ),
      ),
    );
  }

  List<Widget> _buildDepartmentPreview(
    BuildContext context,
    ManagementDashboard dashboard,
    AuthenticatedIdentity identity,
  ) {
    final canExportSummary =
        dashboard.canExportSummary && canExportDepartmentSummary(identity);
    final isExporting = ref.watch(
      assignmentReportExportControllerProvider,
    ) is AssignmentReportExportInProgress;
    return [
      const SizedBox(height: AppSpacing.md),
      SectionHeading(context.tr('Department summary')),
      LayoutBuilder(
        builder: (context, constraints) => Wrap(
          spacing: AppSpacing.sm,
          runSpacing: AppSpacing.xs,
          children: [
            if (canViewDepartmentSummary(identity))
              _buildPreviewAction(
                maxWidth: constraints.maxWidth,
                icon: const Icon(Icons.bar_chart_outlined, size: 18),
                label: 'Department summary',
                onPressed: () => context.push('/workspace/reports/departments'),
              ),
            if (canExportSummary)
              _buildPreviewAction(
                maxWidth: constraints.maxWidth,
                icon: isExporting
                    ? const SizedBox(
                        width: 16,
                        height: 16,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.download_rounded, size: 18),
                label: 'Export summary CSV',
                onPressed: isExporting
                    ? null
                    : () => ref
                          .read(
                            assignmentReportExportControllerProvider.notifier,
                          )
                          .exportDepartmentSummary(_periodQuery),
              ),
            if (dashboard.canViewDetailedReports &&
                canViewAssignmentReports(identity))
              _buildPreviewAction(
                maxWidth: constraints.maxWidth,
                icon: const Icon(Icons.analytics_outlined, size: 18),
                label: 'Assignment reports',
                onPressed: () => context.push('/workspace/reports/assignments'),
              ),
            if (dashboard.canViewOrgChart && canViewOrganizationChart(identity))
              _buildPreviewAction(
                maxWidth: constraints.maxWidth,
                icon: const Icon(Icons.account_tree_outlined, size: 18),
                label: 'Organization chart',
                onPressed: () => context.push('/workspace/org-chart'),
              ),
          ],
        ),
      ),
      if (dashboard.departmentSummaries.isNotEmpty) ...[
        const SizedBox(height: AppSpacing.sm),
        for (final row in dashboard.departmentSummaries.take(5))
          Padding(
            padding: const EdgeInsets.only(bottom: AppSpacing.sm),
            child: CustomCard(
              child: ListTile(
                contentPadding: EdgeInsets.zero,
                title: Text(
                  row.departmentCode.isNotEmpty
                      ? '${row.departmentName} (${row.departmentCode})'
                      : row.departmentName,
                ),
                subtitle: Text(
                  '${context.tr('Active employees')}: ${row.activeEmployeeCount} · ${context.tr('Total')}: ${row.total} · ${context.tr('Completed')}: ${row.completed} · ${context.tr('Overdue')}: ${row.overdue}',
                ),
                trailing: Text(
                  '${row.completionPercent.toStringAsFixed(1)}%',
                  style: Theme.of(context).textTheme.titleMedium,
                ),
              ),
            ),
          ),
      ],
    ];
  }

  @override
  Widget build(BuildContext context) {
    final auth = ref.watch(authControllerProvider);
    if (auth is! AuthAuthenticated ||
        !canViewManagementDashboard(auth.identity)) {
      return const SizedBox.shrink();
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
          case AssignmentReportExportError(:final message):
            ScaffoldMessenger.of(context).showSnackBar(
              SnackBar(
                content: Text(context.tr(message)),
                backgroundColor: AppColors.error,
              ),
            );
          case AssignmentReportExportCancelled():
          case AssignmentReportExportEmpty():
          case AssignmentReportExportIdle():
          case AssignmentReportExportInProgress():
            break;
        }
      },
    );

    final activeProvider = _periodQuery.isDefault
        ? managementDashboardProvider
        : managementDashboardFilteredProvider(_periodQuery);

    return ReadOnlyPage<ManagementDashboard>(
      title: 'Management dashboard',
      actions: const [GardensNeedHeaderMark()],
      loading: const ManagementSkeleton(),
      value: ref.watch(activeProvider),
      refresh: () => ref.refresh(activeProvider.future).then<void>((_) {}),
      content: (dashboard) {
        final metrics = dashboard.metrics;
        final summaryLabels = dashboard.isCompany
            ? const {
                'active_employee_count': 'Active employees',
                'department_count': 'Departments',
                'published_training_count': 'Published trainings',
                'certificates_issued': 'Certificates issued',
              }
            : const {
                'employees_in_scope': 'Active employees in scope',
                'certificates_issued': 'Certificates issued',
              };
        if (dashboard.isExecutive) {
          return [
            PeriodFilterBar(
              query: _periodQuery,
              onChanged: (next) => setState(() => _periodQuery = next),
            ),
            const SizedBox(height: AppSpacing.md),
            const CinematicHero(
              eyebrow: 'Executive workspace',
              title: 'Executive dashboard',
              subtitle: 'Company-wide aggregate training KPIs and departmental completion.',
              icon: Icons.insights_outlined,
            ),
            const SizedBox(height: AppSpacing.md),
            ManagementMetricGrid(
              highlightOverdue: metrics.overdue > 0,
              values: {
                context.tr('Total'): '${metrics.total}',
                context.tr('Assigned'): '${metrics.assigned}',
                context.tr('In progress'): '${metrics.inProgress}',
                context.tr('Completed'): '${metrics.completed}',
                context.tr('Cancelled'): '${metrics.cancelled}',
                context.tr('Overdue'): '${metrics.overdue}',
                context.tr('Completion %'):
                    '${metrics.completionPercent.toStringAsFixed(1)}%',
              },
            ),
            const SizedBox(height: AppSpacing.md),
            ManagementMetricGrid(
              values: {
                for (final entry in summaryLabels.entries)
                  if (dashboard.summary.containsKey(entry.key))
                    context.tr(entry.value): '${dashboard.summary[entry.key]}',
              },
            ),
            ..._buildDepartmentPreview(context, dashboard, auth.identity),
          ];
        }
        return [
          PeriodFilterBar(
            query: _periodQuery,
            onChanged: (next) => setState(() => _periodQuery = next),
          ),
          const SizedBox(height: AppSpacing.md),
          CinematicHero(
            eyebrow: dashboard.isCompany
                ? 'Company workspace'
                : 'Team workspace',
            title: dashboard.isCompany ? 'Company dashboard' : 'Team dashboard',
            subtitle: dashboard.isCompany
                ? (auth.identity.capabilities.contains(
                        'hr_operational_dashboard',
                      )
                      ? 'Company-wide HR operational overview across departments.'
                      : 'Company-wide training overview.')
                : 'Your reporting hierarchy, including your own assignments.',
            icon: dashboard.isCompany
                ? Icons.business_outlined
                : Icons.groups_outlined,
            child: StatusBadge(
              text: dashboard.isCompany ? 'Company-wide' : 'Reporting team',
              status: dashboard.isCompany
                  ? BadgeStatus.info
                  : BadgeStatus.neutral,
            ),
          ),
          const SizedBox(height: 24),
          SectionHeading(
            dashboard.isCompany ? 'Workforce overview' : 'Team overview',
          ),
          ManagementMetricGrid(
            values: {
              for (final entry in summaryLabels.entries)
                entry.value: dashboard.summary[entry.key]?.toString() ?? '—',
            },
          ),
          const SectionHeading('Assignment status'),
          ManagementMetricGrid(
            highlightOverdue: metrics.overdue > 0,
            values: {
              'Total assignments': '${metrics.total}',
              'Assigned': '${metrics.assigned}',
              'In progress': '${metrics.inProgress}',
              'Completed': '${metrics.completed}',
              'Cancelled': '${metrics.cancelled}',
              'Overdue': '${metrics.overdue}',
              'Completion': '${metrics.completionPercent}%',
            },
          ),
          if (!dashboard.isCompany) ...[
            const SectionHeading('Employees with incomplete training'),
            if (dashboard.incompleteEmployees.isEmpty)
              const CustomCard(
                child: LocalizedText(
                  'No employees with incomplete training in your scope.',
                ),
              ),
            for (final employee in dashboard.incompleteEmployees)
              Padding(
                padding: const EdgeInsets.only(bottom: AppSpacing.md),
                child: Card(
                  child: ListTile(
                    title: Text(employee.employeeName),
                    subtitle: LocalizedText(
                      '{incomplete} incomplete · {overdue} overdue',
                      values: {
                        'incomplete': employee.incompleteCount.toString(),
                        'overdue': employee.overdueCount.toString(),
                      },
                    ),
                    trailing:
                        auth.identity.capabilities.contains(
                          'organization.view_employee',
                        )
                        ? const Icon(Icons.chevron_right)
                        : null,
                    onTap:
                        auth.identity.capabilities.contains(
                          'organization.view_employee',
                        )
                        ? () => context.push(
                            '/workspace/employees/${employee.employeeId}',
                          )
                        : null,
                  ),
                ),
              ),
          ],
          const SectionHeading('Recent assessment failures'),
          if (dashboard.recentFailures.isEmpty)
            const CustomCard(
              child: LocalizedText(
                'There are no recent assessment failures to review.',
              ),
            ),
          for (final failure in dashboard.recentFailures)
            Padding(
              padding: const EdgeInsets.only(bottom: AppSpacing.md),
              child: CustomCard(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      failure.assessmentTitle,
                      style: Theme.of(context).textTheme.titleMedium,
                    ),
                    const SizedBox(height: 8),
                    Text(failure.employeeName),
                    LocalizedText(
                      'Score: {score} / {max}',
                      values: {
                        'score': failure.scorePoints.toString(),
                        'max': failure.maximumPoints.toString(),
                      },
                    ),
                    LocalizedText(
                      'Submitted: {date}',
                      values: {'date': localDateLabel(failure.submittedAt)},
                    ),
                    const LocalizedText('Not passed'),
                  ],
                ),
              ),
            ),
          ..._buildDepartmentPreview(context, dashboard, auth.identity),
        ];
      },
    );
  }
}
