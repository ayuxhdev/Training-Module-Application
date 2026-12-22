import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:printing/printing.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/presentation/components/custom_card.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/certificates/data/repositories/certificate_repository.dart';
import 'package:training_app/features/certificates/domain/models/certificate_detail.dart';

class PremiumCertificateActions extends ConsumerStatefulWidget {
  const PremiumCertificateActions({super.key, required this.certificate});

  final CertificateDetail certificate;

  @override
  ConsumerState<PremiumCertificateActions> createState() =>
      _PremiumCertificateActionsState();
}

class _PremiumCertificateActionsState
    extends ConsumerState<PremiumCertificateActions> {
  String? language;
  CancelToken? request;
  String? errorMessage;

  String? get owner {
    final auth = ref.read(authControllerProvider);
    return auth is AuthAuthenticated ? auth.personalAccount : null;
  }

  @override
  void didUpdateWidget(covariant PremiumCertificateActions oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.certificate.id != widget.certificate.id ||
        widget.certificate.isRevoked ||
        !widget.certificate.pdfAvailable ||
        (language != null &&
            !widget.certificate.pdfAvailableLanguages.contains(language))) {
      request?.cancel();
      request = null;
      language = null;
      errorMessage = null;
    }
  }

  @override
  void dispose() {
    request?.cancel();
    super.dispose();
  }

  Future<void> _export(String language, {required bool share}) async {
    final certificate = widget.certificate;
    final account = owner;
    if (account == null ||
        request != null ||
        certificate.isRevoked ||
        !certificate.pdfAvailableLanguages.contains(language)) {
      return;
    }
    final active = CancelToken();
    setState(() {
      request = active;
      this.language = language;
      errorMessage = null;
    });
    bool isCurrent() =>
        mounted &&
        identical(request, active) &&
        !active.isCancelled &&
        owner == account &&
        widget.certificate.id == certificate.id &&
        !widget.certificate.isRevoked &&
        widget.certificate.pdfAvailableLanguages.contains(language);
    try {
      final bytes = await ref
          .read(certificateRepositoryProvider)
          .getOfficialPdf(certificate.id, language, cancelToken: active)
          .timeout(
            const Duration(seconds: 35),
            onTimeout: () {
              active.cancel();
              throw ApiError.timeout();
            },
          );
      if (!isCurrent()) return;
      final filename = 'certificate-${certificate.id}-$language.pdf';
      if (share) {
        await Printing.sharePdf(bytes: bytes, filename: filename);
      } else {
        await Printing.layoutPdf(
          name: filename,
          onLayout: (_) async {
            if (!isCurrent()) throw StateError('Certificate context changed.');
            return bytes;
          },
        );
      }
    } catch (_) {
      if (mounted && identical(request, active) && owner == account) {
        errorMessage = 'Certificate PDF is currently unavailable.';
      }
    } finally {
      if (mounted && identical(request, active)) setState(() => request = null);
    }
  }

  @override
  Widget build(BuildContext context) {
    final certificate = widget.certificate;
    ref.listen(authControllerProvider, (before, after) {
      final previous = before is AuthAuthenticated
          ? before.personalAccount
          : null;
      final next = after is AuthAuthenticated ? after.personalAccount : null;
      if (previous != next) request?.cancel();
    });
    final allowed = !certificate.isRevoked && certificate.pdfAvailable;
    final languages = certificate.pdfAvailableLanguages;
    final preferred = AppLocalizations.of(context).locale.languageCode;
    final current = languages.contains(language)
        ? language!
        : languages.contains(preferred)
        ? preferred
        : languages.isNotEmpty
        ? languages.first
        : 'en';
    return CustomCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          LocalizedText(
            'Official certificate PDF',
            style: Theme.of(context).textTheme.titleMedium,
          ),
          AppSpacing.gapSm,
          if (!allowed)
            const LocalizedText('Certificate PDF is currently unavailable.'),
          if (allowed) ...[
            DropdownButtonFormField<String>(
              key: ValueKey(current),
              initialValue: current,
              isExpanded: true,
              decoration: InputDecoration(labelText: context.tr('Language')),
              items: [
                for (final candidate in languages)
                  DropdownMenuItem(
                    value: candidate,
                    child: Text(candidate == 'hi' ? 'हिन्दी' : 'English'),
                  ),
              ],
              onChanged: request == null
                  ? (value) => setState(() => language = value)
                  : null,
            ),
            AppSpacing.gapSm,
            if (request != null)
              LinearProgressIndicator(
                semanticsLabel: context.tr('Preparing document...'),
              ),
            if (errorMessage != null)
              Semantics(liveRegion: true, child: LocalizedText(errorMessage!)),
            Wrap(
              spacing: AppSpacing.sm,
              runSpacing: AppSpacing.sm,
              children: [
                FilledButton.icon(
                  onPressed: request == null
                      ? () => _export(current, share: false)
                      : null,
                  icon: const Icon(Icons.print_outlined),
                  label: const LocalizedText('Print official PDF'),
                ),
                OutlinedButton.icon(
                  onPressed: request == null
                      ? () => _export(current, share: true)
                      : null,
                  icon: const Icon(Icons.share_outlined),
                  label: const LocalizedText('Share official PDF'),
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}
