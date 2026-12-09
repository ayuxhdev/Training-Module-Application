import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/features/development/data/development_repository.dart';
import 'package:training_app/features/development/presentation/development_formatting.dart';

void main() {
  test(
    'calendar query preserves ISO boundaries without changing local date',
    () {
      final query = developmentQuery(
        'calendar',
        start: developmentIsoDate(DateTime(2026, 12)),
        end: developmentIsoDate(DateTime(2026, 12, 31)),
      );
      expect(query.start, '2026-12-01');
      expect(query.end, '2026-12-31');
    },
  );

  testWidgets('Hindi distinguishes missing evidence and a proficiency gap', (
    tester,
  ) async {
    await tester.pumpWidget(
      MaterialApp(
        locale: const Locale('hi'),
        supportedLocales: AppLocalizations.supportedLocales,
        localizationsDelegates: const [
          AppLocalizations.delegate,
          ...GlobalMaterialLocalizations.delegates,
        ],
        home: Builder(
          builder: (context) => Column(
            children: [
              Text(developmentStatus(context, 'NO_EVIDENCE')),
              Text(developmentStatus(context, 'GAP')),
            ],
          ),
        ),
      ),
    );
    expect(find.text('मूल्यांकन का प्रमाण नहीं है'), findsOneWidget);
    expect(find.text('लक्ष्य से कम'), findsOneWidget);
  });
}
