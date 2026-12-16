import 'package:flutter/material.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/presentation/components/custom_card.dart';
import 'package:training_app/core/presentation/components/status_badge.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/management/domain/models/management_models.dart';

class TrainingNavigationCard extends StatelessWidget {
  const TrainingNavigationCard({
    super.key,
    required this.title,
    required this.description,
    required this.icon,
    required this.onTap,
  });

  final String title;
  final String description;
  final IconData icon;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Card(
      margin: EdgeInsets.zero,
      child: ListTile(
        minTileHeight: 64,
        contentPadding: const EdgeInsets.symmetric(horizontal: AppSpacing.md),
        leading: DecoratedBox(
          decoration: BoxDecoration(
            color: colors.primaryContainer,
            borderRadius: BorderRadius.circular(10),
          ),
          child: Padding(
            padding: const EdgeInsets.all(AppSpacing.sm),
            child: Icon(icon, color: colors.onPrimaryContainer),
          ),
        ),
        title: LocalizedText(title, style: theme.textTheme.titleSmall),
        subtitle: LocalizedText(description),
        trailing: const Icon(Icons.chevron_right),
        onTap: onTap,
      ),
    );
  }
}

/// Reusable badge reflecting version lifecycle immutability and state.
class VersionLifecycleBadge extends StatelessWidget {
  final String status;

  const VersionLifecycleBadge({super.key, required this.status});

  @override
  Widget build(BuildContext context) {
    final normalized = status.toUpperCase();
    final badgeStatus = switch (normalized) {
      'PUBLISHED' => BadgeStatus.success,
      'DRAFT' => BadgeStatus.warning,
      'RETIRED' => BadgeStatus.neutral,
      _ => BadgeStatus.info,
    };
    return StatusBadge(text: normalized, status: badgeStatus);
  }
}

/// Reusable read-only summary row for a curriculum lesson.
class ManagedLessonSummaryRow extends StatelessWidget {
  final ManagedLessonSummary lesson;
  final VoidCallback? onEdit;

  const ManagedLessonSummaryRow({super.key, required this.lesson, this.onEdit});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final isVideo = lesson.lessonType.toUpperCase() == 'VIDEO';

    return Padding(
      padding: const EdgeInsets.symmetric(vertical: AppSpacing.xs),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.center,
        children: [
          Icon(
            isVideo ? Icons.play_circle_outline : Icons.article_outlined,
            size: 20,
            color: isVideo
                ? theme.colorScheme.primary
                : theme.colorScheme.onSurfaceVariant,
          ),
          const SizedBox(width: AppSpacing.sm),
          Expanded(
            child: Text(
              '${lesson.order}. ${lesson.title}',
              style: theme.textTheme.bodyMedium?.copyWith(
                fontWeight: FontWeight.w500,
              ),
            ),
          ),
          const SizedBox(width: AppSpacing.xs),
          StatusBadge(
            text: isVideo ? 'VIDEO' : 'TEXT',
            status: isVideo ? BadgeStatus.info : BadgeStatus.neutral,
          ),
          const SizedBox(width: AppSpacing.xs),
          StatusBadge(
            text: lesson.isRequired ? 'REQUIRED' : 'OPTIONAL',
            status: lesson.isRequired ? BadgeStatus.neutral : BadgeStatus.info,
          ),
          if (onEdit != null) ...[
            const SizedBox(width: AppSpacing.xs),
            IconButton(
              icon: const Icon(Icons.edit_outlined, size: 18),
              tooltip: context.tr(
                isVideo ? 'Edit video lesson' : 'Edit lesson',
              ),
              visualDensity: VisualDensity.compact,
              padding: EdgeInsets.zero,
              constraints: const BoxConstraints(),
              onPressed: onEdit,
            ),
          ],
        ],
      ),
    );
  }
}

/// Reusable module card presenting module details, ordered lessons,
/// and future disabled authoring action slots.
class ManagedModuleCard extends StatelessWidget {
  final ManagedModule module;
  final Widget? actionSlot;
  final void Function(ManagedLessonSummary lesson)? onEditLesson;

  const ManagedModuleCard({
    super.key,
    required this.module,
    this.actionSlot,
    this.onEditLesson,
  });

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);

    return CustomCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Container(
                padding: const EdgeInsets.all(8),
                decoration: BoxDecoration(
                  color: theme.colorScheme.surfaceContainerHigh,
                  borderRadius: BorderRadius.circular(8),
                ),
                child: Icon(
                  Icons.view_module_outlined,
                  size: 20,
                  color: theme.colorScheme.primary,
                ),
              ),
              const SizedBox(width: AppSpacing.sm),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    LocalizedText(
                      'Module {order}: {title}',
                      values: {
                        'order': module.order.toString(),
                        'title': module.title,
                      },
                      style: theme.textTheme.titleMedium?.copyWith(
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    if (module.description.isNotEmpty) ...[
                      const SizedBox(height: 2),
                      Text(
                        module.description,
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                    ],
                  ],
                ),
              ),
              if (actionSlot != null) ...[
                const SizedBox(width: AppSpacing.xs),
                actionSlot!,
              ],
            ],
          ),
          const SizedBox(height: AppSpacing.sm),
          const Divider(height: 1),
          const SizedBox(height: AppSpacing.sm),
          if (module.lessons.isEmpty)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: AppSpacing.xs),
              child: LocalizedText(
                'No lessons currently in this module.',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                  fontStyle: FontStyle.italic,
                ),
              ),
            )
          else
            ...module.lessons.map(
              (lesson) => ManagedLessonSummaryRow(
                lesson: lesson,
                onEdit: onEditLesson != null
                    ? () => onEditLesson!(lesson)
                    : null,
              ),
            ),
        ],
      ),
    );
  }
}
