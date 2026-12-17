import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/core/presentation/components/api_error_view.dart';
import 'package:training_app/core/presentation/components/cinematic_components.dart';
import 'package:training_app/core/presentation/components/content_skeleton.dart';
import 'package:training_app/core/presentation/components/custom_card.dart';
import 'package:training_app/core/presentation/components/empty_view.dart';
import 'package:training_app/core/presentation/components/status_badge.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/presentation/components/curriculum_components.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';
import 'package:training_app/features/management/presentation/screens/training_builder_screen.dart';

class ManagedVersionDetailScreen extends ConsumerStatefulWidget {
  final int versionId;

  const ManagedVersionDetailScreen({super.key, required this.versionId});

  @override
  ConsumerState<ManagedVersionDetailScreen> createState() =>
      _ManagedVersionDetailScreenState();
}

class _ManagedVersionDetailScreenState
    extends ConsumerState<ManagedVersionDetailScreen> {
  int _assessmentsPage = 1;
  CancelToken? _lifecycleRequest;
  String? _lifecycleAccount;
  String? _lifecycleError;
  String? _lifecycleErrorAccount;

  @override
  void dispose() {
    _lifecycleRequest?.cancel('Version screen closed');
    super.dispose();
  }

  Future<void> _transition({
    required bool publish,
    String? publicationRevision,
  }) async {
    if (_lifecycleRequest != null) return;
    final initial = ref.read(authControllerProvider);
    if (initial is! AuthAuthenticated || !canEditVersions(initial.identity)) {
      return;
    }
    final account = managementAccount(initial);
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        scrollable: true,
        title: Text(publish ? 'Publish this version?' : 'Retire this version?'),
        content: Text(
          publish
              ? 'Publication validates the curriculum and assessments. Published content cannot be edited. Existing assignments keep their current version.'
              : 'No new assignments can use a retired version. Existing assignments and learner history are preserved.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(dialogContext).pop(false),
            child: const LocalizedText('Cancel'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(dialogContext).pop(true),
            child: Text(publish ? 'Publish' : 'Retire'),
          ),
        ],
      ),
    );
    if (!mounted ||
        confirmed != true ||
        managementAccount(ref.read(authControllerProvider)) != account) {
      return;
    }
    final request = CancelToken();
    setState(() {
      _lifecycleRequest = request;
      _lifecycleAccount = account;
      _lifecycleError = null;
    });
    try {
      await ref
          .read(versionLifecycleProvider)
          .transition(
            versionId: widget.versionId,
            publish: publish,
            publicationRevision: publicationRevision,
            cancelToken: request,
          );
      if (!mounted ||
          request.isCancelled ||
          managementAccount(ref.read(authControllerProvider)) != account) {
        return;
      }
      ref.invalidate(managedVersionDetailProvider(widget.versionId));
      ref.invalidate(managedTrainingVersionsProvider);
      ref.invalidate(allTrainingVersionsProvider);
      ref.invalidate(managedTrainingDetailProvider);
      ref.invalidate(managedTrainingsProvider);
      ref.invalidate(assignableTrainingVersionsProvider);
      ref.invalidate(managementDashboardProvider);
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(publish ? 'Version published.' : 'Version retired.'),
        ),
      );
    } catch (error) {
      if (!mounted ||
          request.isCancelled ||
          managementAccount(ref.read(authControllerProvider)) != account) {
        return;
      }
      final parsed = error is ApiError ? error : ApiError.unexpected();
      final details = parsed.details;
      final validation = details is Map
          ? details.values
                .map(
                  (value) => value is List ? value.join(' ') : value.toString(),
                )
                .join('\n')
          : '';
      setState(() {
        _lifecycleError = validation.isNotEmpty ? validation : parsed.message;
        _lifecycleErrorAccount = account;
      });
    } finally {
      if (mounted && identical(_lifecycleRequest, request)) {
        setState(() {
          _lifecycleRequest = null;
          _lifecycleAccount = null;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    ref.listen<AuthState>(authControllerProvider, (_, next) {
      if (_lifecycleRequest != null &&
          managementAccount(next) != _lifecycleAccount) {
        _lifecycleRequest?.cancel('Account changed');
      }
    });
    final versionId = widget.versionId;
    final auth = ref.watch(authControllerProvider);
    if (auth is! AuthAuthenticated || !canViewVersions(auth.identity)) {
      return Scaffold(
        appBar: AppBar(title: const LocalizedText('Version details')),
        body: const Center(
          child: LocalizedText(
            'You do not have permission to view version details.',
          ),
        ),
      );
    }

    final asyncVersion = ref.watch(managedVersionDetailProvider(versionId));
    final theme = Theme.of(context);
    final identity = auth.identity;
    final useBuilder = canUseTrainingBuilder(identity);

    return Scaffold(
      appBar: AppBar(
        title: const LocalizedText('Version details'),
        actions: [
          IconButton(
            tooltip: context.tr('Refresh'),
            onPressed: () =>
                ref.refresh(managedVersionDetailProvider(versionId).future),
            icon: const Icon(Icons.refresh),
          ),
        ],
      ),
      body: asyncVersion.when(
        loading: () => const Center(
          child: CardListSkeleton(message: 'Loading curriculum', compact: true),
        ),
        error: (error, _) => ApiErrorView(
          error: error,
          onRetry: () =>
              ref.refresh(managedVersionDetailProvider(versionId).future),
        ),
        data: (version) {
          final totalLessons = version.modules.fold<int>(
            0,
            (sum, m) => sum + m.lessons.length,
          );
          final status = version.status.toUpperCase();
          final showCurriculum = version.deliveryType != 'PHYSICAL';
          final canViewAss = canViewAssessments(identity);
          final canCreateAss =
              status == 'DRAFT' && canCreateAssessments(identity);
          final lifecyclePolicy = switch (status) {
            'PUBLISHED' => context.tr(
              'Read-only. Existing assignments stay linked to this version.',
            ),
            'DRAFT' => context.tr('Edit the curriculum before publishing.'),
            'RETIRED' => context.tr(
              'Existing learners can finish this version. New assignments are unavailable.',
            ),
            _ => context.tr('Version status: {status}', {'status': status}),
          };

          return RefreshIndicator(
            onRefresh: () async {
              ref.invalidate(managedVersionDetailProvider(versionId));
              if (canViewAssessments(identity)) {
                ref.invalidate(managedVersionAssessmentsProvider);
              }
              await ref.read(managedVersionDetailProvider(versionId).future);
            },
            child: ListView(
              physics: const AlwaysScrollableScrollPhysics(),
              padding: const EdgeInsets.all(AppSpacing.md),
              children: [
                CinematicHero(
                  eyebrow: context.tr('VERSION {version}', {
                    'version': version.versionNumber.toString(),
                  }),
                  title: version.title,
                  subtitle: version.description.isNotEmpty
                      ? version.description
                      : (version.trainingTitle ?? 'Curriculum structure'),
                  icon: Icons.layers_outlined,
                  child: VersionLifecycleBadge(status: version.status),
                ),
                const SizedBox(height: AppSpacing.lg),

                const SectionHeading('Lifecycle status'),
                CustomCard(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        children: [
                          Icon(
                            status == 'PUBLISHED'
                                ? Icons.verified_outlined
                                : status == 'DRAFT'
                                ? Icons.edit_note_outlined
                                : Icons.archive_outlined,
                            color: theme.colorScheme.primary,
                          ),
                          const SizedBox(width: AppSpacing.sm),
                          Expanded(
                            child: LocalizedText(
                              '{status} Version',
                              values: {
                                'status': context.statusLabel(version.status),
                              },
                              style: theme.textTheme.titleSmall?.copyWith(
                                fontWeight: FontWeight.bold,
                              ),
                            ),
                          ),
                        ],
                      ),
                      const SizedBox(height: AppSpacing.xs),
                      Text(
                        lifecyclePolicy,
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                      const SizedBox(height: AppSpacing.sm),
                      const Divider(height: 1),
                      const SizedBox(height: AppSpacing.sm),
                      LocalizedText(
                        '{modules} module(s) · {lessons} lesson(s) recorded',
                        values: {
                          'modules': version.modules.length.toString(),
                          'lessons': totalLessons.toString(),
                        },
                        style: theme.textTheme.bodyMedium?.copyWith(
                          fontWeight: FontWeight.w500,
                        ),
                      ),
                      if (_lifecycleError != null &&
                          _lifecycleErrorAccount == managementAccount(auth))
                        Semantics(
                          liveRegion: true,
                          child: Padding(
                            padding: const EdgeInsets.only(top: AppSpacing.sm),
                            child: LocalizedText(
                              _lifecycleError!,
                              style: TextStyle(color: theme.colorScheme.error),
                            ),
                          ),
                        ),
                      if (canEditVersions(identity) &&
                          (status == 'PUBLISHED' ||
                              (status == 'DRAFT' &&
                                  !(useBuilder && canViewTraining(identity)))))
                        Padding(
                          padding: const EdgeInsets.only(top: AppSpacing.md),
                          child: FilledButton.icon(
                            onPressed:
                                _lifecycleRequest != null ||
                                    (status == 'DRAFT' &&
                                        (version
                                                .publicationRevision
                                                ?.isNotEmpty !=
                                            true))
                                ? null
                                : () => _transition(
                                    publish: status == 'DRAFT',
                                    publicationRevision:
                                        version.publicationRevision,
                                  ),
                            icon: Icon(
                              status == 'DRAFT'
                                  ? Icons.publish
                                  : Icons.archive_outlined,
                            ),
                            label: Text(
                              _lifecycleRequest != null
                                  ? (status == 'DRAFT'
                                        ? 'Publishing...'
                                        : 'Retiring...')
                                  : (status == 'DRAFT'
                                        ? 'Publish version'
                                        : 'Retire version'),
                            ),
                          ),
                        ),
                    ],
                  ),
                ),
                const SizedBox(height: AppSpacing.lg),
                if (useBuilder) TrainingBuilderSections(versionId: versionId),

                // Modules and lessons curriculum section
                if (showCurriculum)
                  const SectionHeading(
                    'Curriculum structure',
                    subtitle: 'Ordered modules and lesson summaries for this version.',
                  ),
                if (showCurriculum &&
                    status == 'DRAFT' &&
                    canCreateModules(identity))
                  Padding(
                    padding: const EdgeInsets.only(bottom: AppSpacing.sm),
                    child: OutlinedButton.icon(
                      icon: const Icon(Icons.add),
                      label: LocalizedText(
                        useBuilder ? 'Add module' : 'Create module',
                      ),
                      onPressed: () => context.push(
                        '/workspace/training/versions/$versionId/modules/new',
                        extra: version,
                      ),
                    ),
                  ),
                if (showCurriculum && version.modules.isEmpty)
                  const EmptyView(
                    message: 'No modules defined in this version.',
                    icon: Icons.view_module_outlined,
                  )
                else if (showCurriculum)
                  ...version.modules.map(
                    (module) => Padding(
                      padding: const EdgeInsets.only(bottom: AppSpacing.sm),
                      child: ManagedModuleCard(
                        module: module,
                        actionSlot: status == 'DRAFT'
                            ? Row(
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  if (canEditModules(identity))
                                    IconButton(
                                      tooltip: context.tr('Edit module'),
                                      icon: const Icon(
                                        Icons.edit_outlined,
                                        size: 20,
                                      ),
                                      visualDensity: VisualDensity.compact,
                                      padding: EdgeInsets.zero,
                                      constraints: const BoxConstraints(),
                                      onPressed: () => context.push(
                                        '/workspace/training/versions/$versionId/modules/${module.id}/edit',
                                        extra: module,
                                      ),
                                    ),
                                  if (canCreateLessons(identity)) ...[
                                    const SizedBox(width: AppSpacing.xs),
                                    IconButton(
                                      tooltip: context.tr('Add text lesson'),
                                      icon: const Icon(
                                        Icons.add_circle_outline,
                                        size: 20,
                                      ),
                                      visualDensity: VisualDensity.compact,
                                      padding: EdgeInsets.zero,
                                      constraints: const BoxConstraints(),
                                      onPressed: () => context.push(
                                        '/workspace/training/versions/$versionId/modules/${module.id}/lessons/new',
                                        extra: module,
                                      ),
                                    ),
                                    const SizedBox(width: AppSpacing.xs),
                                    IconButton(
                                      tooltip: context.tr('Add video lesson'),
                                      icon: const Icon(
                                        Icons.video_call_outlined,
                                        size: 20,
                                      ),
                                      visualDensity: VisualDensity.compact,
                                      padding: EdgeInsets.zero,
                                      constraints: const BoxConstraints(),
                                      onPressed: () => context.push(
                                        '/workspace/training/versions/$versionId/modules/${module.id}/video-lessons/new',
                                        extra: module,
                                      ),
                                    ),
                                  ],
                                ],
                              )
                            : null,
                        onEditLesson:
                            status == 'DRAFT' &&
                                canAccessLessonEditForm(identity)
                            ? (lesson) {
                                if (lesson.lessonType.toUpperCase() ==
                                    'VIDEO') {
                                  context.push(
                                    '/workspace/training/versions/$versionId/modules/${module.id}/video-lessons/${lesson.id}/edit',
                                    extra: lesson,
                                  );
                                } else {
                                  context.push(
                                    '/workspace/training/versions/$versionId/modules/${module.id}/lessons/${lesson.id}/edit',
                                    extra: lesson,
                                  );
                                }
                              }
                            : null,
                      ),
                    ),
                  ),
                if (showCurriculum && (canViewAss || canCreateAss)) ...[
                  const SizedBox(height: AppSpacing.lg),
                  Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      const Expanded(
                        child: SectionHeading(
                          'Assessments',
                          subtitle: 'Module quizzes and final assessments configured for this version.',
                        ),
                      ),
                      if (canCreateAss)
                        OutlinedButton.icon(
                          icon: const Icon(Icons.add),
                          label: LocalizedText(
                            useBuilder
                                ? 'Configure assessment'
                                : 'Create assessment',
                          ),
                          onPressed: () => context.push(
                            '/workspace/training/versions/$versionId/assessments/new',
                            extra: version,
                          ),
                        ),
                    ],
                  ),
                  const SizedBox(height: AppSpacing.sm),
                  if (canViewAss)
                    Consumer(
                      builder: (context, ref, _) {
                        final assessmentsAsync = ref.watch(
                          managedVersionAssessmentsProvider((
                            versionId: versionId,
                            page: _assessmentsPage,
                          )),
                        );
                        return assessmentsAsync.when(
                          loading: () => const Center(
                            child: Padding(
                              padding: EdgeInsets.all(AppSpacing.md),
                              child: CircularProgressIndicator(),
                            ),
                          ),
                          error: (err, _) => CustomCard(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                LocalizedText(
                                  'Error loading assessments: {error}',
                                  values: {'error': '$err'},
                                ),
                                const SizedBox(height: AppSpacing.sm),
                                TextButton.icon(
                                  onPressed: () => ref.refresh(
                                    managedVersionAssessmentsProvider((
                                      versionId: versionId,
                                      page: _assessmentsPage,
                                    )).future,
                                  ),
                                  icon: const Icon(Icons.refresh),
                                  label: const LocalizedText('Retry'),
                                ),
                              ],
                            ),
                          ),
                          data: (page) {
                            final assessments = page.items;
                            if (assessments.isEmpty) {
                              return const EmptyView(
                                message: 'No assessments configured for this version.',
                                icon: Icons.quiz_outlined,
                              );
                            }
                            return Column(
                              children: [
                                ...assessments.map((assessment) {
                                  final isQuiz = assessment.isQuiz;
                                  return Padding(
                                    padding: const EdgeInsets.only(
                                      bottom: AppSpacing.sm,
                                    ),
                                    child: CustomCard(
                                      child: InkWell(
                                        borderRadius: BorderRadius.circular(12),
                                        onTap: () {
                                          context.push(
                                            '/workspace/training/versions/$versionId/assessments/${assessment.id}',
                                            extra: assessment,
                                          );
                                        },
                                        child: Padding(
                                          padding: const EdgeInsets.all(
                                            AppSpacing.sm,
                                          ),
                                          child: Row(
                                            children: [
                                              CircleAvatar(
                                                radius: 18,
                                                backgroundColor: isQuiz
                                                    ? Theme.of(context)
                                                          .colorScheme
                                                          .primaryContainer
                                                    : Theme.of(context)
                                                          .colorScheme
                                                          .tertiaryContainer,
                                                child: Icon(
                                                  isQuiz
                                                      ? Icons.quiz_outlined
                                                      : Icons
                                                            .military_tech_outlined,
                                                  size: 20,
                                                  color: isQuiz
                                                      ? Theme.of(context)
                                                            .colorScheme
                                                            .onPrimaryContainer
                                                      : Theme.of(context)
                                                            .colorScheme
                                                            .onTertiaryContainer,
                                                ),
                                              ),
                                              const SizedBox(
                                                width: AppSpacing.md,
                                              ),
                                              Expanded(
                                                child: Column(
                                                  crossAxisAlignment:
                                                      CrossAxisAlignment.start,
                                                  children: [
                                                    Text(
                                                      assessment.title,
                                                      style: Theme.of(context)
                                                          .textTheme
                                                          .titleSmall
                                                          ?.copyWith(
                                                            fontWeight:
                                                                FontWeight.bold,
                                                          ),
                                                    ),
                                                    const SizedBox(height: 2),
                                                    LocalizedText(
                                                      '{kind} · Pass: {pass}% · Max attempts: {attempts}',
                                                      values: {
                                                        'kind': context
                                                            .statusLabel(
                                                              assessment.kind,
                                                            ),
                                                        'pass': assessment
                                                            .passPercentage
                                                            .toString(),
                                                        'attempts': assessment
                                                            .maxAttempts
                                                            .toString(),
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
                                              ),
                                              StatusBadge(
                                                text: assessment.kind,
                                                status: isQuiz
                                                    ? BadgeStatus.info
                                                    : BadgeStatus.success,
                                              ),
                                              const SizedBox(
                                                width: AppSpacing.xs,
                                              ),
                                              const Icon(
                                                Icons.chevron_right,
                                                size: 20,
                                              ),
                                            ],
                                          ),
                                        ),
                                      ),
                                    ),
                                  );
                                }),
                                if (page.hasMore || _assessmentsPage > 1)
                                  Padding(
                                    padding: const EdgeInsets.symmetric(
                                      vertical: AppSpacing.sm,
                                    ),
                                    child: Wrap(
                                      alignment: WrapAlignment.spaceBetween,
                                      crossAxisAlignment:
                                          WrapCrossAlignment.center,
                                      spacing: 8,
                                      runSpacing: 8,
                                      children: [
                                        TextButton.icon(
                                          icon: const Icon(Icons.chevron_left),
                                          label: const LocalizedText(
                                            'Previous',
                                          ),
                                          onPressed: _assessmentsPage > 1
                                              ? () => setState(
                                                  () => _assessmentsPage--,
                                                )
                                              : null,
                                        ),
                                        LocalizedText(
                                          'Page {page} · {count} total',
                                          values: {
                                            'page': _assessmentsPage.toString(),
                                            'count': page.count.toString(),
                                          },
                                          style: Theme.of(context)
                                              .textTheme
                                              .bodySmall,
                                        ),
                                        TextButton.icon(
                                          label: const LocalizedText('Next'),
                                          icon: const Icon(Icons.chevron_right),
                                          onPressed: page.hasMore
                                              ? () => setState(
                                                  () => _assessmentsPage++,
                                                )
                                              : null,
                                        ),
                                      ],
                                    ),
                                  ),
                              ],
                            );
                          },
                        );
                      },
                    ),
                ],
              ],
            ),
          );
        },
      ),
    );
  }
}
