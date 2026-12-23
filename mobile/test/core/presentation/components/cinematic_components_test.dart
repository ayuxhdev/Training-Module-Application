import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:training_app/core/presentation/components/cinematic_components.dart';
import 'package:training_app/core/presentation/components/status_badge.dart';
import 'package:training_app/core/theme/app_theme.dart';

void main() {
  testWidgets(
    'confirmed progress interpolates once and reduced motion settles immediately',
    (tester) async {
      Widget page(int completed, bool reduce) => MaterialApp(
        home: MediaQuery(
          data: MediaQueryData(disableAnimations: reduce),
          child: LearningProgress(
            completed: completed,
            total: 4,
            label: '$completed of 4 confirmed',
          ),
        ),
      );
      double amount() => tester
          .widget<LinearProgressIndicator>(find.byType(LinearProgressIndicator))
          .value!;
      await tester.pumpWidget(page(1, false));
      expect(amount(), .25);
      await tester.pumpWidget(page(3, false));
      await tester.pump(const Duration(milliseconds: 120));
      expect(amount(), greaterThan(.25));
      expect(amount(), lessThan(.75));
      await tester.pumpWidget(page(3, true));
      expect(amount(), .75);
      expect(find.byType(TweenAnimationBuilder<double>), findsNothing);
      await tester.pump();
      expect(tester.binding.transientCallbackCount, 0);
      await tester.pumpWidget(page(3, false));
      expect(amount(), .75);
      await tester.pumpAndSettle();
      expect(tester.binding.transientCallbackCount, 0);
    },
  );

  testWidgets(
    'learning card supports keyboard activation and button semantics',
    (tester) async {
      var activated = 0;
      final semantics = tester.ensureSemantics();
      try {
        await tester.pumpWidget(
          MaterialApp(
            theme: AppTheme.darkTheme,
            home: Scaffold(
              body: LearningCard(
                title: 'Safe handling',
                subtitle: 'Version 3',
                status: 'IN_PROGRESS',
                badgeStatus: BadgeStatus.info,
                onTap: () => activated++,
              ),
            ),
          ),
        );
        await tester.sendKeyEvent(LogicalKeyboardKey.tab);
        await tester.pump();
        await tester.sendKeyEvent(LogicalKeyboardKey.enter);
        await tester.pumpAndSettle();
        expect(activated, 1);
        expect(find.text('IN PROGRESS'), findsOneWidget);
        expect(
          tester.getSemantics(find.byType(InkWell)),
          matchesSemantics(
            label: 'Safe handling\nVersion 3\nIN PROGRESS',
            isButton: true,
            hasEnabledState: true,
            isEnabled: true,
            isFocusable: true,
            isFocused: true,
            hasTapAction: true,
            hasFocusAction: true,
          ),
        );
      } finally {
        semantics.dispose();
      }
    },
  );

  testWidgets('locked learning card is non-interactive with disabled semantics', (
    tester,
  ) async {
    final semantics = tester.ensureSemantics();
    try {
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.darkTheme,
          home: const Scaffold(
            body: LearningCard(
              title: 'Module 2',
              subtitle: 'Complete the required lessons in earlier modules.',
              status: 'Locked',
              badgeStatus: BadgeStatus.warning,
              onTap: null,
            ),
          ),
        ),
      );
      expect(find.byIcon(Icons.lock_outline), findsOneWidget);
      expect(find.byIcon(Icons.arrow_outward_rounded), findsNothing);
      await tester.sendKeyEvent(LogicalKeyboardKey.tab);
      await tester.pump();
      expect(
        tester.getSemantics(find.byType(InkWell)),
        matchesSemantics(
          label:
              'Module 2\nComplete the required lessons in earlier modules.\nLOCKED',
          hasEnabledState: true,
          isEnabled: false,
        ),
      );
    } finally {
      semantics.dispose();
    }
  });

  testWidgets('reduced motion renders entrance immediately without a tween', (
    tester,
  ) async {
    await tester.pumpWidget(
      MaterialApp(
        home: MediaQuery(
          data: const MediaQueryData(disableAnimations: true),
          child: const CinematicEntrance(child: Text('Ready')),
        ),
      ),
    );
    expect(find.text('Ready'), findsOneWidget);
    expect(find.byType(TweenAnimationBuilder<double>), findsNothing);
    expect(tester.binding.transientCallbackCount, 0);
  });

  testWidgets('entrance settles once and does not animate continuously', (
    tester,
  ) async {
    await tester.pumpWidget(
      const MaterialApp(home: CinematicEntrance(child: Text('Ready'))),
    );
    await tester.pump(const Duration(milliseconds: 300));
    expect(tester.widget<Opacity>(find.byType(Opacity).last).opacity, 1);
    expect(tester.binding.transientCallbackCount, 0);
  });

  testWidgets(
    'progress displays backend counts and updates to confirmed value',
    (tester) async {
      Widget progress(int completed) => MaterialApp(
        theme: AppTheme.lightTheme,
        home: Scaffold(
          body: LearningProgress(
            completed: completed,
            total: 4,
            label: '$completed of 4 confirmed',
          ),
        ),
      );
      await tester.pumpWidget(progress(1));
      expect(
        tester
            .widget<LinearProgressIndicator>(
              find.byType(LinearProgressIndicator),
            )
            .value,
        .25,
      );
      await tester.pumpWidget(progress(2));
      await tester.pumpAndSettle();
      expect(
        tester
            .widget<LinearProgressIndicator>(
              find.byType(LinearProgressIndicator),
            )
            .value,
        .5,
      );
      expect(find.text('2 of 4 confirmed'), findsOneWidget);
      await tester.pumpWidget(
        const MaterialApp(
          home: LearningProgress(completed: 0, total: 0, label: 'No lessons'),
        ),
      );
      await tester.pumpAndSettle();
      expect(
        tester
            .widget<LinearProgressIndicator>(
              find.byType(LinearProgressIndicator),
            )
            .value,
        0,
      );
    },
  );
}
