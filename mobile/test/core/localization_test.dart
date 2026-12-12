import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/presentation/components/status_badge.dart';

void main() {
  test('My Learning and assignment default guidance are localized', () {
    for (final message in [
      'My Learning',
      'Latest versions appear first for each course.',
    ]) {
      expect(
        const AppLocalizations(Locale('hi')).text(message),
        isNot(message),
      );
      expect(const AppLocalizations(Locale('en')).text(message), message);
    }
  });
  test(
    'Hindi chrome translates placeholders and safely falls back to English',
    () {
      const language = AppLocalizations(Locale('hi'));
      expect(language.text('Attempt {number}', {'number': 2}), 'प्रयास 2');
      expect(language.text('Untranslated detail'), 'Untranslated detail');
      expect(
        language.text('Training title: {title}', {'title': 'Machine Safety'}),
        'Training title: Machine Safety',
      );
    },
  );

  test('Hindi employee forms localize labels and validation without translating data', () {
    const language = AppLocalizations(Locale('hi'));
    expect(language.text('Display name'), 'प्रदर्शित नाम');
    expect(
      language.text('Reporting manager (optional)'),
      'रिपोर्टिंग प्रबंधक (वैकल्पिक)',
    );
    expect(
      language.text('{name} (inactive)', {'name': 'Finance'}),
      'Finance (निष्क्रिय)',
    );
    expect(
      language.text(
        'Your account or permissions changed. Reopen this employee to continue.',
      ),
      'आपका खाता या अनुमतियाँ बदल गई हैं। जारी रखने के लिए कर्मचारी विवरण फिर खोलें।',
    );
    expect(
      language.text(
        'The current join date is unavailable. Refresh and try again.',
      ),
      'वर्तमान कार्यग्रहण तिथि उपलब्ध नहीं है। रीफ़्रेश करके फिर प्रयास करें।',
    );
  });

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
