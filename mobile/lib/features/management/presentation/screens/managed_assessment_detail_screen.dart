import 'package:flutter/material.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/presentation/components/api_error_view.dart';
import 'package:training_app/core/presentation/components/cinematic_components.dart';
import 'package:training_app/core/presentation/components/content_skeleton.dart';
import 'package:training_app/core/presentation/components/custom_card.dart';
import 'package:training_app/core/presentation/components/empty_view.dart';
import 'package:training_app/core/presentation/components/status_badge.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';

class ManagedAssessmentDetailScreen extends ConsumerStatefulWidget {
  final int versionId;
  final int assessmentId;

  const ManagedAssessmentDetailScreen({
    super.key,
    required this.versionId,
    required this.assessmentId,
  });

  @override
  ConsumerState<ManagedAssessmentDetailScreen> createState() =>
      _ManagedAssessmentDetailScreenState();
}

class _ManagedAssessmentDetailScreenState
    extends ConsumerState<ManagedAssessmentDetailScreen> {
  int _questionsPage = 1;

  @override
  Widget build(BuildContext context) {
    final versionId = widget.versionId;
    final assessmentId = widget.assessmentId;
    final auth = ref.watch(authControllerProvider);
    if (auth is! AuthAuthenticated || !canViewAssessments(auth.identity)) {
      return Scaffold(
        appBar: AppBar(title: const LocalizedText('Assessment details')),
        body: const Center(
          child: LocalizedText(
            'You do not have permission to view assessments.',
          ),
        ),
      );
    }

    final identity = auth.identity;
    final assessmentAsync = ref.watch(
      managedAssessmentDetailProvider((
        versionId: versionId,
        assessmentId: assessmentId,
      )),
    );
    final versionAsync = ref.watch(managedVersionDetailProvider(versionId));
    final questionsAsync = ref.watch(
      managedAssessmentQuestionsProvider((
        versionId: versionId,
        assessmentId: assessmentId,
        page: _questionsPage,
      )),
    );

    final isDraft = versionAsync.asData?.value.status.toUpperCase() == 'DRAFT';

    return Scaffold(
      appBar: AppBar(
        title: const LocalizedText('Assessment details'),
        actions: [
          if (isDraft && canEditAssessments(identity))
            IconButton(
              tooltip: context.tr('Edit assessment'),
              icon: const Icon(Icons.edit_outlined),
              onPressed: () {
                final assessment = assessmentAsync.asData?.value;
                context.push(
                  '/workspace/training/versions/$versionId/assessments/$assessmentId/edit',
                  extra: assessment,
                );
              },
            ),
          IconButton(
            tooltip: context.tr('Refresh'),
            icon: const Icon(Icons.refresh),
            onPressed: () {
              ref.invalidate(
                managedAssessmentDetailProvider((
                  versionId: versionId,
                  assessmentId: assessmentId,
                )),
              );
              ref.invalidate(managedAssessmentQuestionsProvider);
            },
          ),
        ],
      ),
      body: assessmentAsync.when(
        loading: () => const Center(
          child: CardListSkeleton(
            message: 'Loading assessment...',
            compact: true,
          ),
        ),
        error: (error, _) => ApiErrorView(
          error: error,
          onRetry: () {
            ref.invalidate(
              managedAssessmentDetailProvider((
                versionId: versionId,
                assessmentId: assessmentId,
              )),
            );
          },
        ),
        data: (assessment) {
          final isQuiz = assessment.isQuiz;

          return RefreshIndicator(
            onRefresh: () async {
              ref.invalidate(
                managedAssessmentDetailProvider((
                  versionId: versionId,
                  assessmentId: assessmentId,
                )),
              );
              ref.invalidate(managedAssessmentQuestionsProvider);
              await ref.read(
                managedAssessmentDetailProvider((
                  versionId: versionId,
                  assessmentId: assessmentId,
                )).future,
              );
            },
            child: ListView(
              physics: const AlwaysScrollableScrollPhysics(),
              padding: const EdgeInsets.all(AppSpacing.md),
              children: [
                CinematicHero(
                  eyebrow: isQuiz ? 'MODULE QUIZ' : 'FINAL ASSESSMENT',
                  title: assessment.title,
                  subtitle: isQuiz
                      ? 'Quiz sequence ${assessment.sequence}'
                      : 'Comprehensive final assessment',
                  icon: isQuiz
                      ? Icons.quiz_outlined
                      : Icons.military_tech_outlined,
                  child: Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: [
                      StatusBadge(
                        text: assessment.kind,
                        status: isQuiz ? BadgeStatus.info : BadgeStatus.success,
                      ),
                      if (assessment.isRequired)
                        const StatusBadge(
                          text: 'REQUIRED',
                          status: BadgeStatus.warning,
                        ),
                      if (!isDraft)
                        const StatusBadge(
                          text: 'LOCKED / IMMUTABLE',
                          status: BadgeStatus.neutral,
                        ),
                    ],
                  ),
                ),
                const SizedBox(height: AppSpacing.lg),

                // Assessment Specifications
                const SectionHeading(
                  'Specifications',
                  subtitle: 'Scoring criteria, attempt limits, and timings.',
                ),
                CustomCard(
                  child: Column(
                    children: [
                      _specRow(
                        context,
                        'Pass percentage',
                        '${double.tryParse(assessment.passPercentage)?.toStringAsFixed(1) ?? assessment.passPercentage}%',
                      ),
                      const Divider(height: AppSpacing.md),
                      _specRow(
                        context,
                        'Maximum attempts',
                        '${assessment.maxAttempts}',
                      ),
                      const Divider(height: AppSpacing.md),
                      _specRow(
                        context,
                        'Time limit',
                        assessment.timeLimitMinutes != null
                            ? '${assessment.timeLimitMinutes} minutes'
                            : 'No time limit',
                      ),
                      if (isQuiz) ...[
                        const Divider(height: AppSpacing.md),
                        _specRow(
                          context,
                          context.tr('Module ID'),
                          '${assessment.moduleId ?? context.tr('None')}',
                        ),
                        const Divider(height: AppSpacing.md),
                        _specRow(
                          context,
                          context.tr('Sequence'),
                          '${assessment.sequence}',
                        ),
                      ],
                      const Divider(height: AppSpacing.md),
                      _specRow(
                        context,
                        context.tr('Shuffle questions'),
                        assessment.isFinal || assessment.shuffleQuestions
                            ? context.tr('Yes')
                            : context.tr('No'),
                      ),
                      const Divider(height: AppSpacing.md),
                      _specRow(
                        context,
                        context.tr('Shuffle options'),
                        assessment.isFinal || assessment.shuffleOptions
                            ? context.tr('Yes')
                            : context.tr('No'),
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: AppSpacing.lg),

                // Questions Section
                Row(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: [
                    const Expanded(
                      child: SectionHeading(
                        'Attached questions',
                        subtitle: 'Questions attached to this assessment in presentation order.',
                      ),
                    ),
                    if (isDraft && canCreateAssessmentQuestions(identity))
                      FilledButton.icon(
                        icon: const Icon(Icons.add, size: 18),
                        label: const LocalizedText('Add question'),
                        onPressed: () {
                          context.push(
                            '/workspace/training/versions/$versionId/assessments/$assessmentId/questions/new',
                          );
                        },
                      ),
                  ],
                ),
                const SizedBox(height: AppSpacing.sm),

                questionsAsync.when(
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
                          'Error loading questions: {error}',
                          values: {'error': '$err'},
                        ),
                        const SizedBox(height: AppSpacing.sm),
                        TextButton.icon(
                          onPressed: () => ref.refresh(
                            managedAssessmentQuestionsProvider((
                              versionId: versionId,
                              assessmentId: assessmentId,
                              page: _questionsPage,
                            )).future,
                          ),
                          icon: const Icon(Icons.refresh),
                          label: const LocalizedText('Retry'),
                        ),
                      ],
                    ),
                  ),
                  data: (page) {
                    final items = page.items;
                    if (items.isEmpty) {
                      return const EmptyView(
                        message: 'No questions attached yet.',
                        icon: Icons.help_outline,
                      );
                    }

                    return Column(
                      children: [
                        ...items.map((q) {
                          return Padding(
                            padding: const EdgeInsets.only(
                              bottom: AppSpacing.sm,
                            ),
                            child: CustomCard(
                              child: Row(
                                children: [
                                  CircleAvatar(
                                    radius: 16,
                                    backgroundColor: Theme.of(context)
                                        .colorScheme
                                        .primaryContainer,
                                    child: Text(
                                      '${q.position}',
                                      style: TextStyle(
                                        fontWeight: FontWeight.bold,
                                        color: Theme.of(context)
                                            .colorScheme
                                            .onPrimaryContainer,
                                      ),
                                    ),
                                  ),
                                  const SizedBox(width: AppSpacing.md),
                                  Expanded(
                                    child: Column(
                                      crossAxisAlignment:
                                          CrossAxisAlignment.start,
                                      children: [
                                        LocalizedText(
                                          'Question Revision #{id}',
                                          values: {
                                            'id': q.questionRevisionId
                                                .toString(),
                                          },
                                          style: Theme.of(context)
                                              .textTheme
                                              .titleSmall
                                              ?.copyWith(
                                                fontWeight: FontWeight.w600,
                                              ),
                                        ),
                                        const SizedBox(height: 2),
                                        LocalizedText(
                                          'Points: {points}',
                                          values: {
                                            'points': q.points.toString(),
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
                                        if (q.minimumPassingPoints != null &&
                                            q
                                                .minimumPassingPoints!
                                                .isNotEmpty) ...[
                                          const SizedBox(height: 2),
                                          Text(
                                            context.tr(
                                              'Min passing points: {points}',
                                              {
                                                'points':
                                                    q.minimumPassingPoints!,
                                              },
                                            ),
                                            style: Theme.of(context)
                                                .textTheme
                                                .bodySmall
                                                ?.copyWith(
                                                  color: Theme.of(context)
                                                      .colorScheme
                                                      .primary,
                                                ),
                                          ),
                                        ],
                                        if (q
                                            .evaluationCriteria
                                            .isNotEmpty) ...[
                                          const SizedBox(height: 2),
                                          Text(
                                            context.tr('Criteria: {criteria}', {
                                              'criteria': q.evaluationCriteria,
                                            }),
                                            maxLines: 2,
                                            overflow: TextOverflow.ellipsis,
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
                                      ],
                                    ),
                                  ),
                                  if (isDraft &&
                                      canAccessAssessmentQuestionEditForm(
                                        identity,
                                      ))
                                    IconButton(
                                      tooltip: context.tr('Edit attachment'),
                                      icon: const Icon(
                                        Icons.edit_outlined,
                                        size: 20,
                                      ),
                                      onPressed: () {
                                        context.push(
                                          '/workspace/training/versions/$versionId/assessments/$assessmentId/questions/${q.id}/edit',
                                          extra: q,
                                        );
                                      },
                                    ),
                                ],
                              ),
                            ),
                          );
                        }),
                        if (page.hasMore || _questionsPage > 1)
                          Padding(
                            padding: const EdgeInsets.symmetric(
                              vertical: AppSpacing.sm,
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
                                  onPressed: _questionsPage > 1
                                      ? () => setState(() => _questionsPage--)
                                      : null,
                                ),
                                LocalizedText(
                                  'Page {page} · {count} total',
                                  values: {
                                    'page': _questionsPage.toString(),
                                    'count': page.count.toString(),
                                  },
                                  style: Theme.of(context).textTheme.bodySmall,
                                ),
                                TextButton.icon(
                                  label: const LocalizedText('Next'),
                                  icon: const Icon(Icons.chevron_right),
                                  onPressed: page.hasMore
                                      ? () => setState(() => _questionsPage++)
                                      : null,
                                ),
                              ],
                            ),
                          ),
                      ],
                    );
                  },
                ),
              ],
            ),
          );
        },
      ),
    );
  }

  Widget _specRow(BuildContext context, String label, String value) {
    return Row(
      mainAxisAlignment: MainAxisAlignment.spaceBetween,
      children: [
        Text(
          label,
          style: Theme.of(context).textTheme.bodyMedium
              ?.copyWith(color: Theme.of(context).colorScheme.onSurfaceVariant),
        ),
        Text(
          value,
          style: Theme.of(context).textTheme.bodyMedium
              ?.copyWith(fontWeight: FontWeight.bold),
        ),
      ],
    );
  }
}
