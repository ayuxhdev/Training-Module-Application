import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import 'hindi_strings.dart';

/// English strings are the fallback for application copy. Authored learning
/// content is selected and approved by the server, outside this catalog.
class AppLocalizations {
  const AppLocalizations(this.locale);

  static const supportedLocales = [Locale('en'), Locale('hi')];
  static const delegate = _AppLocalizationsDelegate();
  static final _placeholder = RegExp(r'\{([A-Za-z0-9_]+)\}');

  final Locale locale;

  static AppLocalizations of(BuildContext context) =>
      Localizations.of<AppLocalizations>(context, AppLocalizations) ??
      const AppLocalizations(Locale('en'));

  String text(String message, [Map<String, Object> values = const {}]) {
    final translated = locale.languageCode == 'hi'
        ? hindiStrings[message] ?? message
        : message;
    if (values.isEmpty) return translated;
    return translated.replaceAllMapped(
      _placeholder,
      (match) => values[match[1]]?.toString() ?? match[0]!,
    );
  }
}

class _AppLocalizationsDelegate
    extends LocalizationsDelegate<AppLocalizations> {
  const _AppLocalizationsDelegate();

  @override
  bool isSupported(Locale locale) => AppLocalizations.supportedLocales.any(
    (supported) => supported.languageCode == locale.languageCode,
  );

  @override
  Future<AppLocalizations> load(Locale locale) =>
      SynchronousFuture(AppLocalizations(locale));

  @override
  bool shouldReload(_AppLocalizationsDelegate old) => false;
}

extension LocalizedContext on BuildContext {
  String tr(String message, [Map<String, Object> values = const {}]) =>
      AppLocalizations.of(this).text(message, values);

  String number(int value) =>
      MaterialLocalizations.of(this).formatDecimal(value);

  String statusLabel(String value) =>
      switch (value.toUpperCase().replaceAll(' ', '_')) {
        'ASSIGNED' => tr('Assigned'),
        'IN_PROGRESS' => tr('In progress'),
        'COMPLETED' => tr('Completed'),
        'CANCELLED' => tr('Cancelled'),
        'OVERDUE' => tr('Overdue'),
        'PENDING_REVIEW' => tr('Pending evaluation'),
        'EDUCATION' => tr('Education'),
        'PROFESSIONAL' => tr('Professional qualification'),
        'FINALIZED' => tr('Finalized'),
        'SUBMITTED' => tr('Submitted'),
        'EXPIRED' => tr('Expired'),
        'ABANDONED' => tr('Abandoned'),
        'PASSED' => tr('Passed'),
        'FAILED' => tr('Failed'),
        'ACTIVE' => tr('Active'),
        'INACTIVE' => tr('Inactive'),
        'PUBLISHED' => tr('Published'),
        'DRAFT' => tr('Draft'),
        'RETIRED' => tr('Retired'),
        'ISSUED' => tr('Issued'),
        'REVOKED' => tr('Revoked'),
        'PENDING' => tr('Pending'),
        _ => tr(value),
      };
}

class LocalizedText extends StatelessWidget {
  const LocalizedText(
    this.message, {
    super.key,
    this.values = const {},
    this.style,
    this.textAlign,
    this.softWrap,
    this.overflow,
    this.maxLines,
    this.semanticsLabel,
  });

  final String message;
  final Map<String, Object> values;
  final TextStyle? style;
  final TextAlign? textAlign;
  final bool? softWrap;
  final TextOverflow? overflow;
  final int? maxLines;
  final String? semanticsLabel;

  @override
  Widget build(BuildContext context) => Text(
    context.tr(message, values),
    style: style,
    textAlign: textAlign,
    softWrap: softWrap,
    overflow: overflow,
    maxLines: maxLines,
    semanticsLabel: semanticsLabel == null ? null : context.tr(semanticsLabel!),
  );
}
