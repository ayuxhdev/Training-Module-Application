import 'package:flutter/material.dart';
import 'package:training_app/features/certificates/presentation/widgets/assignment_certificate_panel.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/presentation/components/cinematic_components.dart';
import 'package:training_app/core/presentation/components/api_error_view.dart';
import 'package:training_app/core/presentation/components/loading_view.dart';
import 'package:training_app/core/presentation/components/primary_button.dart';
import 'package:training_app/core/presentation/components/status_badge.dart';
import 'package:training_app/core/presentation/formatters/date_labels.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/learning/domain/models/assignment.dart';
import 'package:training_app/features/learning/domain/models/assignment_detail.dart';
import 'package:training_app/features/learning/presentation/controllers/learning_controller.dart';

class AssignmentDetailScreen extends ConsumerWidget {
  final int assignmentId;

  const AssignmentDetailScreen({super.key, required this.assignmentId});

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
  Widget build(BuildContext context, WidgetRef ref) {
    final detailAsync = ref.watch(assignmentDetailProvider(assignmentId));

    return Scaffold(
      appBar: AppBar(title: const LocalizedText('Assignment Detail')),
      body: detailAsync.when(
        skipLoadingOnRefresh: false,
        skipLoadingOnReload: false,
        data: (detail) {
          final dueDate = detail.dueAt;
          final physicalOnly = detail.deliveryType == TrainingDelivery.physical;
          final physical = detail.physical;
          final formattedDate = dueDate != null
              ? assignmentDeadlineLabel(dueDate, context: context)
              : context.tr('No due date');
          final version = context.tr('Version: {number}', {
            'number': context.number(detail.versionNumber),
          });

          return RefreshIndicator(
            onRefresh: () async {
              await ref
                  .refresh(assignmentDetailProvider(assignmentId).future)
                  .then<void>((_) {}, onError: (Object _, StackTrace _) {});
            },
            child: CustomScrollView(
              physics: const AlwaysScrollableScrollPhysics(),
              slivers: [
                SliverPadding(
                  padding: AppSpacing.pagePadding,
                  sliver: SliverToBoxAdapter(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        CinematicHero(
                          eyebrow: 'Your training',
                          title: detail.trainingTitle,
                          subtitle:
                              detail.deliveryType == TrainingDelivery.digital
                              ? version
                              : '$version · ${context.tr(detail.deliveryType.label)}',
                          icon: Icons.play_lesson_outlined,
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.stretch,
                            children: [
                              Semantics(
                                liveRegion: true,
                                child: Align(
                                  alignment: Alignment.centerLeft,
                                  child: StatusBadge(
                                    text: detail.status.replaceAll('_', ' '),
                                    status: _getStatusBadge(detail.status),
                                  ),
                                ),
                              ),
                              AppSpacing.gapLg,
                              Text(
                                context.tr('Due: {date}', {
                                  'date': formattedDate,
                                }),
                                style: Theme.of(context).textTheme.bodyMedium
                                    ?.copyWith(
                                      color: detail.isOverdue
                                          ? Theme.of(context).colorScheme.error
                                          : null,
                                    ),
                              ),
                              if (!physicalOnly) ...[
                                AppSpacing.gapLg,
                                LearningProgress(
                                  completed: detail.requiredLessonsCompleted,
                                  total: detail.requiredLessonsTotal,
                                  label: context.tr(
                                    'Progress: {completed}/{total} lessons',
                                    {
                                      'completed': context.number(
                                        detail.requiredLessonsCompleted,
                                      ),
                                      'total': context.number(
                                        detail.requiredLessonsTotal,
                                      ),
                                    },
                                  ),
                                ),
                              ],
                              AppSpacing.gapLg,
                              if (detail.status.toUpperCase() == 'CANCELLED')
                                const LocalizedText(
                                  'This assignment was cancelled. Its learning content is unavailable.',
                                )
                              else if (!physicalOnly)
                                PrimaryButton(
                                  text: 'Start Training',
                                  onPressed: () => context.go(
                                    '/learning/assignments/$assignmentId/modules',
                                  ),
                                ),
                            ],
                          ),
                        ),
                        if (AppLocalizations.of(context).locale.languageCode ==
                                'hi' &&
                            detail.contentLanguage != 'hi') ...[
                          AppSpacing.gapMd,
                          const LocalizedText(
                            'Hindi content has not been approved for this training. The available content is in English.',
                          ),
                        ],
                        if (physical != null) ...[
                          AppSpacing.gapLg,
                          _PhysicalTrainingCard(progress: physical),
                        ],
                        if (!physicalOnly) ...[
                          AppSpacing.gapLg,
                          OutlinedButton.icon(
                            onPressed: () => context.push(
                              '/learning/assignments/$assignmentId/assessments',
                            ),
                            icon: const Icon(Icons.quiz_outlined),
                            label: const LocalizedText(
                              'Assessments and attempts',
                            ),
                          ),
                        ],
                        if (detail.status.toUpperCase() == 'COMPLETED' &&
                            detail.certificateId != null) ...[
                          const SizedBox(height: 12),
                          OutlinedButton.icon(
                            onPressed: () => context.push(
                              '/profile/certificates/${detail.certificateId}',
                            ),
                            icon: const Icon(Icons.workspace_premium_outlined),
                            label: const LocalizedText('Certificate'),
                          ),
                        ] else if (detail.status.toUpperCase() == 'COMPLETED' &&
                            detail.usesPremiumCertificate) ...[
                          AppSpacing.gapMd,
                          AssignmentCertificatePanel(
                            key: ValueKey(assignmentId),
                            assignmentId: assignmentId,
                          ),
                        ],
                        if (detail.feedbackAvailable) ...[
                          AppSpacing.gapMd,
                          OutlinedButton.icon(
                            onPressed: () => context.push(
                              '/development/feedback-assignments/$assignmentId',
                            ),
                            icon: const Icon(Icons.feedback_outlined),
                            label: const LocalizedText(
                              'Open training feedback',
                            ),
                          ),
                        ],
                      ],
                    ),
                  ),
                ),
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

class _PhysicalTrainingCard extends StatelessWidget {
  const _PhysicalTrainingCard({required this.progress});

  final PhysicalProgress progress;

  @override
  Widget build(BuildContext context) {
    final labels = MaterialLocalizations.of(context);
    return Card(
      child: Padding(
        padding: AppSpacing.pagePadding,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            LocalizedText(
              'In-person training',
              style: Theme.of(context).textTheme.titleMedium,
            ),
            Text(
              progress.complete
                  ? context.tr('Physical requirements met')
                  : context.tr('Physical requirements pending'),
            ),
            if (progress.instructions.isNotEmpty) ...[
              AppSpacing.gapMd,
              Text(progress.instructions),
            ],
            if (progress.sessions.isEmpty) ...[
              AppSpacing.gapMd,
              const LocalizedText('No sessions assigned yet.'),
            ],
            for (final session in progress.sessions) ...[
              const Divider(),
              Text(
                '${labels.formatMediumDate(session.scheduledAt.toLocal())} · '
                '${labels.formatTimeOfDay(TimeOfDay.fromDateTime(session.scheduledAt.toLocal()))}',
              ),
              Text(session.location),
              Text(switch (session.status) {
                'CANCELLED' => context.tr('Session cancelled'),
                'COMPLETED' => context.tr('Session completed'),
                _ => context.tr('Session scheduled'),
              }),
              if (session.instructions.isNotEmpty) Text(session.instructions),
              if (progress.attendanceRequired)
                Text(switch (session.attendance) {
                  'PRESENT' => context.tr('Attendance: Present'),
                  'ABSENT' => context.tr('Attendance: Absent'),
                  _ => context.tr('Attendance: Not recorded'),
                }),
              if (progress.practicalRequired)
                Text(switch (session.practicalPassed) {
                  true => context.tr('Practical evaluation: Passed'),
                  false => context.tr('Practical evaluation: Not passed'),
                  null => context.tr('Practical evaluation: Pending'),
                }),
            ],
          ],
        ),
      ),
    );
  }
}
