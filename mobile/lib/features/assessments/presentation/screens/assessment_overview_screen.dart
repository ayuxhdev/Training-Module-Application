import 'package:flutter/material.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/presentation/components/custom_card.dart';
import 'package:training_app/core/presentation/components/cinematic_components.dart';
import 'package:training_app/core/presentation/components/cinematic_notice.dart';
import 'package:training_app/core/presentation/components/status_badge.dart';
import 'package:training_app/core/presentation/components/empty_view.dart';
import 'package:training_app/core/presentation/components/api_error_view.dart';
import 'package:training_app/core/presentation/components/loading_view.dart';
import 'package:training_app/features/assessments/domain/models/assessment.dart';
import 'package:training_app/features/assessments/presentation/controllers/assessment_controller.dart';

class AssessmentOverviewScreen extends ConsumerWidget {
  final int assignmentId;
  final int? moduleId;

  const AssessmentOverviewScreen({
    super.key,
    required this.assignmentId,
    this.moduleId,
  });

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final provider = assessmentOverviewProvider(assignmentId);
    return Scaffold(
      appBar: AppBar(
        title: LocalizedText(
          moduleId == null ? 'Assessments' : 'Module assessments',
        ),
      ),
      body: ref
          .watch(provider)
          .when(
            skipLoadingOnReload: false,
            skipLoadingOnRefresh: false,
            loading: () =>
                const LoadingView(message: 'Loading your assessments...'),
            error: (error, _) => ApiErrorView(
              error: error,
              onRetry: () => ref.invalidate(provider),
            ),
            data: (catalog) {
              if (catalog == null) return const LoadingView();
              final assessments = catalog.assessments
                  .where(
                    (item) => moduleId == null || item.moduleId == moduleId,
                  )
                  .toList();
              return RefreshIndicator(
                onRefresh: () async {
                  try {
                    await ref.refresh(provider.future).then<void>((_) {});
                  } catch (_) {
                    // The provider renders the refresh failure with a retry action.
                  }
                },
                child: ListView(
                  physics: const AlwaysScrollableScrollPhysics(),
                  padding: const EdgeInsets.all(16),
                  children: [
                    CinematicHero(
                      eyebrow: 'Assessment center',
                      title: context.tr('Put your learning into practice.'),
                      subtitle: context.tr(
                        'Review your requirements and attempts before you begin.',
                      ),
                      icon: Icons.quiz_outlined,
                    ),
                    const SizedBox(height: 24),
                    if (assessments.isEmpty)
                      const EmptyView(
                        message: 'No assessments available here.',
                        icon: Icons.quiz_outlined,
                      ),
                    for (final assessment in assessments)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 16),
                        child: _AssessmentCard(
                          assignmentId: assignmentId,
                          assessment: assessment,
                        ),
                      ),
                  ],
                ),
              );
            },
          ),
    );
  }
}

class _AssessmentCard extends StatelessWidget {
  final int assignmentId;
  final AssessmentOverview assessment;
  const _AssessmentCard({required this.assignmentId, required this.assessment});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final item = assessment;
    final selectedLanguage = AppLocalizations.of(context).locale.languageCode;
    final missingTranslation =
        item.revisedExam &&
        !item.availableContentLanguages.contains(selectedLanguage);
    final base = '/learning/assignments/$assignmentId/assessments/${item.id}';
    final pendingReview = item.attempts.any(
      (attempt) => attempt.status == AttemptStatus.pendingReview,
    );
    final label = pendingReview
        ? 'Pending evaluation'
        : item.completed
        ? 'Completed'
        : item.eligibility.canResume
        ? 'In progress'
        : item.eligibility.canStart
        ? 'Ready'
        : item.attemptsRemaining == 0
        ? 'No attempts left'
        : 'Locked';
    return CustomCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              ExcludeSemantics(
                child: Container(
                  padding: const EdgeInsets.all(8),
                  decoration: BoxDecoration(
                    color: item.completed
                        ? colors.primaryContainer.withValues(alpha: 0.5)
                        : colors.surfaceContainerHighest,
                    borderRadius: BorderRadius.circular(12),
                  ),
                  child: Icon(
                    item.completed ? Icons.task_alt : Icons.quiz_outlined,
                    color: colors.primary,
                    size: 24,
                  ),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Align(
                  alignment: Alignment.centerRight,
                  child: StatusBadge(
                    text: label,
                    status: item.completed
                        ? BadgeStatus.success
                        : item.eligibility.canStart ||
                              item.eligibility.canResume
                        ? BadgeStatus.info
                        : BadgeStatus.warning,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 16),
          Text(
            item.title,
            style: theme.textTheme.titleLarge?.copyWith(
              fontWeight: FontWeight.w600,
            ),
          ),
          const SizedBox(height: 4),
          Text(
            '${context.tr(item.kind == AssessmentKind.quiz ? 'Module quiz' : 'Final assessment')} • ${context.tr(item.isRequired ? 'Required' : 'Optional')}',
            style: theme.textTheme.bodyMedium?.copyWith(
              color: colors.onSurfaceVariant,
            ),
          ),
          const SizedBox(height: 16),
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: colors.surfaceContainerLow,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: colors.outlineVariant),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  item.instructions.isNotEmpty
                      ? item.instructions
                      : item.revisedExam
                      ? context.tr(
                          'Answer every objective question correctly. Written responses may require manual evaluation.',
                        )
                      : context.tr('Passing score: {score}%', {
                          'score': item.passPercentage,
                        }),
                ),
                const SizedBox(height: 4),
                Text(
                  context.tr('Attempts remaining: {remaining} of {total}', {
                    'remaining': context.number(item.attemptsRemaining),
                    'total': context.number(item.maxAttempts),
                  }),
                ),
                if (item.timeLimitMinutes != null) ...[
                  const SizedBox(height: 4),
                  Text(
                    context.tr('Time limit: {minutes} minutes', {
                      'minutes': context.number(item.timeLimitMinutes!),
                    }),
                  ),
                  if (item.revisedExam)
                    const LocalizedText(
                      'The timer keeps running when you leave. Only answers saved before the deadline are graded.',
                    ),
                ],
              ],
            ),
          ),
          if (item.eligibility.blockingReason != null)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 12),
              child: CinematicNotice(
                message: context.tr(item.eligibility.blockingReason!),
                icon: item.eligibility.canResume
                    ? Icons.pause_circle_outline
                    : Icons.lock_outline,
              ),
            )
          else if (item.attemptsRemaining == 0 && !item.completed)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 12),
              child: const CinematicNotice(
                message: 'You have reached the maximum attempt limit for this assessment.',
                icon: Icons.block_outlined,
              ),
            ),
          if (missingTranslation &&
              !item.eligibility.canResume &&
              item.eligibility.canStart)
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 12),
              child: LocalizedText(
                'Hindi is not available for this exam. Switch the app language to English in Profile to start it.',
              ),
            ),
          if ((item.eligibility.canStart && !missingTranslation) ||
              item.eligibility.canResume) ...[
            const SizedBox(height: 12),
            FilledButton.icon(
              style: FilledButton.styleFrom(
                minimumSize: const Size.fromHeight(48),
              ),
              icon: Icon(
                item.eligibility.canResume ? Icons.play_arrow : Icons.edit_note,
              ),
              label: LocalizedText(
                item.eligibility.canResume
                    ? 'Resume assessment'
                    : 'Start assessment',
              ),
              onPressed: () => context.push(
                item.eligibility.canResume && item.ongoingAttemptId != null
                    ? '$base/attempts/${item.ongoingAttemptId}'
                    : '$base/attempt',
              ),
            ),
          ],
          if (item.attempts.isNotEmpty) ...[
            const Divider(height: 32),
            const SectionHeading(
              'Attempt history',
              subtitle: 'Your recorded attempts and results.',
            ),
            for (final attempt in item.attempts)
              ListTile(
                contentPadding: EdgeInsets.zero,
                leading: ExcludeSemantics(
                  child: Container(
                    padding: const EdgeInsets.all(6),
                    decoration: BoxDecoration(
                      color: attempt.passed == true
                          ? colors.primaryContainer.withValues(alpha: 0.5)
                          : colors.surfaceContainerHighest,
                      borderRadius: BorderRadius.circular(8),
                    ),
                    child: Icon(
                      attempt.passed == true
                          ? Icons.check_circle_outline
                          : Icons.history_rounded,
                      color: colors.primary,
                      size: 20,
                    ),
                  ),
                ),
                title: Text(
                  context.tr('Attempt {number}', {
                    'number': context.number(attempt.attemptNumber),
                  }),
                ),
                subtitle: Text(context.tr(attemptLabel(attempt))),
                trailing: ExcludeSemantics(
                  child: Icon(
                    attempt.isClosed || item.eligibility.canResume
                        ? Icons.chevron_right
                        : Icons.lock_outline,
                  ),
                ),
                onTap: attempt.isClosed || item.eligibility.canResume
                    ? () => context.push('$base/attempts/${attempt.id}')
                    : null,
              ),
          ],
        ],
      ),
    );
  }
}

String attemptLabel(AssessmentAttemptSummary attempt) =>
    switch (attempt.status) {
      AttemptStatus.inProgress => 'In progress',
      AttemptStatus.pendingReview => 'Pending evaluation',
      AttemptStatus.expired =>
        attempt.passed == true ? 'Passed at deadline' : 'Expired',
      AttemptStatus.abandoned => 'Abandoned',
      AttemptStatus.submitted =>
        attempt.passed == true ? 'Passed' : 'Not passed',
    };
