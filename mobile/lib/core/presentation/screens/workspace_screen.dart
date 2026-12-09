import 'package:flutter/material.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/presentation/components/cinematic_components.dart';
import 'package:training_app/core/presentation/components/custom_card.dart';
import 'package:training_app/core/presentation/components/gardens_need_logo.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';
import 'package:training_app/features/management/domain/models/management_models.dart';

/// Only destinations authorized by the identity snapshot are offered here.
class WorkspaceScreen extends ConsumerWidget {
  const WorkspaceScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final auth = ref.watch(authControllerProvider);
    if (auth is! AuthAuthenticated) return const SizedBox.shrink();
    final identity = auth.identity;
    return Scaffold(
      appBar: AppBar(
        title: const LocalizedText('Account access'),
        actions: const [GardensNeedHeaderMark()],
      ),
      body: ListView(
        padding: const EdgeInsets.all(AppSpacing.md),
        children: [
          CinematicHero(
            eyebrow: 'Garden’s Need',
            title: identity.displayName,
            subtitle: 'Your authorized workspaces.',
            icon: Icons.workspaces_outline,
          ),
          const SizedBox(height: AppSpacing.lg),
          if (identity.canManage)
            const Padding(
              padding: EdgeInsets.only(bottom: AppSpacing.md),
              child: CustomCard(
                child: ListTile(
                  leading: Icon(Icons.business_outlined),
                  title: LocalizedText('Management access'),
                  subtitle: Text(
                    'Manage organization records, training, and compliance.',
                  ),
                ),
              ),
            ),
          if (identity.canViewTeam)
            const Padding(
              padding: EdgeInsets.only(bottom: AppSpacing.md),
              child: CustomCard(
                child: ListTile(
                  leading: Icon(Icons.groups_outlined),
                  title: LocalizedText('Team access'),
                  subtitle: Text(
                    'Team visibility follows your reporting hierarchy.',
                  ),
                ),
              ),
            ),
          if (identity.canLearn || identity.canManage || identity.canViewTeam)
            Padding(
              padding: const EdgeInsets.only(bottom: AppSpacing.md),
              child: Card(
                child: ListTile(
                  leading: const Icon(Icons.timeline),
                  title: const LocalizedText('Development'),
                  trailing: const Icon(Icons.chevron_right),
                  onTap: () => context.push('/development'),
                ),
              ),
            ),
          if (canViewManagementDashboard(identity))
            Padding(
              padding: const EdgeInsets.only(bottom: AppSpacing.md),
              child: Card(
                child: ListTile(
                  leading: const Icon(Icons.dashboard_outlined),
                  title: Text(
                    !identity.capabilities.contains('company_dashboard') &&
                            identity.capabilities.contains(
                              'company_aggregate_dashboard',
                            )
                        ? 'Executive dashboard'
                        : identity.capabilities.contains('company_dashboard')
                        ? 'Company dashboard'
                        : 'Team dashboard',
                  ),
                  trailing: const Icon(Icons.chevron_right),
                  onTap: () => context.push('/workspace/dashboard'),
                ),
              ),
            ),
          if (canManageTraining(identity))
            Padding(
              padding: const EdgeInsets.only(bottom: AppSpacing.md),
              child: Card(
                child: ListTile(
                  leading: const Icon(Icons.auto_stories_outlined),
                  title: const LocalizedText('Training management'),
                  subtitle: const Text(
                    'Course catalog, version lifecycle, and curriculum authoring.',
                  ),
                  trailing: const Icon(Icons.chevron_right),
                  onTap: () => context.push('/workspace/training'),
                ),
              ),
            ),
          if (canViewCertificates(identity))
            Padding(
              padding: const EdgeInsets.only(bottom: AppSpacing.md),
              child: Card(
                child: ListTile(
                  leading: const Icon(Icons.workspace_premium_outlined),
                  title: const LocalizedText('Certificates'),
                  subtitle: const Text(
                    'Company-wide issued and revoked certificates.',
                  ),
                  trailing: const Icon(Icons.chevron_right),
                  onTap: () => context.push('/workspace/certificates'),
                ),
              ),
            ),
          if (canViewAssignmentReports(identity))
            Padding(
              padding: const EdgeInsets.only(bottom: AppSpacing.md),
              child: Card(
                child: ListTile(
                  leading: const Icon(Icons.analytics_outlined),
                  title: const LocalizedText('Assignment reports'),
                  subtitle: const Text(
                    'Track employee training status and completion history.',
                  ),
                  trailing: const Icon(Icons.chevron_right),
                  onTap: () => context.push('/workspace/reports/assignments'),
                ),
              ),
            ),
          if (identity.canViewTeam && canViewAssignmentReports(identity))
            Padding(
              padding: const EdgeInsets.only(bottom: AppSpacing.md),
              child: Card(
                child: ListTile(
                  leading: const Icon(Icons.assignment_ind_outlined),
                  title: const LocalizedText('Team Assignments'),
                  subtitle: const Text(
                    'View training assignments within your authorized reporting scope.',
                  ),
                  trailing: const Icon(Icons.chevron_right),
                  onTap: () => context.push('/workspace/reports/assignments'),
                ),
              ),
            ),
          if (identity.capabilities.contains('departmental_summary') ||
              identity.capabilities.contains('company_aggregate_dashboard'))
            Padding(
              padding: const EdgeInsets.only(bottom: AppSpacing.md),
              child: Card(
                child: ListTile(
                  leading: const Icon(Icons.bar_chart_outlined),
                  title: const LocalizedText('Department summary'),
                  subtitle: const Text(
                    'Departmental training completion metrics and period trends.',
                  ),
                  trailing: const Icon(Icons.chevron_right),
                  onTap: () => context.push('/workspace/reports/departments'),
                ),
              ),
            ),
          if (canViewAuditLogs(identity))
            Padding(
              padding: const EdgeInsets.only(bottom: AppSpacing.md),
              child: Card(
                child: ListTile(
                  leading: const Icon(Icons.history_outlined),
                  title: const LocalizedText('Audit log'),
                  subtitle: const Text(
                    'Immutable company audit history and recorded events.',
                  ),
                  trailing: const Icon(Icons.chevron_right),
                  onTap: () => context.push('/workspace/audit-log'),
                ),
              ),
            ),
          if (identity.capabilities.contains('organization.view_employee'))
            Padding(
              padding: const EdgeInsets.only(bottom: AppSpacing.md),
              child: Card(
                child: ListTile(
                  leading: const Icon(Icons.badge_outlined),
                  title: const LocalizedText('Employee directory'),
                  trailing: const Icon(Icons.chevron_right),
                  onTap: () => context.push('/workspace/employees'),
                ),
              ),
            ),
          if (canViewOrganizationChart(identity))
            Padding(
              padding: const EdgeInsets.only(bottom: AppSpacing.md),
              child: Card(
                child: ListTile(
                  leading: const Icon(Icons.account_tree_outlined),
                  title: const LocalizedText('Organization chart'),
                  subtitle: const Text(
                    'Visual reporting hierarchy across teams.',
                  ),
                  trailing: const Icon(Icons.chevron_right),
                  onTap: () => context.push('/workspace/org-chart'),
                ),
              ),
            ),
          for (final kind in ReferenceKind.values)
            if (identity.capabilities.contains(kind.permission))
              Padding(
                padding: const EdgeInsets.only(bottom: AppSpacing.md),
                child: Card(
                  child: ListTile(
                    leading: const Icon(Icons.account_tree_outlined),
                    title: Text(kind.title),
                    trailing: const Icon(Icons.chevron_right),
                    onTap: () => context.push('/workspace/${kind.path}'),
                  ),
                ),
              ),
        ],
      ),
    );
  }
}
