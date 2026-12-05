import 'package:flutter/material.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/presentation/components/cinematic_components.dart';
import 'package:training_app/core/presentation/components/status_badge.dart';
import 'package:training_app/core/presentation/components/empty_view.dart';
import 'package:training_app/core/presentation/components/api_error_view.dart';
import 'package:training_app/core/presentation/formatters/date_labels.dart';
import 'package:training_app/core/presentation/components/content_skeleton.dart';
import 'package:training_app/features/certificates/presentation/controllers/certificate_controller.dart';

class CertificateListScreen extends ConsumerWidget {
  const CertificateListScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Scaffold(
      appBar: AppBar(title: const LocalizedText('My Certificates')),
      body: ref
          .watch(certificateListProvider)
          .when(
            skipLoadingOnRefresh: false,
            skipLoadingOnReload: false,
            loading: () => const SkeletonPage(
              child: CardListSkeleton(message: 'Loading your certificates'),
            ),
            error: (error, _) => ApiErrorView(
              error: error,
              onRetry: () => ref.invalidate(certificateListProvider),
            ),
            data: (certificates) => RefreshIndicator(
              onRefresh: () async {
                try {
                  await ref
                      .refresh(certificateListProvider.future)
                      .then<void>((_) {});
                } catch (_) {
                  // The provider renders the refresh failure with a retry action.
                }
              },
              child: ListView.builder(
                physics: const AlwaysScrollableScrollPhysics(),
                padding: const EdgeInsets.all(16),
                itemCount: certificates.isEmpty ? 2 : certificates.length + 1,
                itemBuilder: (context, index) {
                  if (index == 0) {
                    return Padding(
                      padding: const EdgeInsets.only(bottom: 24),
                      child: CinematicHero(
                        eyebrow: 'Your achievements',
                        title: context.tr('Learning worth celebrating.'),
                        subtitle: context.tr(
                          'Open a completed assignment in Learning to check certificate availability.',
                        ),
                        icon: Icons.workspace_premium_outlined,
                        child: TextButton(
                          onPressed: () => context.go('/learning'),
                          child: const LocalizedText('Open Learning'),
                        ),
                      ),
                    );
                  }
                  if (certificates.isEmpty) {
                    return const EmptyView(
                      message: 'No certificates earned yet. Complete your assigned training to earn a certificate.',
                      icon: Icons.workspace_premium_outlined,
                    );
                  }
                  final certificate = certificates[index - 1];
                  return Padding(
                    padding: const EdgeInsets.only(bottom: 16),
                    child: LearningCard(
                      title: certificate.trainingTitle,
                      subtitle: certificate.certificateNumber,
                      status: certificate.isRevoked ? 'Revoked' : 'Issued',
                      badgeStatus: certificate.isRevoked
                          ? BadgeStatus.error
                          : BadgeStatus.success,
                      icon: certificate.isRevoked
                          ? Icons.block
                          : Icons.workspace_premium_outlined,
                      footer: Text(
                        context.tr('Issued {date}', {
                          'date': localDateLabel(
                            certificate.issuedAt,
                            context: context,
                          ),
                        }),
                      ),
                      onTap: () => context.push(
                        '/profile/certificates/${certificate.id}',
                      ),
                    ),
                  );
                },
              ),
            ),
          ),
    );
  }
}
