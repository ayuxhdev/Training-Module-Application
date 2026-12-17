import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/core/presentation/components/api_error_view.dart';
import 'package:training_app/core/presentation/components/content_skeleton.dart';
import 'package:training_app/core/presentation/components/custom_card.dart';
import 'package:training_app/core/presentation/components/empty_view.dart';
import 'package:training_app/core/presentation/components/status_badge.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/development/data/development_repository.dart';
import 'package:training_app/features/development/presentation/development_formatting.dart';
import 'package:training_app/features/development/presentation/development_widgets.dart';
import 'package:training_app/features/management/data/repositories/management_repository.dart';
import 'package:training_app/features/management/domain/models/management_models.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';

import 'management_records_screen.dart';

class RoleRequirementsScreen extends ConsumerStatefulWidget {
  const RoleRequirementsScreen({super.key});

  @override
  ConsumerState<RoleRequirementsScreen> createState() =>
      _RoleRequirementsScreenState();
}

class _RoleRequirementsScreenState
    extends ConsumerState<RoleRequirementsScreen> {
  int _page = 1;
  String _search = '';
  bool? _isActive;
  late final TextEditingController _searchController;

  final Set<int> _inFlightStatusIds = {};
  final Set<int> _inFlightBatchIds = {};

  @override
  void initState() {
    super.initState();
    _searchController = TextEditingController();
  }

  @override
  void dispose() {
    _searchController.dispose();
    super.dispose();
  }

  void _onSearchChanged(String value) {
    setState(() {
      _search = value.trim();
      _page = 1;
    });
  }

  void _onFilterChanged(bool? isActive) {
    setState(() {
      _isActive = isActive;
      _page = 1;
    });
  }

  RoleRequirementsRequest get _currentQuery => (
    page: _page,
    search: _search.isEmpty ? null : _search,
    jobRoleId: null,
    trainingVersionId: null,
    isActive: _isActive,
  );

  void _refreshList() {
    ref.invalidate(roleRequirementsProvider(_currentQuery));
  }

  Future<void> _editDeadline(RoleTrainingRequirement requirement) async {
    final reload = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (_) => _RoleDeadlineDialog(requirement: requirement),
    );
    if (reload == true && mounted) _refreshList();
  }

  Future<void> _pickBatchRequirement() async {
    const path = 'role-requirements/batch-options/';
    final repository = ref.read(managementRepositoryProvider);
    final account = managementAccount(ref.read(authControllerProvider));
    final picked = await showDevelopmentSearchPicker(
      context,
      ref,
      title: 'Select role requirement',
      path: path,
      subtitleBuilder: (row) => developmentText(row['subtitle']),
      fetch: (filters, language, request) => repository.managementRecords(
        path,
        filters: filters,
        language: language,
        cancelToken: request,
      ),
    );
    if (mounted &&
        picked != null &&
        managementAccount(ref.read(authControllerProvider)) == account) {
      await _executeBatchAssignment(picked['id'] as int);
    }
  }

  Future<void> _showCreateDialog() async {
    final result = await showDialog<bool>(
      context: context,
      builder: (_) => const _CreateRoleRequirementDialog(),
    );
    if (result == true && mounted) {
      final auth = ref.read(authControllerProvider);
      if (auth is AuthAuthenticated && canViewRoleRequirements(auth.identity)) {
        _refreshList();
      } else {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: LocalizedText('Role requirement created successfully.'),
          ),
        );
      }
    }
  }

  Future<void> _toggleRequirementStatus(
    RoleTrainingRequirement requirement,
  ) async {
    if (_inFlightStatusIds.contains(requirement.id) ||
        _inFlightBatchIds.contains(requirement.id)) {
      return;
    }

    final nextStatus = !requirement.isActive;

    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: LocalizedText(
          nextStatus ? 'Activate requirement' : 'Deactivate requirement',
        ),
        content: LocalizedText(
          nextStatus
              ? 'Are you sure you want to activate the training requirement for {role} on "{training}"?'
              : 'Are you sure you want to deactivate the training requirement for {role} on "{training}"?',
          values: {
            'role': requirement.jobRoleName,
            'training': requirement.trainingTitle,
          },
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: const LocalizedText('Cancel'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(ctx).pop(true),
            child: LocalizedText(nextStatus ? 'Activate' : 'Deactivate'),
          ),
        ],
      ),
    );

    if (confirmed != true || !mounted) return;
    if (_inFlightStatusIds.contains(requirement.id)) return;

    setState(() {
      _inFlightStatusIds.add(requirement.id);
    });

    try {
      final controller = ref.read(roleRequirementMutationProvider);
      await controller.update(
        id: requirement.id,
        isActive: nextStatus,
        expectedUpdatedAt: requirement.updatedAt,
      );
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: LocalizedText(
              nextStatus
                  ? 'Requirement activated successfully.'
                  : 'Requirement deactivated successfully.',
            ),
          ),
        );
        _refreshList();
      }
    } catch (error) {
      if (mounted) {
        if (error is ApiError && error.statusCode == 409) _refreshList();
        final message = describeDevelopmentMutationError(context, error);
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(message ?? context.tr('Could not save changes.')),
            backgroundColor: Theme.of(context).colorScheme.error,
          ),
        );
      }
    } finally {
      if (mounted) {
        setState(() {
          _inFlightStatusIds.remove(requirement.id);
        });
      } else {
        _inFlightStatusIds.remove(requirement.id);
      }
    }
  }

  Future<void> _executeBatchAssignment(int requirementId) async {
    if (_inFlightBatchIds.contains(requirementId) ||
        _inFlightStatusIds.contains(requirementId)) {
      return;
    }

    final account = managementAccount(ref.read(authControllerProvider));
    final revision = await showDialog<DateTime>(
      context: context,
      builder: (_) => _RoleBatchPreviewDialog(requirementId: requirementId),
    );

    if (revision == null ||
        !mounted ||
        managementAccount(ref.read(authControllerProvider)) != account) {
      return;
    }
    if (_inFlightBatchIds.contains(requirementId)) return;

    setState(() {
      _inFlightBatchIds.add(requirementId);
    });

    RoleBatchResult? result;
    try {
      final controller = ref.read(roleRequirementMutationProvider);
      result = await controller.executeBatch(
        id: requirementId,
        expectedUpdatedAt: revision,
      );
      if (mounted) {
        ref.invalidate(managementRecordsProvider);
        ref.invalidate(employeeAssignmentsProvider);
        _refreshList();
      }
    } catch (error) {
      if (mounted) {
        if (error is ApiError && error.statusCode == 409) {
          ref.invalidate(managementRecordsProvider);
          _refreshList();
        }
        final message = describeDevelopmentMutationError(context, error);
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(message ?? context.tr('Could not save changes.')),
            backgroundColor: Theme.of(context).colorScheme.error,
          ),
        );
      }
    } finally {
      if (mounted) {
        setState(() {
          _inFlightBatchIds.remove(requirementId);
        });
      } else {
        _inFlightBatchIds.remove(requirementId);
      }
    }

    final batchResult = result;
    if (batchResult != null && mounted) {
      await showDialog<void>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const LocalizedText('Batch assignment completed'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              LocalizedText(
                batchResult.createdCount == 1
                    ? 'Created: {count} new assignment.'
                    : 'Created: {count} new assignments.',
                values: {'count': batchResult.createdCount.toString()},
                style: const TextStyle(fontWeight: FontWeight.bold),
              ),
              const SizedBox(height: 4),
              LocalizedText(
                batchResult.skippedCount == 1
                    ? 'Skipped: {count} employee (already assigned or inactive).'
                    : 'Skipped: {count} employees (already assigned or inactive).',
                values: {'count': batchResult.skippedCount.toString()},
              ),
            ],
          ),
          actions: [
            FilledButton(
              onPressed: () => Navigator.of(ctx).pop(),
              child: const LocalizedText('OK'),
            ),
          ],
        ),
      );
    }
  }

  void _showDetailSheet(
    RoleTrainingRequirement requirement,
    bool canEdit,
    bool canAssign,
  ) {
    final isStatusInFlight = _inFlightStatusIds.contains(requirement.id);
    final isBatchInFlight = _inFlightBatchIds.contains(requirement.id);
    final isAnyInFlight = isStatusInFlight || isBatchInFlight;

    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      builder: (ctx) => SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(AppSpacing.md),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: [
                  Expanded(
                    child: LocalizedText(
                      'Requirement details',
                      style: Theme.of(ctx).textTheme.titleLarge
                          ?.copyWith(fontWeight: FontWeight.bold),
                    ),
                  ),
                  const SizedBox(width: 8),
                  StatusBadge(
                    text: requirement.isActive ? 'ACTIVE' : 'INACTIVE',
                    status: requirement.isActive
                        ? BadgeStatus.success
                        : BadgeStatus.neutral,
                  ),
                ],
              ),
              const Divider(height: AppSpacing.lg),
              _detailRow(
                ctx,
                'Job role',
                '${requirement.jobRoleName} (${requirement.jobRoleCode})',
              ),
              _detailRow(ctx, 'Course', requirement.trainingTitle),
              _detailRow(
                ctx,
                'Version',
                'v${requirement.versionNumber} · ${requirement.versionTitle.isNotEmpty ? requirement.versionTitle : 'Version ${requirement.versionNumber}'} (${requirement.versionStatus})',
              ),
              _detailRow(ctx, 'Due in', '${requirement.dueInDays} days'),
              if (canEdit && requirement.isPublished)
                TextButton(
                  onPressed: isAnyInFlight
                      ? null
                      : () {
                          Navigator.of(ctx).pop();
                          _editDeadline(requirement);
                        },
                  child: const LocalizedText('Edit requirement deadline'),
                ),
              if (ref.read(authControllerProvider)
                  case AuthAuthenticated(:final identity)
                  when canViewEmployeeAssignments(identity))
                TextButton(
                  onPressed: () {
                    Navigator.of(ctx).pop();
                    context.push(
                      '$managementAssignmentsRoute?role_requirement_id=${requirement.id}',
                    );
                  },
                  child: const LocalizedText('View requirement assignments'),
                ),
              _detailRow(
                ctx,
                'Created',
                requirement.createdAt.toLocal().toString().split('.')[0],
              ),
              _detailRow(
                ctx,
                'Last updated',
                requirement.updatedAt.toLocal().toString().split('.')[0],
              ),
              const SizedBox(height: AppSpacing.md),
              Row(
                children: [
                  if (canEdit)
                    Expanded(
                      child: OutlinedButton.icon(
                        icon: isStatusInFlight
                            ? const SizedBox(
                                width: 14,
                                height: 14,
                                child: CircularProgressIndicator(
                                  strokeWidth: 2,
                                ),
                              )
                            : Icon(
                                requirement.isActive
                                    ? Icons.pause_circle_outline
                                    : Icons.play_circle_outline,
                              ),
                        label: Text(
                          isStatusInFlight
                              ? 'Updating...'
                              : (requirement.isActive
                                    ? 'Deactivate'
                                    : 'Activate'),
                        ),
                        onPressed: isAnyInFlight
                            ? null
                            : () {
                                Navigator.of(ctx).pop();
                                _toggleRequirementStatus(requirement);
                              },
                      ),
                    ),
                  if (canEdit && canAssign)
                    const SizedBox(width: AppSpacing.sm),
                  if (canAssign)
                    Expanded(
                      child: FilledButton.icon(
                        icon: isBatchInFlight
                            ? const SizedBox(
                                width: 14,
                                height: 14,
                                child: CircularProgressIndicator(
                                  strokeWidth: 2,
                                ),
                              )
                            : const Icon(Icons.send_outlined),
                        label: Text(
                          isBatchInFlight ? 'Assigning...' : 'Assign batch',
                        ),
                        onPressed: isAnyInFlight
                            ? null
                            : () {
                                Navigator.of(ctx).pop();
                                _executeBatchAssignment(requirement.id);
                              },
                      ),
                    ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _detailRow(BuildContext context, String label, String value) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 4),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(
            width: 100,
            child: Text(
              label,
              style: Theme.of(context).textTheme.bodySmall?.copyWith(
                color: Theme.of(context).colorScheme.onSurfaceVariant,
                fontWeight: FontWeight.w600,
              ),
            ),
          ),
          Expanded(
            child: Text(value, style: Theme.of(context).textTheme.bodyMedium),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final auth = ref.watch(authControllerProvider);
    if (auth is! AuthAuthenticated ||
        !canManageRoleRequirements(auth.identity)) {
      return Scaffold(
        appBar: AppBar(title: const LocalizedText('Role requirements')),
        body: const Center(
          child: LocalizedText(
            'You do not have permission to view role requirements.',
          ),
        ),
      );
    }

    final identity = auth.identity;
    final canView = canViewRoleRequirements(identity);
    final canCreate = canCreateRoleRequirement(identity);
    final canEdit = canEditRoleRequirement(identity);
    final canAssign = canExecuteRoleBatchAssignment(identity);

    if (!canView) {
      return Scaffold(
        appBar: AppBar(title: const LocalizedText('Role requirements')),
        body: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(AppSpacing.lg),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Container(
                  padding: const EdgeInsets.all(AppSpacing.md),
                  decoration: BoxDecoration(
                    color: Theme.of(context).colorScheme.primaryContainer,
                    shape: BoxShape.circle,
                  ),
                  child: Icon(
                    Icons.assignment_ind_outlined,
                    size: 48,
                    color: Theme.of(context).colorScheme.onPrimaryContainer,
                  ),
                ),
                const SizedBox(height: AppSpacing.md),
                if (canCreate)
                  LocalizedText(
                    'Choose a job role and a published version.',
                    textAlign: TextAlign.center,
                    style: Theme.of(context).textTheme.bodyMedium?.copyWith(
                      color: Theme.of(context).colorScheme.onSurfaceVariant,
                    ),
                  ),
                const SizedBox(height: AppSpacing.lg),
                if (canCreate)
                  FilledButton.icon(
                    icon: const Icon(Icons.add),
                    label: const LocalizedText('Add role requirement'),
                    onPressed: _showCreateDialog,
                  ),
                if (canAssign)
                  FilledButton.tonalIcon(
                    icon: const Icon(Icons.send_outlined),
                    onPressed: _inFlightBatchIds.isEmpty
                        ? _pickBatchRequirement
                        : null,
                    label: const LocalizedText('Assign batch'),
                  ),
              ],
            ),
          ),
        ),
      );
    }

    final query = _currentQuery;
    final requirementsAsync = ref.watch(roleRequirementsProvider(query));

    return Scaffold(
      appBar: AppBar(
        title: const LocalizedText('Role requirements'),
        actions: [
          if (canCreate)
            IconButton(
              tooltip: context.tr('Add requirement'),
              icon: const Icon(Icons.add),
              onPressed: _showCreateDialog,
            ),
          IconButton(
            tooltip: context.tr('Refresh'),
            icon: const Icon(Icons.refresh),
            onPressed: () =>
                ref.refresh(roleRequirementsProvider(query).future),
          ),
        ],
      ),
      body: Column(
        children: [
          Padding(
            padding: const EdgeInsets.all(AppSpacing.md),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                TextField(
                  controller: _searchController,
                  decoration: InputDecoration(
                    hintText: context.tr('Search role or course title...'),
                    prefixIcon: const Icon(Icons.search),
                    suffixIcon: _search.isNotEmpty
                        ? IconButton(
                            icon: const Icon(Icons.clear),
                            onPressed: () {
                              _searchController.clear();
                              _onSearchChanged('');
                            },
                          )
                        : null,
                  ),
                  onSubmitted: _onSearchChanged,
                ),
                const SizedBox(height: AppSpacing.sm),
                Wrap(
                  spacing: AppSpacing.xs,
                  runSpacing: AppSpacing.xs,
                  children: [
                    FilterChip(
                      label: const LocalizedText('All'),
                      selected: _isActive == null,
                      onSelected: (_) => _onFilterChanged(null),
                    ),
                    FilterChip(
                      label: const LocalizedText('Active only'),
                      selected: _isActive == true,
                      onSelected: (_) => _onFilterChanged(true),
                    ),
                    FilterChip(
                      label: const LocalizedText('Inactive only'),
                      selected: _isActive == false,
                      onSelected: (_) => _onFilterChanged(false),
                    ),
                  ],
                ),
              ],
            ),
          ),
          Expanded(
            child: requirementsAsync.when(
              loading: () => const Center(
                child: CardListSkeleton(
                  message: 'Loading role requirements...',
                  compact: true,
                ),
              ),
              error: (error, _) {
                if (isInvalidDevelopmentPageError(error, _page)) {
                  WidgetsBinding.instance.addPostFrameCallback((_) {
                    if (mounted && _page > 1) setState(() => _page = 1);
                  });
                  return developmentLoading();
                }
                return ApiErrorView(
                  error: error,
                  onRetry: () =>
                      ref.refresh(roleRequirementsProvider(query).future),
                );
              },
              data: (pageData) {
                final requirements = pageData.items;
                if (requirements.isEmpty) {
                  if (_page > 1) {
                    WidgetsBinding.instance.addPostFrameCallback((_) {
                      if (mounted && _page > 1) {
                        setState(() {
                          _page = _page - 1;
                        });
                      }
                    });
                    return const Center(
                      child: CardListSkeleton(
                        message: 'Returning to previous page...',
                        compact: true,
                      ),
                    );
                  }

                  return EmptyView(
                    message: 'No role requirements found.',
                    icon: Icons.assignment_ind_outlined,
                    action: canCreate
                        ? FilledButton.icon(
                            icon: const Icon(Icons.add),
                            label: const LocalizedText('Add requirement'),
                            onPressed: _showCreateDialog,
                          )
                        : null,
                  );
                }

                return RefreshIndicator(
                  onRefresh: () async {
                    ref.invalidate(roleRequirementsProvider(query));
                    await ref.read(roleRequirementsProvider(query).future);
                  },
                  child: ListView.builder(
                    padding: const EdgeInsets.symmetric(
                      horizontal: AppSpacing.md,
                    ),
                    itemCount: requirements.length + 1,
                    itemBuilder: (context, index) {
                      if (index == requirements.length) {
                        return Padding(
                          padding: const EdgeInsets.symmetric(
                            vertical: AppSpacing.md,
                          ),
                          child: Wrap(
                            alignment: WrapAlignment.spaceBetween,
                            crossAxisAlignment: WrapCrossAlignment.center,
                            spacing: 8,
                            runSpacing: 8,
                            children: [
                              TextButton.icon(
                                icon: const Icon(Icons.chevron_left),
                                label: const LocalizedText('Previous'),
                                onPressed: _page > 1
                                    ? () => setState(() => _page--)
                                    : null,
                              ),
                              LocalizedText(
                                'Page {page} · {count} total',
                                values: {
                                  'page': _page.toString(),
                                  'count': pageData.count.toString(),
                                },
                                style: Theme.of(context).textTheme.bodySmall,
                              ),
                              TextButton.icon(
                                label: const LocalizedText('Next'),
                                icon: const Icon(Icons.chevron_right),
                                onPressed: pageData.hasMore
                                    ? () => setState(() => _page++)
                                    : null,
                              ),
                            ],
                          ),
                        );
                      }

                      final req = requirements[index];
                      final isStatusInFlight = _inFlightStatusIds.contains(
                        req.id,
                      );
                      final isBatchInFlight = _inFlightBatchIds.contains(
                        req.id,
                      );
                      final isAnyInFlight = isStatusInFlight || isBatchInFlight;

                      return Padding(
                        padding: const EdgeInsets.only(bottom: AppSpacing.sm),
                        child: CustomCard(
                          child: InkWell(
                            borderRadius: BorderRadius.circular(12),
                            onTap: isAnyInFlight
                                ? null
                                : () =>
                                      _showDetailSheet(req, canEdit, canAssign),
                            child: Padding(
                              padding: const EdgeInsets.all(AppSpacing.md),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Row(
                                    children: [
                                      CircleAvatar(
                                        backgroundColor: req.isActive
                                            ? Theme.of(context)
                                                  .colorScheme
                                                  .primaryContainer
                                            : Theme.of(context)
                                                  .colorScheme
                                                  .surfaceContainerHighest,
                                        child: Icon(
                                          Icons.assignment_ind_outlined,
                                          color: req.isActive
                                              ? Theme.of(context)
                                                    .colorScheme
                                                    .onPrimaryContainer
                                              : Theme.of(context)
                                                    .colorScheme
                                                    .onSurfaceVariant,
                                        ),
                                      ),
                                      const SizedBox(width: AppSpacing.md),
                                      Expanded(
                                        child: Column(
                                          crossAxisAlignment:
                                              CrossAxisAlignment.start,
                                          children: [
                                            Text(
                                              req.jobRoleName,
                                              style: Theme.of(context)
                                                  .textTheme
                                                  .titleMedium
                                                  ?.copyWith(
                                                    fontWeight: FontWeight.bold,
                                                  ),
                                            ),
                                            LocalizedText(
                                              'Code: {code}',
                                              values: {'code': req.jobRoleCode},
                                              style: Theme.of(context)
                                                  .textTheme
                                                  .bodySmall
                                                  ?.copyWith(
                                                    color: Theme.of(context)
                                                        .colorScheme
                                                        .onSurfaceVariant,
                                                  ),
                                            ),
                                          ],
                                        ),
                                      ),
                                      StatusBadge(
                                        text: req.isActive
                                            ? 'ACTIVE'
                                            : 'INACTIVE',
                                        status: req.isActive
                                            ? BadgeStatus.success
                                            : BadgeStatus.neutral,
                                      ),
                                    ],
                                  ),
                                  const Divider(height: AppSpacing.md),
                                  Text(
                                    req.trainingTitle,
                                    style: Theme.of(context)
                                        .textTheme
                                        .bodyMedium
                                        ?.copyWith(fontWeight: FontWeight.w600),
                                  ),
                                  const SizedBox(height: 2),
                                  Wrap(
                                    spacing: 8,
                                    runSpacing: 4,
                                    crossAxisAlignment:
                                        WrapCrossAlignment.center,
                                    children: [
                                      LocalizedText(
                                        'v{version} ({status})',
                                        values: {
                                          'version': req.versionNumber
                                              .toString(),
                                          'status': context.statusLabel(
                                            req.versionStatus,
                                          ),
                                        },
                                        style: Theme.of(context)
                                            .textTheme
                                            .bodySmall
                                            ?.copyWith(
                                              color: Theme.of(context)
                                                  .colorScheme
                                                  .onSurfaceVariant,
                                            ),
                                      ),
                                      Row(
                                        mainAxisSize: MainAxisSize.min,
                                        children: [
                                          Icon(
                                            Icons.schedule_outlined,
                                            size: 14,
                                            color: Theme.of(context)
                                                .colorScheme
                                                .onSurfaceVariant,
                                          ),
                                          const SizedBox(width: 4),
                                          LocalizedText(
                                            'Due in {days} days',
                                            values: {
                                              'days': req.dueInDays.toString(),
                                            },
                                            style: Theme.of(context)
                                                .textTheme
                                                .bodySmall
                                                ?.copyWith(
                                                  color: Theme.of(context)
                                                      .colorScheme
                                                      .onSurfaceVariant,
                                                ),
                                          ),
                                        ],
                                      ),
                                    ],
                                  ),
                                  if (canEdit || canAssign) ...[
                                    const SizedBox(height: AppSpacing.sm),
                                    Row(
                                      mainAxisAlignment: MainAxisAlignment.end,
                                      children: [
                                        if (canEdit)
                                          TextButton.icon(
                                            icon: isStatusInFlight
                                                ? const SizedBox(
                                                    width: 14,
                                                    height: 14,
                                                    child:
                                                        CircularProgressIndicator(
                                                          strokeWidth: 2,
                                                        ),
                                                  )
                                                : Icon(
                                                    req.isActive
                                                        ? Icons
                                                              .pause_circle_outline
                                                        : Icons
                                                              .play_circle_outline,
                                                    size: 18,
                                                  ),
                                            label: Text(
                                              isStatusInFlight
                                                  ? 'Updating...'
                                                  : (req.isActive
                                                        ? 'Deactivate'
                                                        : 'Activate'),
                                            ),
                                            onPressed: isAnyInFlight
                                                ? null
                                                : () =>
                                                      _toggleRequirementStatus(
                                                        req,
                                                      ),
                                          ),
                                        if (canAssign)
                                          FilledButton.tonalIcon(
                                            icon: isBatchInFlight
                                                ? const SizedBox(
                                                    width: 14,
                                                    height: 14,
                                                    child:
                                                        CircularProgressIndicator(
                                                          strokeWidth: 2,
                                                        ),
                                                  )
                                                : const Icon(
                                                    Icons.send_outlined,
                                                    size: 16,
                                                  ),
                                            label: Text(
                                              isBatchInFlight
                                                  ? 'Assigning...'
                                                  : 'Assign batch',
                                            ),
                                            onPressed: isAnyInFlight
                                                ? null
                                                : () => _executeBatchAssignment(
                                                    req.id,
                                                  ),
                                          ),
                                      ],
                                    ),
                                  ],
                                ],
                              ),
                            ),
                          ),
                        ),
                      );
                    },
                  ),
                );
              },
            ),
          ),
        ],
      ),
    );
  }
}

class _RoleBatchPreviewDialog extends ConsumerStatefulWidget {
  const _RoleBatchPreviewDialog({required this.requirementId});
  final int requirementId;

  @override
  ConsumerState<_RoleBatchPreviewDialog> createState() =>
      _RoleBatchPreviewState();
}

class _RoleBatchPreviewState extends ConsumerState<_RoleBatchPreviewDialog> {
  int _page = 1;

  @override
  Widget build(BuildContext context) {
    final provider = managementRecordsProvider(
      managementRecordsQuery(
        'role-requirements/${widget.requirementId}/preview/',
        page: _page,
      ),
    );
    final preview = ref.watch(provider);
    final data = preview.asData?.value;
    final details = data?['requirement'] as Map<String, dynamic>?;
    final revision = DateTime.tryParse(developmentText(details?['updated_at']));
    return AlertDialog(
      scrollable: true,
      title: const LocalizedText('Run role batch assignment'),
      content: SizedBox(
        width: 400,
        child: preview.when(
          loading: developmentLoading,
          error: (error, _) => developmentError(
            context,
            error,
            onRetry: () {
              if (isInvalidDevelopmentPageError(error, _page)) {
                setState(() => _page = 1);
              } else {
                ref.invalidate(provider);
              }
            },
          ),
          data: (data) => Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                '${details?['job_role_name']} · ${details?['training_title']} (v${details?['version_number']})',
              ),
              Text(
                context.tr('Eligible employees: {count}', {
                  'count': data['eligible_count'] ?? 0,
                }),
              ),
              Text(
                context.tr('Due in {days} days', {
                  'days': details?['due_in_days'] ?? 0,
                }),
              ),
              const LocalizedText(
                'Existing assignments for this version will be kept.',
              ),
              if (data['may_apply'] != true)
                const LocalizedText(
                  'Only active requirements for published versions can be applied.',
                ),
              for (final row in developmentRows(data, 'results'))
                ListTile(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  title: Text(
                    '${row['employee_name']} · ${row['employee_code']}',
                  ),
                  subtitle: LocalizedText(switch (row['outcome']) {
                    'ALREADY_ASSIGNED' => 'Already assigned',
                    'INACTIVE' => 'Inactive',
                    _ => 'Eligible',
                  }),
                ),
              DevelopmentPager(
                page: _page,
                hasPrevious: data['previous'] != null,
                hasNext: data['next'] != null,
                onPageChanged: (page) => setState(() => _page = page),
              ),
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: const LocalizedText('Cancel'),
        ),
        FilledButton(
          onPressed: data?['may_apply'] == true && revision != null
              ? () => Navigator.of(context).pop(revision)
              : null,
          child: const LocalizedText('Assign now'),
        ),
      ],
    );
  }
}

class _RoleDeadlineDialog extends ConsumerStatefulWidget {
  const _RoleDeadlineDialog({required this.requirement});
  final RoleTrainingRequirement requirement;

  @override
  ConsumerState<_RoleDeadlineDialog> createState() => _RoleDeadlineState();
}

class _RoleDeadlineState extends ConsumerState<_RoleDeadlineDialog> {
  late final _days = TextEditingController(
    text: widget.requirement.dueInDays.toString(),
  );
  final _key = GlobalKey<FormState>();
  CancelToken? _request;
  Object? _error;

  @override
  void dispose() {
    _request?.cancel();
    _days.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    if (_request != null || !_key.currentState!.validate()) return;
    final token = CancelToken();
    setState(() {
      _request = token;
      _error = null;
    });
    try {
      await ref
          .read(roleRequirementMutationProvider)
          .update(
            id: widget.requirement.id,
            dueInDays: int.parse(_days.text.trim()),
            expectedUpdatedAt: widget.requirement.updatedAt,
            cancelToken: token,
          );
      if (mounted) Navigator.of(context).pop(true);
    } catch (error) {
      if (mounted && !token.isCancelled) setState(() => _error = error);
    } finally {
      if (mounted) setState(() => _request = null);
    }
  }

  @override
  Widget build(BuildContext context) => PopScope(
    canPop: _request == null,
    child: AlertDialog(
      scrollable: true,
      title: const LocalizedText('Edit requirement deadline'),
      content: Form(
        key: _key,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            DevelopmentMutationBanner(
              error: _error,
              confirmDiscardOnReload: true,
              onReload: () async => Navigator.of(context).pop(true),
            ),
            TextFormField(
              controller: _days,
              enabled: _request == null,
              keyboardType: TextInputType.number,
              decoration: InputDecoration(
                labelText: context.tr('Days after assignment'),
              ),
              validator: (value) {
                final days = int.tryParse(value?.trim() ?? '');
                return days == null || days < 0 || days > 4294967295
                    ? context.tr('Enter a valid number of days.')
                    : null;
              },
            ),
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: _request == null
              ? () => Navigator.of(context).pop(false)
              : null,
          child: const LocalizedText('Cancel'),
        ),
        FilledButton(
          onPressed: _request == null ? _save : null,
          child: LocalizedText(_request == null ? 'Save' : 'Saving...'),
        ),
      ],
    ),
  );
}

class _CreateRoleRequirementDialog extends ConsumerStatefulWidget {
  const _CreateRoleRequirementDialog();

  @override
  ConsumerState<_CreateRoleRequirementDialog> createState() =>
      _CreateRoleRequirementDialogState();
}

class _CreateRoleRequirementDialogState
    extends ConsumerState<_CreateRoleRequirementDialog> {
  final _formKey = GlobalKey<FormState>();
  CancelToken _cancelToken = CancelToken();

  int? _selectedJobRoleId;
  int? _selectedTrainingVersionId;
  String _roleSearch = '';
  String _versionSearch = '';
  int _dueInDays = 30;
  bool _isActive = true;
  bool _submitting = false;
  String? _errorMessage;

  List<RoleRequirementOption>? _jobRoles;
  List<RoleRequirementOption>? _versions;
  bool _loadingReferences = true;
  String? _referencesError;
  String? _initialAccount;

  bool get _isFormReady =>
      !_loadingReferences &&
      _referencesError == null &&
      _jobRoles != null &&
      _versions != null;

  @override
  void initState() {
    super.initState();
    _initialAccount = managementAccount(ref.read(authControllerProvider));
    _fetchReferences();
  }

  @override
  void dispose() {
    _cancelToken.cancel();
    super.dispose();
  }

  String _formatReferenceError(String resource, dynamic error) {
    if (error is ApiError) {
      if (error.statusCode == 403) {
        return '$resource permission required: ${error.message}';
      }
      return '$resource: ${error.message}';
    }
    return '$resource: $error';
  }

  Future<void> _fetchReferences() async {
    final initialAuth = ref.read(authControllerProvider);
    final initialAccount = managementAccount(initialAuth);
    if (initialAuth is! AuthAuthenticated) {
      if (mounted) {
        setState(() {
          _referencesError = 'You must be authenticated to load options.';
          _loadingReferences = false;
        });
      }
      return;
    }

    if (_cancelToken.isCancelled) {
      _cancelToken = CancelToken();
    }

    final repo = ref.read(managementRepositoryProvider);

    String? rolesFailure;
    String? versionsFailure;
    List<RoleRequirementOption>? roles;
    List<RoleRequirementOption>? versions;

    try {
      roles = await repo.allRoleRequirementCreationOptions(
        kind: RoleRequirementOptionKind.jobRoles,
        cancelToken: _cancelToken,
      );
    } catch (e) {
      if (_cancelToken.isCancelled) return;
      rolesFailure = _formatReferenceError('Job roles', e);
    }

    try {
      versions = await repo.allRoleRequirementCreationOptions(
        kind: RoleRequirementOptionKind.trainingVersions,
        cancelToken: _cancelToken,
      );
    } catch (e) {
      if (_cancelToken.isCancelled) return;
      versionsFailure = _formatReferenceError('Training versions', e);
    }

    if (_cancelToken.isCancelled) return;

    final currentAccount = managementAccount(ref.read(authControllerProvider));
    if (currentAccount != initialAccount) {
      if (mounted) {
        setState(() {
          _referencesError =
              'Account context changed. Please reopen the dialog.';
          _loadingReferences = false;
        });
      }
      return;
    }

    if (rolesFailure != null || versionsFailure != null) {
      final errors = <String>[];
      if (rolesFailure != null) errors.add(rolesFailure);
      if (versionsFailure != null) errors.add(versionsFailure);
      if (mounted) {
        setState(() {
          _referencesError = errors.join('\n');
          _loadingReferences = false;
        });
      }
      return;
    }

    if (mounted) {
      setState(() {
        _jobRoles = roles;
        _versions = versions;
        _loadingReferences = false;
      });
    }
  }

  Future<void> _submit() async {
    final form = _formKey.currentState;
    if (!_isFormReady || form == null || !form.validate()) return;

    final currentAccount = managementAccount(ref.read(authControllerProvider));
    if (_initialAccount != null && currentAccount != _initialAccount) {
      setState(
        () => _errorMessage =
            'Account context changed. Please reopen the dialog.',
      );
      return;
    }

    if (_selectedJobRoleId == null) {
      setState(() => _errorMessage = 'Please select a job role.');
      return;
    }
    if (_selectedTrainingVersionId == null) {
      setState(() => _errorMessage = 'Please select a training version.');
      return;
    }

    form.save();
    setState(() {
      _submitting = true;
      _errorMessage = null;
    });

    try {
      final controller = ref.read(roleRequirementMutationProvider);
      await controller.create(
        jobRoleId: _selectedJobRoleId!,
        trainingVersionId: _selectedTrainingVersionId!,
        dueInDays: _dueInDays,
        isActive: _isActive,
        cancelToken: _cancelToken,
      );
      if (mounted) {
        Navigator.of(context).pop(true);
      }
    } catch (error) {
      if (_cancelToken.isCancelled) return;
      if (mounted) {
        setState(() {
          _submitting = false;
          if (error is ApiError && error.statusCode == 409) {
            _errorMessage = 'Another operation conflicts with this request. Refresh before trying again.';
          } else if (error is ApiError) {
            _errorMessage = error.message;
          } else {
            _errorMessage = error.toString();
          }
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const LocalizedText('Add role requirement'),
      content: SizedBox(
        width: double.maxFinite,
        child: _loadingReferences
            ? const SizedBox(
                height: 120,
                child: Center(child: CircularProgressIndicator()),
              )
            : _referencesError != null
            ? Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  LocalizedText(
                    'Failed to load options: {error}',
                    values: {'error': '$_referencesError'},
                    style: TextStyle(
                      color: Theme.of(context).colorScheme.error,
                    ),
                  ),
                  const SizedBox(height: AppSpacing.sm),
                  TextButton(
                    onPressed: () {
                      if (_cancelToken.isCancelled) {
                        _cancelToken = CancelToken();
                      }
                      setState(() {
                        _loadingReferences = true;
                        _referencesError = null;
                      });
                      _fetchReferences();
                    },
                    child: const LocalizedText('Retry'),
                  ),
                ],
              )
            : Form(
                key: _formKey,
                child: SingleChildScrollView(
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      if (_errorMessage != null) ...[
                        Container(
                          padding: const EdgeInsets.all(AppSpacing.sm),
                          decoration: BoxDecoration(
                            color: Theme.of(context).colorScheme.errorContainer,
                            borderRadius: BorderRadius.circular(8),
                          ),
                          child: Text(
                            _errorMessage!,
                            style: TextStyle(
                              color: Theme.of(context)
                                  .colorScheme
                                  .onErrorContainer,
                            ),
                          ),
                        ),
                        const SizedBox(height: AppSpacing.sm),
                      ],
                      TextField(
                        decoration: InputDecoration(
                          labelText: context.tr('Search job roles'),
                        ),
                        onChanged: (value) => setState(
                          () => _roleSearch = value.trim().toLowerCase(),
                        ),
                      ),
                      DropdownButtonFormField<int>(
                        isExpanded: true,
                        initialValue: _selectedJobRoleId,
                        decoration: InputDecoration(
                          labelText: context.tr('Job role *'),
                          hintText: context.tr('Select job role'),
                        ),
                        items: _jobRoles
                            ?.where(
                              (role) =>
                                  role.id == _selectedJobRoleId ||
                                  role.label.toLowerCase().contains(
                                    _roleSearch,
                                  ),
                            )
                            .map((role) {
                              return DropdownMenuItem<int>(
                                value: role.id,
                                child: Text(
                                  role.label,
                                  overflow: TextOverflow.ellipsis,
                                ),
                              );
                            })
                            .toList(),
                        onChanged: (value) =>
                            setState(() => _selectedJobRoleId = value),
                        validator: (val) => val == null
                            ? context.tr('Job role is required')
                            : null,
                      ),
                      const SizedBox(height: AppSpacing.md),
                      TextField(
                        decoration: InputDecoration(
                          labelText: context.tr('Search published versions'),
                        ),
                        onChanged: (value) => setState(
                          () => _versionSearch = value.trim().toLowerCase(),
                        ),
                      ),
                      DropdownButtonFormField<int>(
                        isExpanded: true,
                        initialValue: _selectedTrainingVersionId,
                        decoration: InputDecoration(
                          labelText: context.tr('Published training version *'),
                          hintText: context.tr('Select training version'),
                        ),
                        items: _versions
                            ?.where(
                              (ver) =>
                                  ver.id == _selectedTrainingVersionId ||
                                  ver.label.toLowerCase().contains(
                                    _versionSearch,
                                  ),
                            )
                            .map((ver) {
                              return DropdownMenuItem<int>(
                                value: ver.id,
                                child: Text(
                                  ver.label,
                                  overflow: TextOverflow.ellipsis,
                                ),
                              );
                            })
                            .toList(),
                        onChanged: (value) =>
                            setState(() => _selectedTrainingVersionId = value),
                        validator: (val) => val == null
                            ? context.tr('Training version is required')
                            : null,
                      ),
                      const SizedBox(height: AppSpacing.md),
                      TextFormField(
                        initialValue: '30',
                        keyboardType: TextInputType.number,
                        decoration: InputDecoration(
                          labelText: context.tr('Due in days *'),
                          helperText: context.tr(
                            'Days after assignment before training is overdue',
                          ),
                        ),
                        validator: (val) {
                          if (val == null || val.trim().isEmpty) {
                            return context.tr('Due days is required');
                          }
                          final days = int.tryParse(val.trim());
                          if (days == null || days < 0) {
                            return context.tr('Enter a non-negative number');
                          }
                          return null;
                        },
                        onSaved: (val) {
                          _dueInDays = int.parse(val!.trim());
                        },
                      ),
                      const SizedBox(height: AppSpacing.sm),
                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const LocalizedText('Active requirement'),
                        subtitle: const LocalizedText(
                          'Active requirements participate in role batch assignments',
                        ),
                        value: _isActive,
                        onChanged: (val) => setState(() => _isActive = val),
                      ),
                    ],
                  ),
                ),
              ),
      ),
      actions: [
        TextButton(
          onPressed: _submitting ? null : () => Navigator.of(context).pop(),
          child: const LocalizedText('Cancel'),
        ),
        FilledButton(
          onPressed: _submitting || !_isFormReady ? null : _submit,
          child: _submitting
              ? const SizedBox(
                  width: 20,
                  height: 20,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const LocalizedText('Create'),
        ),
      ],
    );
  }
}
