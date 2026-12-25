import 'package:flutter/material.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/presentation/components/status_badge.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/assessments/domain/models/assessment.dart';
import 'package:training_app/features/learning/domain/models/assignment_detail.dart';

typedef LessonTarget = ({int moduleId, LessonLearning lesson});

class LearnerStepContext {
  final LessonTarget? previousLesson;
  final LessonTarget? nextLessonInModule;
  final AssessmentOverview? moduleQuiz;
  final LessonTarget? nextModuleLesson;
  final AssessmentOverview? finalAssessment;

  const LearnerStepContext({
    this.previousLesson,
    this.nextLessonInModule,
    this.moduleQuiz,
    this.nextModuleLesson,
    this.finalAssessment,
  });

  static String lessonRoute(int assignmentId, LessonTarget target) {
    final kind = target.lesson.type.toUpperCase() == 'VIDEO' ? 'video' : 'text';
    return '/learning/assignments/$assignmentId/modules/${target.moduleId}/lessons/${target.lesson.id}/$kind';
  }

  static String assessmentRoute(int assignmentId, AssessmentOverview item) {
    if (item.kind == AssessmentKind.quiz && item.moduleId != null) {
      return '/learning/assignments/$assignmentId/assessments?module=${item.moduleId}';
    }
    return '/learning/assignments/$assignmentId/assessments';
  }
}

LearnerStepContext buildLearnerStepContext({
  required AssignmentDetail detail,
  AssignmentAssessments? assessments,
  required int moduleId,
  required int lessonId,
}) {
  final flat = <LessonTarget>[];
  for (final module in detail.modules) {
    for (final lesson in module.lessons) {
      flat.add((moduleId: module.id, lesson: lesson));
    }
  }
  final flatIndex = flat.indexWhere((t) => t.lesson.id == lessonId);
  LessonTarget? previousLesson;
  if (flatIndex > 0 && !flat[flatIndex - 1].lesson.locked) {
    previousLesson = flat[flatIndex - 1];
  }

  final moduleIndex = detail.modules.indexWhere((m) => m.id == moduleId);
  if (moduleIndex == -1) {
    return LearnerStepContext(previousLesson: previousLesson);
  }
  final currentModule = detail.modules[moduleIndex];
  final lessonIndex = currentModule.lessons.indexWhere((l) => l.id == lessonId);
  LessonTarget? nextLessonInModule;
  AssessmentOverview? moduleQuiz;
  LessonTarget? nextModuleLesson;
  AssessmentOverview? finalAssessment;

  if (lessonIndex != -1 && lessonIndex + 1 < currentModule.lessons.length) {
    final candidate = currentModule.lessons[lessonIndex + 1];
    if (!candidate.locked) {
      nextLessonInModule = (moduleId: currentModule.id, lesson: candidate);
    }
  } else if (lessonIndex != -1) {
    final items = assessments?.assessments ?? const <AssessmentOverview>[];
    final quizzes = items
        .where((a) => a.kind == AssessmentKind.quiz && a.moduleId == moduleId)
        .toList();
    if (quizzes.isNotEmpty) {
      moduleQuiz = quizzes.firstWhere(
        (a) => a.isRequired && !a.passed,
        orElse: () => quizzes.firstWhere(
          (a) => !a.passed,
          orElse: () => quizzes.first,
        ),
      );
    }
    if (moduleIndex + 1 < detail.modules.length) {
      final nextModule = detail.modules[moduleIndex + 1];
      if (nextModule.lessons.isNotEmpty && !nextModule.lessons.first.locked) {
        nextModuleLesson = (
          moduleId: nextModule.id,
          lesson: nextModule.lessons.first,
        );
      }
    } else {
      final finals = items
          .where(
            (a) =>
                a.kind == AssessmentKind.finalAssessment || a.moduleId == null,
          )
          .toList();
      if (finals.isNotEmpty) {
        finalAssessment = finals.first;
      }
    }
  }

  return LearnerStepContext(
    previousLesson: previousLesson,
    nextLessonInModule: nextLessonInModule,
    moduleQuiz: moduleQuiz,
    nextModuleLesson: nextModuleLesson,
    finalAssessment: finalAssessment,
  );
}

List<AssessmentOverview> moduleQuizzesFor(
  AssignmentAssessments? assessments,
  int moduleId,
) => (assessments?.assessments ?? const <AssessmentOverview>[])
    .where((a) => a.kind == AssessmentKind.quiz && a.moduleId == moduleId)
    .toList();

List<AssessmentOverview> finalAssessmentsFor(
  AssignmentAssessments? assessments,
) => (assessments?.assessments ?? const <AssessmentOverview>[])
    .where(
      (a) => a.kind == AssessmentKind.finalAssessment || a.moduleId == null,
    )
    .toList();

bool assessmentIsLocked(AssessmentOverview item) =>
    !item.passed &&
    !item.completed &&
    !item.eligibility.canStart &&
    !item.eligibility.canResume &&
    item.attemptsRemaining != 0 &&
    !item.attempts.any((a) => a.status == AttemptStatus.pendingReview);

class PostQuizNavigation {
  final AssessmentOverview currentAssessment;
  final AssessmentOverview? nextQuiz;
  final LessonTarget? nextModuleLesson;
  final String? nextModuleLockedReason;
  final AssessmentOverview? finalAssessment;
  final String? finalLockedReason;
  final bool pendingReview;
  final bool attemptsExhausted;

  const PostQuizNavigation({
    required this.currentAssessment,
    this.nextQuiz,
    this.nextModuleLesson,
    this.nextModuleLockedReason,
    this.finalAssessment,
    this.finalLockedReason,
    this.pendingReview = false,
    this.attemptsExhausted = false,
  });
}

PostQuizNavigation? buildPostQuizNavigation({
  required AssignmentDetail? detail,
  required AssignmentAssessments? assessments,
  required int assessmentId,
  required AssessmentAttemptSummary summary,
}) {
  if (detail == null || assessments == null) return null;
  final currentIndex = assessments.assessments.indexWhere(
    (item) => item.id == assessmentId,
  );
  if (currentIndex == -1) return null;
  final current = assessments.assessments[currentIndex];
  final pendingReview =
      summary.status == AttemptStatus.pendingReview ||
      current.attempts.any((a) => a.status == AttemptStatus.pendingReview);
  final attemptsExhausted =
      !current.passed &&
      !current.completed &&
      !pendingReview &&
      !current.eligibility.canStart &&
      !current.eligibility.canResume &&
      current.attemptsRemaining == 0;

  if (current.kind != AssessmentKind.quiz ||
      current.moduleId == null ||
      detail.status.toUpperCase() == 'CANCELLED') {
    return PostQuizNavigation(
      currentAssessment: current,
      pendingReview: pendingReview,
      attemptsExhausted: attemptsExhausted,
    );
  }

  final siblings = assessments.assessments
      .where(
        (item) =>
            item.kind == AssessmentKind.quiz &&
            item.moduleId == current.moduleId &&
            item.id != current.id &&
            !item.passed &&
            !assessmentIsLocked(item) &&
            (item.eligibility.canStart || item.eligibility.canResume),
      )
      .toList();
  AssessmentOverview? nextQuiz;
  if (siblings.isNotEmpty) {
    nextQuiz = siblings.firstWhere(
      (item) => item.isRequired,
      orElse: () => siblings.first,
    );
  }

  final moduleIndex = detail.modules.indexWhere(
    (mod) => mod.id == current.moduleId,
  );
  LessonTarget? nextModuleLesson;
  String? nextModuleLockedReason;
  AssessmentOverview? finalAssessment;
  String? finalLockedReason;

  ModuleLearning? nextModule;
  if (moduleIndex != -1) {
    for (var i = moduleIndex + 1; i < detail.modules.length; i++) {
      if (detail.modules[i].lessons.isNotEmpty) {
        nextModule = detail.modules[i];
        break;
      }
    }
  }

  if (nextModule != null) {
    final firstLesson = nextModule.lessons.first;
    if (firstLesson.locked) {
      nextModuleLockedReason =
          firstLesson.blockingReason ?? nextModule.blockingReason ?? 'Locked';
    } else {
      nextModuleLesson = (moduleId: nextModule.id, lesson: firstLesson);
    }
  } else {
    final finals = finalAssessmentsFor(
      assessments,
    ).where((item) => !item.passed).toList();
    if (finals.isNotEmpty) {
      final candidate = finals.first;
      if (assessmentIsLocked(candidate)) {
        finalLockedReason = candidate.eligibility.blockingReason ?? 'Locked';
      } else {
        finalAssessment = candidate;
      }
    }
  }

  return PostQuizNavigation(
    currentAssessment: current,
    nextQuiz: nextQuiz,
    nextModuleLesson: nextModuleLesson,
    nextModuleLockedReason: nextModuleLockedReason,
    finalAssessment: finalAssessment,
    finalLockedReason: finalLockedReason,
    pendingReview: pendingReview,
    attemptsExhausted: attemptsExhausted,
  );
}

class ModuleAssessmentCard extends StatelessWidget {
  final AssessmentOverview assessment;
  final VoidCallback? onTap;

  const ModuleAssessmentCard({
    super.key,
    required this.assessment,
    this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final pendingReview = assessment.attempts.any(
      (a) => a.status == AttemptStatus.pendingReview,
    );
    final locked = assessmentIsLocked(assessment);
    final statusText = pendingReview
        ? 'Pending evaluation'
        : assessment.passed || assessment.completed
        ? 'Completed'
        : assessment.eligibility.canResume
        ? 'In progress'
        : assessment.eligibility.canStart
        ? 'Ready'
        : assessment.attemptsRemaining == 0
        ? 'No attempts left'
        : 'Locked';
    final badgeStatus = assessment.passed || assessment.completed
        ? BadgeStatus.success
        : locked || assessment.attemptsRemaining == 0
        ? BadgeStatus.warning
        : BadgeStatus.info;
    final kindLabel = assessment.kind == AssessmentKind.quiz
        ? 'Module quiz'
        : 'Final assessment';
    final canOpen = !locked && onTap != null;

    return Card(
      color: locked
          ? colors.surfaceContainerLow
          : colors.surfaceContainerHighest.withValues(alpha: 0.45),
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: BorderSide(
          color: locked ? colors.outlineVariant : colors.outline,
        ),
      ),
      child: InkWell(
        borderRadius: BorderRadius.circular(14),
        onTap: canOpen ? onTap : null,
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Icon(
                    locked
                        ? Icons.lock_outline
                        : assessment.passed || assessment.completed
                        ? Icons.check_circle_outline
                        : Icons.quiz_outlined,
                    color: locked
                        ? colors.onSurfaceVariant
                        : colors.primary,
                    size: 20,
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      assessment.title,
                      style: theme.textTheme.titleSmall?.copyWith(
                        fontWeight: FontWeight.w700,
                        color: locked ? colors.onSurfaceVariant : null,
                      ),
                    ),
                  ),
                  StatusBadge(text: statusText, status: badgeStatus),
                ],
              ),
              const SizedBox(height: 6),
              Wrap(
                spacing: 8,
                runSpacing: 4,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  LocalizedText(
                    kindLabel,
                    style: theme.textTheme.labelMedium?.copyWith(
                      color: colors.onSurfaceVariant,
                    ),
                  ),
                  LocalizedText(
                    assessment.isRequired ? 'Required' : 'Optional',
                    style: theme.textTheme.labelMedium?.copyWith(
                      color: assessment.isRequired
                          ? colors.primary
                          : colors.onSurfaceVariant,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ],
              ),
              if (locked && assessment.eligibility.blockingReason != null) ...[
                const SizedBox(height: 6),
                Text(
                  context.tr(assessment.eligibility.blockingReason!),
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: colors.onSurfaceVariant,
                  ),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

class LearnerContextualActions extends StatelessWidget {
  final LearnerStepContext step;
  final int assignmentId;
  final bool busy;
  final ValueChanged<String> onNavigate;

  const LearnerContextualActions({
    super.key,
    required this.step,
    required this.assignmentId,
    required this.onNavigate,
    this.busy = false,
  });

  @override
  Widget build(BuildContext context) {
    final quiz = step.moduleQuiz;
    final quizLocked = quiz != null && assessmentIsLocked(quiz);
    final finalItem = step.finalAssessment;
    final finalLocked = finalItem != null && assessmentIsLocked(finalItem);
    final hasAny =
        quiz != null || step.nextModuleLesson != null || finalItem != null;
    if (!hasAny) return const SizedBox.shrink();

    final colors = Theme.of(context).colorScheme;
    return Padding(
      padding: const EdgeInsets.only(top: AppSpacing.md),
      child: Wrap(
        spacing: AppSpacing.md,
        runSpacing: AppSpacing.sm,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          if (quiz != null)
            quizLocked
                ? Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(
                        Icons.lock_outline,
                        size: 16,
                        color: colors.onSurfaceVariant,
                      ),
                      const SizedBox(width: 6),
                      Flexible(
                        child: Text(
                          context.tr(
                            quiz.eligibility.blockingReason ?? 'Locked',
                          ),
                          style: Theme.of(context).textTheme.bodySmall
                              ?.copyWith(color: colors.onSurfaceVariant),
                        ),
                      ),
                    ],
                  )
                : (quiz.passed ||
                      quiz.completed ||
                      (!quiz.isRequired && step.nextModuleLesson != null))
                ? OutlinedButton.icon(
                    onPressed: busy
                        ? null
                        : () => onNavigate(
                            LearnerStepContext.assessmentRoute(
                              assignmentId,
                              quiz,
                            ),
                          ),
                    icon: const Icon(Icons.quiz_outlined, size: 18),
                    label: LocalizedText(
                      quiz.passed || quiz.completed
                          ? 'Review quiz'
                          : 'Take quiz',
                    ),
                  )
                : FilledButton.icon(
                    onPressed: busy
                        ? null
                        : () => onNavigate(
                            LearnerStepContext.assessmentRoute(
                              assignmentId,
                              quiz,
                            ),
                          ),
                    icon: const Icon(Icons.quiz_outlined, size: 18),
                    label: LocalizedText(
                      quiz.passed || quiz.completed
                          ? 'Review quiz'
                          : 'Take quiz',
                    ),
                  ),
          if (step.nextModuleLesson != null)
            quiz != null &&
                    !quiz.passed &&
                    !quiz.completed &&
                    quiz.isRequired
                ? OutlinedButton.icon(
                    onPressed: busy
                        ? null
                        : () => onNavigate(
                            LearnerStepContext.lessonRoute(
                              assignmentId,
                              step.nextModuleLesson!,
                            ),
                          ),
                    icon: const Icon(Icons.arrow_forward, size: 18),
                    label: const LocalizedText('Continue to next module'),
                  )
                : FilledButton.icon(
                    onPressed: busy
                        ? null
                        : () => onNavigate(
                            LearnerStepContext.lessonRoute(
                              assignmentId,
                              step.nextModuleLesson!,
                            ),
                          ),
                    icon: const Icon(Icons.arrow_forward, size: 18),
                    label: const LocalizedText('Continue to next module'),
                  ),
          if (finalItem != null)
            finalLocked
                ? Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(
                        Icons.lock_outline,
                        size: 16,
                        color: colors.onSurfaceVariant,
                      ),
                      const SizedBox(width: 6),
                      Flexible(
                        child: Text(
                          context.tr(
                            finalItem.eligibility.blockingReason ?? 'Locked',
                          ),
                          style: Theme.of(context).textTheme.bodySmall
                              ?.copyWith(color: colors.onSurfaceVariant),
                        ),
                      ),
                    ],
                  )
                : FilledButton.icon(
                    onPressed: busy
                        ? null
                        : () => onNavigate(
                            LearnerStepContext.assessmentRoute(
                              assignmentId,
                              finalItem,
                            ),
                          ),
                    icon: const Icon(Icons.assignment_outlined, size: 18),
                    label: const LocalizedText('Take final assessment'),
                  ),
        ],
      ),
    );
  }
}
