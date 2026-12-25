import 'package:flutter/material.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/presentation/components/cinematic_components.dart';
import 'package:training_app/core/presentation/components/error_view.dart';
import 'package:training_app/core/presentation/components/api_error_view.dart';
import 'package:training_app/core/presentation/components/loading_view.dart';
import 'package:training_app/core/presentation/components/empty_view.dart';
import 'package:training_app/core/presentation/components/status_badge.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/assessments/presentation/controllers/assessment_controller.dart';
import 'package:training_app/features/learning/presentation/controllers/learning_controller.dart';
import 'package:training_app/features/learning/presentation/widgets/learner_navigation.dart';

class LessonListScreen extends ConsumerWidget {
  final int assignmentId;
  final int moduleId;

  const LessonListScreen({
    super.key,
    required this.assignmentId,
    required this.moduleId,
  });

  BadgeStatus _getLessonStatusBadge(bool isCompleted) {
    return isCompleted ? BadgeStatus.success : BadgeStatus.warning;
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final detailAsync = ref.watch(assignmentDetailProvider(assignmentId));
    final assessments = ref
        .watch(assessmentOverviewProvider(assignmentId))
        .asData
        ?.value;

    return Scaffold(
      appBar: AppBar(title: const LocalizedText('Lessons')),
      body: detailAsync.when(
        data: (detail) {
          final moduleIndex = detail.modules.indexWhere(
            (m) => m.id == moduleId,
          );

          if (moduleIndex == -1) {
            return ErrorView(
              message: 'Module not found',
              onRetry: () =>
                  ref.invalidate(assignmentDetailProvider(assignmentId)),
            );
          }

          final module = detail.modules[moduleIndex];
          final lessons = module.lessons;
          final quizzes = moduleQuizzesFor(assessments, moduleId);
          final nextModule = moduleIndex + 1 < detail.modules.length
              ? detail.modules[moduleIndex + 1]
              : null;
          final nextModuleLesson =
              nextModule != null &&
                  nextModule.lessons.isNotEmpty &&
                  !nextModule.lessons.first.locked
              ? (moduleId: nextModule.id, lesson: nextModule.lessons.first)
              : null;

          if (module.locked &&
              !lessons.any(
                (lesson) => !lesson.locked && lesson.progress.completed,
              )) {
            return ErrorView(
              message: module.blockingReason ?? 'Locked',
              onRetry: () =>
                  ref.invalidate(assignmentDetailProvider(assignmentId)),
            );
          }

          if (lessons.isEmpty && quizzes.isEmpty) {
            return RefreshIndicator(
              onRefresh: () => ref
                  .refresh(assignmentDetailProvider(assignmentId).future)
                  .then<void>((_) {}, onError: (Object _, StackTrace _) {}),
              child: CustomScrollView(
                physics: const AlwaysScrollableScrollPhysics(),
                slivers: [
                  SliverFillRemaining(
                    child: EmptyView(
                      message: 'No lessons found in this module.',
                      icon: Icons.play_lesson_outlined,
                    ),
                  ),
                ],
              ),
            );
          }

          return RefreshIndicator(
            onRefresh: () async {
              ref.invalidate(assessmentOverviewProvider(assignmentId));
              await ref
                  .refresh(assignmentDetailProvider(assignmentId).future)
                  .then<void>((_) {}, onError: (Object _, StackTrace _) {});
            },
            child: ListView(
              physics: const AlwaysScrollableScrollPhysics(),
              padding: AppSpacing.pagePadding,
              children: [
                for (var index = 0; index < lessons.length; index++) ...[
                  if (index > 0) AppSpacing.gapMd,
                  Builder(
                    builder: (context) {
                      final lesson = lessons[index];
                      final isCompleted = lesson.progress.completed;
                      return LearningCard(
                        title: '${lesson.position}. ${lesson.title}',
                        subtitle: lesson.locked
                            ? context.tr(lesson.blockingReason ?? 'Locked')
                            : lesson.type.toUpperCase(),
                        status: lesson.locked
                            ? 'Locked'
                            : isCompleted
                            ? 'COMPLETED'
                            : 'PENDING',
                        badgeStatus: _getLessonStatusBadge(isCompleted),
                        icon: lesson.locked
                            ? Icons.lock_outline
                            : isCompleted
                            ? Icons.check_circle_outline
                            : lesson.type.toUpperCase() == 'VIDEO'
                            ? Icons.play_circle_outline
                            : Icons.article_outlined,
                        footer: LocalizedText(
                          lesson.isRequired ? '• REQUIRED' : 'Optional',
                          style: Theme.of(context).textTheme.labelMedium
                              ?.copyWith(
                                color: Theme.of(context)
                                    .colorScheme
                                    .onSurfaceVariant,
                              ),
                        ),
                        onTap: lesson.locked
                            ? null
                            : () {
                                if (lesson.type.toUpperCase() == 'TEXT') {
                                  context.go(
                                    '/learning/assignments/$assignmentId/modules/$moduleId/lessons/${lesson.id}/text',
                                  );
                                } else if (lesson.type.toUpperCase() ==
                                    'VIDEO') {
                                  context.push(
                                    '/learning/assignments/$assignmentId/modules/$moduleId/lessons/${lesson.id}/video',
                                  );
                                } else {
                                  ScaffoldMessenger.of(context).showSnackBar(
                                    SnackBar(
                                      content: LocalizedText(
                                        '{type} lessons are not supported yet.',
                                        values: {'type': lesson.type},
                                      ),
                                    ),
                                  );
                                }
                              },
                      );
                    },
                  ),
                ],
                if (quizzes.isNotEmpty) ...[
                  AppSpacing.gapLg,
                  for (final quiz in quizzes)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 8),
                      child: ModuleAssessmentCard(
                        assessment: quiz,
                        onTap: () => context.push(
                          LearnerStepContext.assessmentRoute(
                            assignmentId,
                            quiz,
                          ),
                        ),
                      ),
                    ),
                ],
                if (nextModuleLesson != null) ...[
                  AppSpacing.gapMd,
                  Align(
                    alignment: Alignment.centerRight,
                    child: OutlinedButton.icon(
                      onPressed: () => context.go(
                        LearnerStepContext.lessonRoute(
                          assignmentId,
                          nextModuleLesson,
                        ),
                      ),
                      icon: const Icon(Icons.arrow_forward, size: 18),
                      label: const LocalizedText('Continue to next module'),
                    ),
                  ),
                ],
              ],
            ),
          );
        },
        loading: () => const LoadingView(),
        error: (error, stackTrace) => ApiErrorView(
          error: error,
          onRetry: () => ref.invalidate(assignmentDetailProvider(assignmentId)),
        ),
      ),
    );
  }
}
