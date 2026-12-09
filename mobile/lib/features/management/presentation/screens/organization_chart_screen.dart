import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/presentation/components/api_error_view.dart';
import 'package:training_app/core/presentation/components/cinematic_components.dart';
import 'package:training_app/core/presentation/components/content_skeleton.dart';
import 'package:training_app/core/presentation/components/custom_card.dart';
import 'package:training_app/core/presentation/components/empty_view.dart';
import 'package:training_app/core/presentation/components/status_badge.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/domain/models/management_models.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';

class OrganizationChartScreen extends ConsumerStatefulWidget {
  const OrganizationChartScreen({super.key});

  @override
  ConsumerState<OrganizationChartScreen> createState() =>
      _OrganizationChartScreenState();
}

class _OrganizationChartScreenState
    extends ConsumerState<OrganizationChartScreen> {
  int? _departmentId;
  bool _includeInactive = false;

  OrganizationChartQuery get _query => OrganizationChartQuery(
    departmentId: _departmentId,
    includeInactive: _includeInactive,
  );

  Future<void> _refresh() =>
      ref.refresh(organizationChartProvider(_query).future).then<void>((_) {});

  @override
  Widget build(BuildContext context) {
    final auth = ref.watch(authControllerProvider);
    if (auth is! AuthAuthenticated ||
        !canViewOrganizationChart(auth.identity)) {
      return Scaffold(
        appBar: AppBar(title: const LocalizedText('Organization chart')),
        body: const Center(
          child: LocalizedText(
            'You do not have permission to view the organization chart.',
          ),
        ),
      );
    }

    final chartAsync = ref.watch(organizationChartProvider(_query));
    return Scaffold(
      appBar: AppBar(
        title: const LocalizedText('Organization chart'),
        actions: [
          IconButton(
            tooltip: context.tr('Refresh'),
            icon: const Icon(Icons.refresh),
            onPressed: chartAsync.isLoading ? null : _refresh,
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _refresh,
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.all(AppSpacing.md),
          children: chartAsync.when<List<Widget>>(
            skipLoadingOnReload: false,
            skipLoadingOnRefresh: false,
            loading: () => const [
              CardListSkeleton(
                message: 'Loading organization chart...',
                compact: true,
              ),
            ],
            error: (error, _) => [
              ApiErrorView(error: error, onRetry: _refresh),
            ],
            data: (chart) => [
              CinematicHero(
                eyebrow: chart.isCompany
                    ? 'Company hierarchy'
                    : 'Team hierarchy',
                title: 'Organization chart',
                subtitle: chart.isCompany
                    ? 'Reporting hierarchy across the organization.'
                    : 'Reporting hierarchy within your authorized team scope.',
                icon: Icons.account_tree_outlined,
                child: StatusBadge(
                  text: '${chart.totalNodes} ${chart.totalNodes == 1 ? 'employee' : 'employees'}',
                  status: BadgeStatus.info,
                ),
              ),
              const SizedBox(height: AppSpacing.md),
              CustomCard(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    DropdownButtonFormField<int?>(
                      isExpanded: true,
                      initialValue: _departmentId,
                      decoration: InputDecoration(
                        labelText: context.tr('Department'),
                      ),
                      items: [
                        DropdownMenuItem<int?>(
                          value: null,
                          child: Text(context.tr('All departments')),
                        ),
                        for (final dept in chart.departments)
                          DropdownMenuItem<int?>(
                            value: dept.id,
                            child: Text(
                              '${dept.name} (${dept.code})',
                              overflow: TextOverflow.ellipsis,
                            ),
                          ),
                      ],
                      onChanged: (val) => setState(() => _departmentId = val),
                    ),
                    if (chart.canIncludeInactive) ...[
                      const SizedBox(height: AppSpacing.xs),
                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const LocalizedText('Show inactive employees'),
                        value: _includeInactive,
                        onChanged: (val) =>
                            setState(() => _includeInactive = val),
                      ),
                    ],
                  ],
                ),
              ),
              const SizedBox(height: AppSpacing.md),
              if (chart.roots.isEmpty)
                const EmptyView(
                  icon: Icons.account_tree_outlined,
                  title: 'No employees in organization chart',
                  message:
                      'No employee records matched your reporting scope and selected filters.',
                ),
              for (final root in chart.roots)
                _OrgChartNodeTile(
                  node: root,
                  depth: 0,
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _OrgChartNodeTile extends StatelessWidget {
  final OrganizationChartNode node;
  final int depth;

  const _OrgChartNodeTile({required this.node, required this.depth});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final roleDeptParts = <String>[
      if (node.designation.isNotEmpty) node.designation,
      if (node.jobRole != null && node.jobRole!.name != node.designation)
        node.jobRole!.name,
      if (node.department != null) node.department!.name,
    ];
    final subtitleText = [
      if (roleDeptParts.isNotEmpty) roleDeptParts.join(' · '),
      '${context.tr('Direct reports')}: ${node.directReportCount} · ${context.tr('Total reports')}: ${node.descendantCount}',
    ].join('\n');

    final card = Card(
      margin: EdgeInsets.only(
        left: (depth * 14.0).clamp(0.0, 56.0),
        bottom: AppSpacing.sm,
      ),
      child: node.children.isEmpty
          ? ListTile(
              leading: Icon(
                node.isActive ? Icons.person_outline : Icons.person_off_outlined,
              ),
              title: Row(
                children: [
                  Expanded(child: Text(node.displayName)),
                  if (!node.isActive)
                    const StatusBadge(
                      text: 'Inactive',
                      status: BadgeStatus.neutral,
                    ),
                ],
              ),
              subtitle: Text(subtitleText, style: theme.textTheme.bodySmall),
              isThreeLine: true,
              trailing: node.canViewProfile
                  ? const Icon(Icons.chevron_right)
                  : null,
              onTap: node.canViewProfile
                  ? () => context.push('/workspace/employees/${node.id}')
                  : null,
            )
          : ExpansionTile(
              initiallyExpanded: depth < 2,
              leading: Icon(
                node.isActive ? Icons.groups_outlined : Icons.person_off_outlined,
              ),
              title: Row(
                children: [
                  Expanded(child: Text(node.displayName)),
                  if (!node.isActive)
                    const StatusBadge(
                      text: 'Inactive',
                      status: BadgeStatus.neutral,
                    ),
                ],
              ),
              subtitle: Text(subtitleText, style: theme.textTheme.bodySmall),
              children: [
                if (node.canViewProfile)
                  Align(
                    alignment: Alignment.centerRight,
                    child: Padding(
                      padding: const EdgeInsets.only(
                        right: AppSpacing.md,
                        bottom: AppSpacing.xs,
                      ),
                      child: TextButton.icon(
                        icon: const Icon(Icons.badge_outlined, size: 16),
                        label: const LocalizedText('View profile'),
                        onPressed: () =>
                            context.push('/workspace/employees/${node.id}'),
                      ),
                    ),
                  ),
                for (final child in node.children)
                  Padding(
                    padding: const EdgeInsets.symmetric(
                      horizontal: AppSpacing.xs,
                    ),
                    child: _OrgChartNodeTile(node: child, depth: depth + 1),
                  ),
              ],
            ),
    );
    return card;
  }
}
