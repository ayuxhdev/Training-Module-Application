import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/presentation/components/empty_view.dart';
import 'package:training_app/core/presentation/components/gardens_need_logo.dart';
import 'package:training_app/core/presentation/components/workspace_group.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/development/data/development_repository.dart';
import 'package:training_app/features/management/domain/models/management_models.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';

class WorkspaceScreen extends ConsumerWidget {
  const WorkspaceScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final auth = ref.watch(authControllerProvider);
    if (auth is! AuthAuthenticated) return const SizedBox.shrink();
    final identity = auth.identity;
    final mayOpenDevelopment =
        identity.canLearn || identity.canManage || identity.canViewTeam;
    final workflow = mayOpenDevelopment
        ? ref.watch(developmentDataProvider(developmentQuery('capabilities')))
        : null;
    final mayEvaluate =
        workflow?.isLoading == false &&
        workflow?.asData?.value['may_evaluate_practical'] == true;
    final capabilities = identity.capabilities;
    final groups = [
      WorkspaceGroup(
        title: 'Overview',
        links: [
          if (canViewManagementDashboard(identity))
            workspaceLink(
              capabilities.contains('company_dashboard')
                  ? 'Company dashboard'
                  : capabilities.contains('company_aggregate_dashboard')
                  ? 'Executive dashboard'
                  : capabilities.contains('hr_operational_dashboard')
                  ? 'HR dashboard'
                  : 'Team dashboard',
              Icons.dashboard_outlined,
              '/workspace/dashboard',
            ),
        ],
      ),
      WorkspaceGroup(
        title: 'Team and organization',
        links: [
          if (capabilities.contains('organization.view_employee'))
            workspaceLink(
              'Employee directory',
              Icons.badge_outlined,
              '/workspace/employees',
            ),
          if (canViewOrganizationChart(identity))
            workspaceLink(
              'Organization chart',
              Icons.account_tree_outlined,
              '/workspace/org-chart',
            ),
          for (final kind in ReferenceKind.values)
            if (capabilities.contains(kind.permission))
              workspaceLink(
                kind.title,
                Icons.account_tree_outlined,
                '/workspace/${kind.path}',
              ),
        ],
      ),
      WorkspaceGroup(
        title: 'Training and assignments',
        links: [
          if (canManageTraining(identity))
            workspaceLink(
              'Training management',
              Icons.auto_stories_outlined,
              '/workspace/training',
            ),
          if (canViewAssignmentReports(identity))
            workspaceLink(
              'Assignment reports',
              Icons.assignment_outlined,
              '/workspace/reports/assignments',
            ),
        ],
      ),
      WorkspaceGroup(
        title: 'Training activities',
        links: [
          if (mayOpenDevelopment)
            workspaceLink(
              'Training calendar',
              Icons.calendar_today_outlined,
              '/development/calendar',
            ),
          if (mayEvaluate)
            workspaceLink(
              'Practical evaluations',
              Icons.fact_check_outlined,
              '/development/practical-participants',
            ),
        ],
      ),
      WorkspaceGroup(
        title: 'Performance and development',
        links: [
          if (mayOpenDevelopment)
            workspaceLink('Development', Icons.timeline, '/development'),
        ],
      ),
      WorkspaceGroup(
        title: 'Reports and certificates',
        links: [
          if (capabilities.contains('departmental_summary') ||
              capabilities.contains('company_aggregate_dashboard'))
            workspaceLink(
              'Department summary',
              Icons.bar_chart_outlined,
              '/workspace/reports/departments',
            ),
          if (canViewCertificates(identity))
            workspaceLink(
              'Certificates',
              Icons.workspace_premium_outlined,
              '/workspace/certificates',
            ),
          if (canViewAuditLogs(identity))
            workspaceLink(
              'Audit log',
              Icons.history_outlined,
              '/workspace/audit-log',
            ),
        ],
      ),
    ].where((group) => group.links.isNotEmpty).toList();
    return Scaffold(
      appBar: AppBar(
        title: LocalizedText(
          identity.canViewTeam &&
                  !identity.canManage &&
                  !canManageTraining(identity)
              ? 'Team workspace'
              : 'Management workspace',
        ),
        actions: const [GardensNeedHeaderMark()],
      ),
      body: groups.isEmpty
          ? EmptyView(
              message: context.tr('No workspace actions are available.'),
            )
          : ListView(
              padding: const EdgeInsets.all(AppSpacing.md),
              children: groups,
            ),
    );
  }
}
