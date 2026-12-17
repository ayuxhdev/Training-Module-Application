import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/presentation/components/empty_view.dart';
import 'package:training_app/core/presentation/components/gardens_need_logo.dart';
import 'package:training_app/core/presentation/components/workspace_group.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/domain/models/management_models.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';

class WorkspaceScreen extends ConsumerWidget {
  const WorkspaceScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final auth = ref.watch(authControllerProvider);
    if (auth is! AuthAuthenticated) return const SizedBox.shrink();
    final identity = auth.identity;
    final capabilities = identity.capabilities;
    final groups = [
      WorkspaceGroup(
        title: 'Overview',
        links: [
          if (canViewManagementDashboard(identity) &&
              identity.dashboardPath != '/workspace/dashboard')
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
            )
          else if (canCreateEmployee(identity))
            workspaceLink(
              'Create employee',
              Icons.person_add_outlined,
              '/workspace/employees/new',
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
          if (canViewEmployeeAssignments(identity))
            workspaceLink(
              'Manage assignments',
              Icons.assignment_outlined,
              '/workspace/assignments',
            ),
          if (capabilities.contains('feedback_review'))
            workspaceLink(
              'Review training feedback',
              Icons.rate_review_outlined,
              '/workspace/feedback-reviews',
            ),
          if (canReviewExaminations(identity))
            workspaceLink(
              'Examination reviews',
              Icons.fact_check_outlined,
              '/workspace/exam-reviews',
            ),
          if (canViewTraining(identity))
            workspaceLink(
              'Course catalog',
              Icons.auto_stories_outlined,
              '/workspace/training/catalog',
            )
          else if (canCreateTraining(identity))
            workspaceLink(
              'Create course',
              Icons.add_circle_outline,
              '/workspace/training/catalog/new',
            ),
          if (canViewVersions(identity) && !canViewTraining(identity))
            workspaceLink(
              'Training versions',
              Icons.layers_outlined,
              '/workspace/training/versions',
            ),
          if (canUseTrainingBuilder(identity) && !canViewVersions(identity))
            workspaceLink(
              'Training builder',
              Icons.edit_note_outlined,
              '/workspace/training/builder',
            ),
          if (canManageRoleRequirements(identity))
            workspaceLink(
              canViewRoleRequirements(identity) ||
                      canCreateRoleRequirement(identity)
                  ? 'Role requirements'
                  : 'Assign by job role',
              Icons.rule_outlined,
              '/workspace/training/role-requirements',
            ),
          if (canViewQuestions(identity))
            workspaceLink(
              'Question bank',
              Icons.quiz_outlined,
              '/workspace/training/questions',
            )
          else if (canCreateQuestions(identity))
            workspaceLink(
              'Create question',
              Icons.add_circle_outline,
              '/workspace/training/questions/new',
            ),
        ],
      ),
      WorkspaceGroup(
        title: 'Training activities',
        links: [
          if (canViewPhysicalSessions(identity))
            workspaceLink(
              'Physical training sessions',
              Icons.groups_outlined,
              '/workspace/physical-sessions',
            ),
          if (identity.canAccessDevelopmentSection('calendar'))
            workspaceLink(
              'Training calendar',
              Icons.calendar_today_outlined,
              '/development/calendar',
            ),
          if (identity.canAccessDevelopmentSection('practical-participants'))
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
          if (capabilities.contains('performance_reviews')) ...[
            workspaceLink(
              'Performance reviews',
              Icons.fact_check_outlined,
              '/workspace/performance',
            ),
            workspaceLink(
              'Training needs',
              Icons.track_changes_outlined,
              '/workspace/training-needs',
            ),
          ],
          if (identity.canAccessDevelopmentSection('plans'))
            workspaceLink(
              'Development plans',
              Icons.event_note_outlined,
              '/development/plans',
            ),
          if (identity.canAccessDevelopmentSection('requests'))
            workspaceLink(
              'Training requests',
              Icons.post_add_outlined,
              '/development/requests',
            ),
          if (identity.canAccessDevelopmentSection('paths'))
            workspaceLink(
              'Learning paths',
              Icons.route_outlined,
              '/development/paths',
            ),
          if (identity.canAccessDevelopmentSection('competencies'))
            workspaceLink(
              'Competency matrix',
              Icons.grid_view_outlined,
              '/development/competencies',
            ),
          if (identity.canAccessDevelopmentSection('observations'))
            workspaceLink(
              'Training evaluations',
              Icons.rate_review_outlined,
              '/development/observations',
            ),
          if (identity.canAccessDevelopmentSection('follow-ups'))
            workspaceLink(
              'Development follow-ups',
              Icons.event_repeat_outlined,
              '/development/follow-ups',
            ),
          if (identity.canAccessDevelopmentSection('competency-config'))
            workspaceLink(
              'Competency configuration',
              Icons.tune_outlined,
              '/development/competency-config',
            ),
          if (identity.canAccessDevelopmentSection('prerequisites'))
            workspaceLink(
              'Training prerequisites',
              Icons.account_tree_outlined,
              '/development/prerequisites',
            ),
          if (identity.canAccessDevelopmentSection('feedback-assignments'))
            workspaceLink(
              'Training feedback',
              Icons.feedback_outlined,
              '/development/feedback-assignments',
            ),
        ],
      ),
      WorkspaceGroup(
        title: 'Reports and certificates',
        links: [
          if (canViewAssignmentReports(identity))
            workspaceLink(
              'Assignment reports',
              Icons.assignment_outlined,
              '/workspace/reports/assignments',
            ),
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
