import 'package:flutter/material.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/presentation/components/cinematic_components.dart';
import 'package:training_app/core/presentation/components/status_badge.dart';
import 'package:training_app/core/presentation/components/api_error_view.dart';
import 'package:training_app/core/presentation/components/loading_view.dart';
import 'package:training_app/core/presentation/components/empty_view.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/assessments/presentation/controllers/assessment_controller.dart';
import 'package:training_app/features/learning/presentation/controllers/learning_controller.dart';
import 'package:training_app/features/learning/presentation/widgets/learner_navigation.dart';

class ModuleListScreen extends ConsumerWidget {
  final int assignmentId;

  const ModuleListScreen({super.key, required this.assignmentId});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final detailAsync = ref.watch(assignmentDetailProvider(assignmentId));
    final assessments = ref
        .watch(assessmentOverviewProvider(assignmentId))
        .asData
        ?.value;
    final finals = finalAssessmentsFor(assessments);

    return Scaffold(
      appBar: AppBar(title: const LocalizedText('Modules')),
      body: detailAsync.when(
        data: (detail) {
          final modules = detail.modules;

          if (modules.isEmpty) {
            return RefreshIndicator(
              onRefresh: () => ref
                  .refresh(assignmentDetailProvider(assignmentId).future)
                  .then<void>((_) {}, onError: (Object _, StackTrace _) {}),
              child: CustomScrollView(
                physics: const AlwaysScrollableScrollPhysics(),
                slivers: [
                  SliverFillRemaining(
                    child: EmptyView(
                      message: 'No modules found for this assignment.',
                      icon: Icons.view_module_outlined,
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
                for (var index = 0; index < modules.length; index++) ...[
                  if (index > 0) AppSpacing.gapLg,
                  Builder(
                    builder: (context) {
                      final module = modules[index];
                      final quizzes = moduleQuizzesFor(assessments, module.id);
                      final hasReplay = module.lessons.any(
                        (lesson) => !lesson.locked && lesson.progress.completed,
                      );
                      final moduleLocked = module.locked && !hasReplay;
                      final completedCount = module.lessons
                          .where((l) => l.progress.completed)
                          .length;
                      final allDone =
                          module.lessons.isNotEmpty &&
                          completedCount == module.lessons.length;
                      return Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          LearningCard(
                            title: '${module.position}. ${module.title}',
                            subtitle: module.locked
                                ? context.tr(module.blockingReason ?? 'Locked')
                                : module.description.isNotEmpty
                                ? module.description
                                : 'Explore the lessons in this module.',
                            status: module.locked
                                ? 'Locked'
                                : allDone
                                ? 'Completed'
                                : '${module.lessons.length} Lesson${module.lessons.length == 1 ? '' : 's'}',
                            badgeStatus: module.locked
                                ? BadgeStatus.warning
                                : allDone
                                ? BadgeStatus.success
                                : BadgeStatus.info,
                            icon: module.locked
                                ? Icons.lock_outline
                                : allDone
                                ? Icons.check_circle_outline
                                : Icons.layers_outlined,
                            onTap: moduleLocked
                                ? null
                                : () => context.go(
                                    '/learning/assignments/$assignmentId/modules/${module.id}/lessons',
                                  ),
                          ),
                          if (!moduleLocked && quizzes.isNotEmpty) ...[
                            const SizedBox(height: 8),
                            for (final quiz in quizzes)
                              Padding(
                                padding: const EdgeInsets.only(left: 16),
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
                        ],
                      );
                    },
                  ),
                ],
                if (finals.isNotEmpty) ...[
                  AppSpacing.gapLg,
                  LocalizedText(
                    'Final assessment',
                    style: Theme.of(context).textTheme.titleSmall?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const SizedBox(height: 8),
                  for (final item in finals)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 8),
                      child: ModuleAssessmentCard(
                        assessment: item,
                        onTap: () => context.push(
                          LearnerStepContext.assessmentRoute(
                            assignmentId,
                            item,
                          ),
                        ),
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
