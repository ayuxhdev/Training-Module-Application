import 'package:flutter/material.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/core/presentation/components/cinematic_components.dart';
import 'package:training_app/core/presentation/components/empty_view.dart';
import 'package:training_app/core/presentation/components/api_error_view.dart';
import 'package:training_app/core/presentation/components/content_skeleton.dart';
import 'package:training_app/core/presentation/components/status_badge.dart';
import 'package:training_app/core/presentation/formatters/date_labels.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/learning/domain/models/assignment.dart';
import 'package:training_app/features/learning/presentation/controllers/learning_controller.dart';
import 'package:go_router/go_router.dart';

class LearningScreen extends ConsumerWidget {
  const LearningScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final assignmentsAsync = ref.watch(assignmentListProvider);

    return Scaffold(
      appBar: AppBar(title: const LocalizedText('Learning')),
      body: assignmentsAsync.when(
        skipLoadingOnRefresh: false,
        skipLoadingOnReload: false,
        data: (assignments) {
          return RefreshIndicator(
            onRefresh: () async {
              // The provider renders refresh errors; don't leak a second async error.
              await ref
                  .refresh(assignmentListProvider.future)
                  .then<void>((_) {}, onError: (Object _, StackTrace _) {});
            },
            child: assignments.isEmpty
                ? CustomScrollView(
                    physics: const AlwaysScrollableScrollPhysics(),
                    slivers: [
                      SliverFillRemaining(
                        child: const EmptyView(
                          message: 'No assignments found.',
                        ),
                      ),
                    ],
                  )
                : ListView.separated(
                    physics: const AlwaysScrollableScrollPhysics(),
                    padding: AppSpacing.pagePadding,
                    itemCount: assignments.length + 1,
                    separatorBuilder: (context, index) => AppSpacing.gapMd,
                    itemBuilder: (context, index) {
                      if (index == 0) {
                        return CinematicHero(
                          eyebrow: 'Learning library',
                          title: context.tr('Your next chapter.'),
                          subtitle: context.tr(
                            'Explore your assigned training and pick up where you left off.',
                          ),
                          icon: Icons.school_outlined,
                        );
                      }
                      final assignment = assignments[index - 1];
                      return _AssignmentCard(assignment: assignment);
                    },
                  ),
          );
        },
        loading: () => const SkeletonPage(child: LearningSkeleton()),
        error: (error, stackTrace) => ApiErrorView(
          error: error,
          onRetry: () => ref.invalidate(assignmentListProvider),
        ),
      ),
    );
  }
}

class _AssignmentCard extends StatelessWidget {
  final Assignment assignment;

  const _AssignmentCard({required this.assignment});

  BadgeStatus _getStatusBadge(String status) {
    switch (status.toUpperCase()) {
      case 'COMPLETED':
        return BadgeStatus.success;
      case 'IN_PROGRESS':
        return BadgeStatus.warning;
      case 'CANCELLED':
        return BadgeStatus.error;
      case 'ASSIGNED':
      default:
        return BadgeStatus.info;
    }
  }

  @override
  Widget build(BuildContext context) {
    final dueDate = assignment.dueAt;
    final formattedDate = dueDate != null
        ? assignmentDeadlineLabel(dueDate, context: context)
        : context.tr('No due date');
    final version = context.tr('Version: {number}', {
      'number': context.number(assignment.versionNumber),
    });

    return LearningCard(
      title: assignment.trainingTitle,
      subtitle: assignment.deliveryType == TrainingDelivery.digital
          ? version
          : '$version · ${context.tr(assignment.deliveryType.label)}',
      status: assignment.status,
      badgeStatus: _getStatusBadge(assignment.status),
      onTap: () => context.go('/learning/assignments/${assignment.id}'),
      footer: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            context.tr('Due: {date}', {'date': formattedDate}),
            style: Theme.of(context).textTheme.bodySmall?.copyWith(
              color: assignment.isOverdue
                  ? Theme.of(context).colorScheme.error
                  : null,
            ),
          ),
          const SizedBox(height: 16),
          if (assignment.deliveryType != TrainingDelivery.physical)
            LearningProgress(
              completed: assignment.progressSummary.requiredLessonsCompleted,
              total: assignment.progressSummary.requiredLessonsTotal,
              label: context.tr('Progress: {completed}/{total}', {
                'completed': context.number(
                  assignment.progressSummary.requiredLessonsCompleted,
                ),
                'total': context.number(
                  assignment.progressSummary.requiredLessonsTotal,
                ),
              }),
            ),
        ],
      ),
    );
  }
}
