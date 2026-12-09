import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/presentation/components/custom_card.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/certificates/data/repositories/certificate_repository.dart';
import 'package:training_app/features/certificates/domain/models/certificate_document.dart';
import 'package:training_app/features/certificates/presentation/controllers/certificate_controller.dart';

String? _owner(AuthState? auth) =>
    auth is AuthAuthenticated ? auth.personalAccount : null;

final _assignmentCertificateProvider = FutureProvider.autoDispose
    .family<AssignmentCertificateStatus?, int>((ref, id) async {
      if (ref.watch(authControllerProvider.select(_owner)) == null) return null;
      final requests = CancelToken();
      ref.onDispose(requests.cancel);
      try {
        return await ref
            .watch(certificateRepositoryProvider)
            .assignmentCertificate(id, cancelToken: requests);
      } on ApiError catch (error) {
        if (error.statusCode == 404) return null; // Older backend.
        rethrow;
      }
    }, retry: (_, _) => null);

class AssignmentCertificatePanel extends ConsumerStatefulWidget {
  const AssignmentCertificatePanel({super.key, required this.assignmentId});
  final int assignmentId;

  @override
  ConsumerState<AssignmentCertificatePanel> createState() =>
      _AssignmentCertificatePanelState();
}

class _AssignmentCertificatePanelState
    extends ConsumerState<AssignmentCertificatePanel> {
  CancelToken? requests;

  @override
  void dispose() {
    requests?.cancel();
    super.dispose();
  }

  Future<void> claim() async {
    final owner = _owner(ref.read(authControllerProvider));
    if (owner == null || requests != null) return;
    final active = CancelToken();
    setState(() => requests = active);
    try {
      final status = await ref
          .read(certificateRepositoryProvider)
          .assignmentCertificate(
            widget.assignmentId,
            claim: true,
            cancelToken: active,
          );
      if (!mounted ||
          active.isCancelled ||
          _owner(ref.read(authControllerProvider)) != owner) {
        return;
      }
      ref.invalidate(_assignmentCertificateProvider(widget.assignmentId));
      ref.invalidate(certificateListProvider);
      if (status.certificateId case final id?) {
        context.push('/profile/certificates/$id');
      }
    } catch (_) {
      if (mounted &&
          !active.isCancelled &&
          _owner(ref.read(authControllerProvider)) == owner) {
        ref.invalidate(_assignmentCertificateProvider(widget.assignmentId));
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: LocalizedText(
              'Certificate request could not be confirmed. Check availability before trying again.',
            ),
          ),
        );
      }
    } finally {
      if (mounted && identical(requests, active)) {
        setState(() => requests = null);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final provider = _assignmentCertificateProvider(widget.assignmentId);
    ref.listen(authControllerProvider, (before, after) {
      if (_owner(before) != _owner(after)) requests?.cancel();
    });
    return ref
        .watch(provider)
        .when(
          skipLoadingOnRefresh: false,
          skipLoadingOnReload: false,
          data: (status) {
            if (status == null ||
                status.availability == CertificateAvailability.notEligible) {
              return const SizedBox.shrink();
            }
            final certificateId = status.certificateId;
            return CustomCard(
              child: switch (status.availability) {
                CertificateAvailability.pendingConfiguration => Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const LocalizedText(
                      'Certificate configuration is pending. Your training is complete.',
                    ),
                    TextButton(
                      onPressed: () => ref.invalidate(provider),
                      child: const LocalizedText(
                        'Check certificate availability',
                      ),
                    ),
                  ],
                ),
                CertificateAvailability.ready => FilledButton(
                  onPressed: requests == null ? claim : null,
                  child: const LocalizedText('Get certificate'),
                ),
                _ => OutlinedButton(
                  onPressed: certificateId == null
                      ? null
                      : () => context.push(
                          '/profile/certificates/$certificateId',
                        ),
                  child: const LocalizedText('View certificate'),
                ),
              },
            );
          },
          loading: () => const LinearProgressIndicator(),
          error: (_, _) => TextButton(
            onPressed: () => ref.invalidate(provider),
            child: const LocalizedText('Check certificate availability'),
          ),
        );
  }
}
