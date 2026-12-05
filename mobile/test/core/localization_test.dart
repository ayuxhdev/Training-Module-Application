import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/presentation/components/status_badge.dart';

void main() {
  test(
    'Hindi chrome translates placeholders and safely falls back to English',
    () {
      const language = AppLocalizations(Locale('hi'));
      expect(language.text('Attempt {number}', {'number': 2}), 'प्रयास 2');
      expect(language.text('Untranslated detail'), 'Untranslated detail');
    },
  );

  test('Hindi notification and playback labels preserve supplied values', () {
    const language = AppLocalizations(Locale('hi'));
    expect(
      language.text('{unread} unread · {total} notifications', {
        'unread': 2,
        'total': 3,
      }),
      '2 अपठित · 3 सूचनाएँ',
    );
    expect(
      language.text('Watched coverage: {percent}%', {'percent': 57}),
      'देखा गया हिस्सा: 57%',
    );
    expect(
      language.text('Open training for {title}', {'title': 'Safety Basics'}),
      'Safety Basics का प्रशिक्षण खोलें',
    );
  });

  testWidgets('Hindi labels wrap at large font scale in both themes', (
    tester,
  ) async {
    for (final theme in [ThemeData.light(), ThemeData.dark()]) {
      await tester.pumpWidget(
        MaterialApp(
          locale: const Locale('hi'),
          theme: theme,
          supportedLocales: AppLocalizations.supportedLocales,
          localizationsDelegates: const [
            AppLocalizations.delegate,
            GlobalMaterialLocalizations.delegate,
            GlobalWidgetsLocalizations.delegate,
            GlobalCupertinoLocalizations.delegate,
          ],
          home: Scaffold(
            body: Builder(
              builder: (context) => MediaQuery(
                data: MediaQuery.of(context)
                    .copyWith(textScaler: const TextScaler.linear(2)),
                child: const SizedBox(
                  width: 240,
                  child: Column(
                    children: [
                      LocalizedText('Check certificate availability'),
                      StatusBadge(text: 'PENDING_REVIEW'),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ),
      );
      expect(find.text('प्रमाणपत्र की उपलब्धता देखें'), findsOneWidget);
      expect(find.text('मूल्यांकन लंबित'), findsOneWidget);
      expect(tester.takeException(), isNull);
    }
  });
}
