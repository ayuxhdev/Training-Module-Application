import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/localization/hindi_strings.dart';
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
        language.text('Page {page} of {total} · {count} total', {
          'page': '{total}',
          'total': 3,
          'count': 28,
        }),
        'पृष्ठ {total} / 3 · कुल 28',
      );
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

  test('Hindi catalog entries are non-empty and preserve placeholders', () {
    final placeholderRe = RegExp(r'\{[A-Za-z0-9_]+\}');
    expect(hindiStrings, isNotEmpty);
    for (final entry in hindiStrings.entries) {
      expect(
        entry.value.trim(),
        isNotEmpty,
        reason: 'Empty value for ${entry.key}',
      );
      final expected =
          placeholderRe.allMatches(entry.key).map((m) => m.group(0)!).toList()
            ..sort();
      final actual =
          placeholderRe.allMatches(entry.value).map((m) => m.group(0)!).toList()
            ..sort();
      expect(actual, expected, reason: 'Placeholder mismatch for ${entry.key}');
    }
  });

  test('F16.12 management, authoring, validation, and recovery copy translate cleanly', () {
    const language = AppLocalizations(Locale('hi'));
    expect(language.text('Course code *'), 'पाठ्यक्रम कोड *');
    expect(language.text('Module Title *'), 'मॉड्यूल शीर्षक *');
    expect(language.text('Lesson Title *'), 'पाठ शीर्षक *');
    expect(language.text('Revocation reason *'), 'रद्द करने का कारण *');
    expect(
      language.text('Training "{title}" assigned to {name}.', {
        'title': 'Safety 101',
        'name': 'Asha',
      }),
      'प्रशिक्षण "Safety 101" Asha को असाइन किया गया।',
    );
    expect(
      language.text('Uploading video... {percent}%', {'percent': 45}),
      'वीडियो अपलोड हो रहा है... 45%',
    );
    expect(
      language.text('Page {page} of {total} · {count} total', {
        'page': 2,
        'total': 5,
        'count': 42,
      }),
      'पृष्ठ 2 / 5 · कुल 42',
    );
  });

  testWidgets(
    'Narrow screen Hindi filter chips, input, and pagination wrap without overflow',
    (tester) async {
      await tester.binding.setSurfaceSize(const Size(320, 640));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      await tester.pumpWidget(
        MaterialApp(
          locale: const Locale('hi'),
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
                    .copyWith(textScaler: const TextScaler.linear(1.5)),
                child: ListView(
                  padding: const EdgeInsets.all(12),
                  children: [
                    TextFormField(
                      decoration: InputDecoration(
                        labelText: context.tr('Course code *'),
                        hintText: context.tr('e.g. TR-FORK-001'),
                        helperText: context.tr(
                          'Unique identifier, up to 40 characters.',
                        ),
                      ),
                    ),
                    const SizedBox(height: 8),
                    Wrap(
                      spacing: 8,
                      runSpacing: 8,
                      children: [
                        FilterChip(
                          label: const LocalizedText('All'),
                          selected: true,
                          onSelected: (_) {},
                        ),
                        FilterChip(
                          label: const LocalizedText('Active only'),
                          selected: false,
                          onSelected: (_) {},
                        ),
                        FilterChip(
                          label: const LocalizedText('Inactive only'),
                          selected: false,
                          onSelected: (_) {},
                        ),
                      ],
                    ),
                    const SizedBox(height: 8),
                    Wrap(
                      spacing: 8,
                      runSpacing: 8,
                      alignment: WrapAlignment.spaceBetween,
                      children: [
                        Text(
                          context.tr('Page {page} of {total} · {count} total', {
                            'page': '1',
                            'total': '3',
                            'count': '28',
                          }),
                        ),
                        OutlinedButton(
                          onPressed: () {},
                          child: const LocalizedText('Next'),
                        ),
                      ],
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      );
      expect(find.text('पाठ्यक्रम कोड *'), findsOneWidget);
      expect(find.text('केवल सक्रिय'), findsOneWidget);
      expect(find.text('पृष्ठ 1 / 3 · कुल 28'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );
}
