import 'package:training_app/core/theme/app_theme.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/localization/language_controller.dart';
import 'package:training_app/core/presentation/components/gardens_need_logo.dart';
import 'package:training_app/core/presentation/screens/app_shell.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/domain/models/authenticated_identity.dart';
import 'package:training_app/features/auth/domain/models/employee.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/profile/presentation/screens/profile_screen.dart';

class ShellAuthController extends AuthController {
  @override
  AuthState build() => AuthAuthenticated(
    Employee(
      username: 'learner',
      employeeCode: 'QA',
      displayName: 'Learner',
      department: 'QA',
      jobRole: 'Employee',
      isActive: true,
    ),
  );
}

class _TestLanguageController extends LanguageController {
  @override
  LanguageState build() => const LanguageState();
}

class _CheckingAccount extends AuthController {
  @override
  AuthState build() => AuthInitial();
}

class _MixedAccount extends ShellAuthController {
  @override
  AuthState build() {
    final employee = (super.build() as AuthAuthenticated).employee!;
    return AuthAuthenticated.identity(
      AuthenticatedIdentity(
        username: employee.username,
        displayName: employee.displayName,
        employee: employee,
        capabilities: {'personal_learning', 'company_aggregate_dashboard'},
      ),
    );
  }
}

void main() {
  testWidgets('account loading shows one brand mark without navigation', (
    tester,
  ) async {
    await tester.binding.setSurfaceSize(const Size(320, 240));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    await tester.pumpWidget(
      ProviderScope(
        overrides: [authControllerProvider.overrideWith(_CheckingAccount.new)],
        child: const MaterialApp(
          home: AppShell(location: '/', child: Text('Authenticated content')),
        ),
      ),
    );

    expect(find.byType(GardensNeedLogo), findsOneWidget);
    expect(find.text('Checking your account'), findsOneWidget);
    expect(find.byType(NavigationBar), findsNothing);
    expect(find.text('Authenticated content'), findsNothing);
    expect(tester.takeException(), isNull);
  });

  for (final (location, index) in [
    ('/dashboard', 0),
    ('/learning/assignments/42', 1),
    ('/development/requests/4', 2),
    ('/profile/certificates/5', 3),
    ('/notifications', 3),
  ]) {
    testWidgets('shell selects $location without a GoRouterState ancestor', (
      tester,
    ) async {
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            authControllerProvider.overrideWith(() => ShellAuthController()),
          ],
          child: MaterialApp(
            home: AppShell(location: location, child: const Text('Content')),
          ),
        ),
      );
      expect(tester.takeException(), isNull);
      expect(find.text('Content'), findsOneWidget);
      final navBar = tester.widget<NavigationBar>(find.byType(NavigationBar));
      expect(navBar.selectedIndex, index);
      expect(navBar.elevation, 0);
      expect(
        navBar.backgroundColor,
        Theme.of(tester.element(find.byType(AppShell)))
            .colorScheme
            .surfaceContainerLow,
      );
    });
  }

  testWidgets(
    'a narrow management grant keeps mixed-role nested routes on Management',
    (tester) async {
      await tester.pumpWidget(
        ProviderScope(
          overrides: [authControllerProvider.overrideWith(_MixedAccount.new)],
          child: const MaterialApp(
            home: AppShell(
              location: '/workspace/reports/departments?period=30',
              child: Text('Content'),
            ),
          ),
        ),
      );
      final bar = tester.widget<NavigationBar>(find.byType(NavigationBar));
      expect(bar.destinations, hasLength(5));
      expect(
        (bar.destinations[bar.selectedIndex] as NavigationDestination).label,
        'Management',
      );
    },
  );

  testWidgets(
    'Profile Inbox opens the existing route and Back returns to Profile',
    (tester) async {
      final router = GoRouter(
        initialLocation: '/profile',
        routes: [
          GoRoute(path: '/profile', builder: (_, _) => const ProfileScreen()),
          GoRoute(
            path: '/notifications',
            builder: (_, _) =>
                Scaffold(appBar: AppBar(title: const Text('Inbox route'))),
          ),
        ],
      );
      addTearDown(router.dispose);
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            authControllerProvider.overrideWith(ShellAuthController.new),
            languageControllerProvider.overrideWith(
              _TestLanguageController.new,
            ),
          ],
          child: MaterialApp.router(routerConfig: router),
        ),
      );
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.text('Inbox'));
      await tester.tap(find.text('Inbox'));
      await tester.pumpAndSettle();
      expect(find.text('Inbox route'), findsOneWidget);
      await tester.tap(find.byType(BackButton));
      await tester.pumpAndSettle();
      expect(find.text('Inbox'), findsOneWidget);
    },
  );

  testWidgets(
    'NavigationBar uses surfaceContainerLow background and zero elevation in both themes',
    (tester) async {
      for (final theme in [AppTheme.lightTheme, AppTheme.darkTheme]) {
        await tester.pumpWidget(
          ProviderScope(
            overrides: [
              authControllerProvider.overrideWith(() => ShellAuthController()),
            ],
            child: MaterialApp(
              theme: theme,
              home: Theme(
                data: theme,
                child: const AppShell(
                  location: '/dashboard',
                  child: Text('Content'),
                ),
              ),
            ),
          ),
        );
        final navBar = tester.widget<NavigationBar>(find.byType(NavigationBar));
        expect(navBar.backgroundColor, theme.colorScheme.surfaceContainerLow);
        expect(navBar.elevation, 0);
      }
    },
  );
}
