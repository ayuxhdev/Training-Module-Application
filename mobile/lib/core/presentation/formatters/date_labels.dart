import 'package:flutter/material.dart';

/// Calendar date in the device timezone, including when the server sends UTC.
String localDateLabel(DateTime value, {BuildContext? context}) =>
    _date(value.toLocal(), context);

/// Calendar date of an assignment deadline in the API representation.
/// Dart parses offset-bearing timestamps as UTC, matching Django's timezone.
/// Legacy date-only fields retain their calendar date without conversion.
String assignmentDeadlineLabel(DateTime value, {BuildContext? context}) =>
    _date(value, context);

String _date(DateTime value, BuildContext? context) {
  if (context != null && Localizations.localeOf(context).languageCode == 'hi') {
    return MaterialLocalizations.of(context).formatMediumDate(value);
  }
  return _calendarDateLabel(value);
}

String _calendarDateLabel(DateTime date) =>
    '${date.year}-${date.month.toString().padLeft(2, '0')}-${date.day.toString().padLeft(2, '0')}';
