import 'package:flutter/material.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/presentation/components/error_view.dart';

Widget developmentLoading() => const Center(child: CircularProgressIndicator());

Widget developmentError(
  BuildContext context,
  Object error, {
  VoidCallback? onRetry,
}) {
  return ErrorView(
    message: developmentErrorMessage(
      context,
      error,
      fallback: 'Could not load development information.',
    ),
    onRetry: onRetry,
    retryLabel: context.tr('Retry'),
  );
}

String developmentErrorMessage(
  BuildContext context,
  Object error, {
  required String fallback,
}) {
  if (error is! ApiError) return context.tr(fallback);
  if (error.statusCode == 400 && error.details is Map) {
    final details = (error.details as Map).values.expand((row) {
      if (row is List) return row.whereType<String>();
      if (row is String) return [row];
      return const <String>[];
    });
    if (details.isNotEmpty) {
      return details.take(3).map((text) => context.tr(text)).join(' ');
    }
  }
  return context.tr(error.message);
}

bool isInvalidDevelopmentPageError(Object error, int page) {
  if (page <= 1 || error is! ApiError || error.statusCode != 404) {
    return false;
  }
  return error.code == 'invalid_page' ||
      error.message.toLowerCase().contains('invalid page');
}

String developmentText(Object? value) => value is String ? value : '';

String developmentIsoDate(DateTime day) =>
    '${day.year.toString().padLeft(4, '0')}-${day.month.toString().padLeft(2, '0')}-${day.day.toString().padLeft(2, '0')}';

String developmentDate(BuildContext context, Object? raw) {
  if (raw is! String) return '';
  final date = DateTime.tryParse(raw);
  if (date == null) return '';
  final localizations = MaterialLocalizations.of(context);
  if (raw.length == 10) return localizations.formatMediumDate(date);
  final local = date.toLocal();
  return '${localizations.formatMediumDate(local)} · ${localizations.formatTimeOfDay(TimeOfDay.fromDateTime(local))}';
}

String developmentStatus(BuildContext context, Object? value) =>
    context.tr(switch (value) {
      'GAP' => 'Below target',
      'MET' => 'Target met',
      'NO_TARGET' => 'No current target',
      'NO_EVIDENCE' => 'No evaluation evidence',
      'INCOMPARABLE' => 'Rating scales cannot be compared',
      'BASELINE' => 'Before training',
      'POST' => 'After training',
      'REVIEW' => 'In review',
      'APPROVED' => 'Approved',
      'REJECTED' => 'Rejected',
      'WAITING' => 'Awaiting a training course',
      'PLANNED' => 'Planned',
      'FINALIZED' => 'Finalized',
      'NOT_ASSIGNED' => 'Not assigned',
      'SCHEDULED' => 'Scheduled',
      'session' => 'Training session',
      'deadline' => 'Deadline',
      'followup' => 'Development follow-up',
      String code => context.statusLabel(code),
      _ => '',
    });
