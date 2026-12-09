import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/core/localization/language_controller.dart';
import 'package:training_app/core/presentation/components/secondary_button.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/core/theme/app_theme.dart';
import 'package:training_app/features/auth/domain/models/authenticated_identity.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/domain/models/employee.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/profile/presentation/screens/profile_screen.dart';
import 'package:training_app/features/profile/presentation/screens/password_change_screen.dart';

class AuthControllerMock extends AuthController {
  final Future<Employee> Function()? onRefresh;
  int logoutCalls = 0;
  AuthControllerMock({this.onRefresh});

  @override
  Future<void> refreshProfile() async {
    final refresh = onRefresh;
    if (refresh == null) {
      throw StateError('refreshProfile called without an onRefresh callback.');
    }
    state = AuthAuthenticated(await refresh());
  }

  @override
  Future<void> logout() async {
    logoutCalls++;
    state = AuthUnauthenticated();
  }

  @override
  AuthState build() {
    return AuthAuthenticated(
      Employee(
        username: 'jdoe',
        employeeCode: 'EMP123',
        displayName: 'John Doe',
        department: 'Engineering',
        jobRole: 'Developer',
        isActive: true,
      ),
    );
  }
}

class ProfileIdentityAuthController extends AuthController {
  final AuthenticatedIdentity _identity;
  ProfileIdentityAuthController(this._identity);

  @override
  AuthState build() => AuthAuthenticated.identity(_identity);
}

class _TestLanguageController extends LanguageController {
  @override
  LanguageState build() => const LanguageState();
}

void main() {
  for (final brightness in Brightness.values) {
    for (final scenario in [
      (width: 390.0, scale: 1.0, columns: 2),
      (width: 280.0, scale: 1.0, columns: 1),
      (width: 390.0, scale: 2.0, columns: 1),
    ]) {
      testWidgets(
        'account details ${scenario.width}px ${scenario.scale}x $brightness',
        (tester) async {
          tester.view.physicalSize = Size(scenario.width, 1600);
          tester.view.devicePixelRatio = 1;
          addTearDown(tester.view.resetPhysicalSize);
          addTearDown(tester.view.resetDevicePixelRatio);
          final semantics = tester.ensureSemantics();
          try {
            await tester.pumpWidget(
              ProviderScope(
                overrides: [
                  authControllerProvider.overrideWith(
                    () => AuthControllerMock(),
                  ),
                  languageControllerProvider.overrideWith(
                    _TestLanguageController.new,
                  ),
                ],
                child: MaterialApp(
                  theme: brightness == Brightness.dark
                      ? AppTheme.darkTheme
                      : AppTheme.lightTheme,
                  builder: (context, child) => MediaQuery(
                    data: MediaQuery.of(
                      context,
                    ).copyWith(textScaler: TextScaler.linear(scenario.scale)),
                    child: child!,
                  ),
                  home: const ProfileScreen(),
                ),
              ),
            );
            await tester.pumpAndSettle();
            final labels = [
              'Username',
              'Employee Code',
              'Department',
              'Job Role',
            ];
            final values = ['jdoe', 'EMP123', 'Engineering', 'Developer'];
            final positions = labels
                .map((label) => tester.getTopLeft(find.text(label)))
                .toList();
            for (var index = 0; index < labels.length; index++) {
              expect(
                find.bySemanticsLabel('${labels[index]}: ${values[index]}'),
                findsOneWidget,
              );
              final sortKey =
                  tester
                          .getSemantics(
                            find.bySemanticsLabel(
                              '${labels[index]}: ${values[index]}',
                            ),
                          )
                          .sortKey
                      as OrdinalSortKey;
              expect(sortKey.order, index.toDouble());
              expect(
                tester.getTopLeft(find.text(values[index])).dx,
                positions[index].dx,
              );
              final text = tester.widget<Text>(find.text(labels[index]));
              expect(text.textAlign, isNot(TextAlign.center));
            }
            if (scenario.columns == 2) {
              expect(positions[0].dy, positions[1].dy);
              expect(positions[2].dy, positions[3].dy);
              expect(positions[0].dx, lessThan(positions[1].dx));
              expect(positions[2].dy, greaterThan(positions[0].dy));
            } else {
              for (var index = 1; index < positions.length; index++) {
                expect(positions[index].dx, positions[0].dx);
                expect(
                  positions[index].dy,
                  greaterThan(positions[index - 1].dy),
                );
              }
            }
            expect(tester.takeException(), isNull);
          } finally {
            semantics.dispose();
          }
        },
      );
    }
  }

  Future<void> pumpProfile(WidgetTester tester, AuthControllerMock auth) async {
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          authControllerProvider.overrideWith(() => auth),
          languageControllerProvider.overrideWith(_TestLanguageController.new),
        ],
        child: const MaterialApp(home: ProfileScreen()),
      ),
    );
    await tester.pumpAndSettle();
  }

  testWidgets('certificate action still opens the existing profile route', (
    tester,
  ) async {
    final router = GoRouter(
      routes: [
        GoRoute(path: '/', builder: (_, state) => const ProfileScreen()),
        GoRoute(
          path: '/profile/certificates',
          builder: (_, state) =>
              const Scaffold(body: Text('Certificate destination')),
        ),
      ],
    );
    addTearDown(router.dispose);
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          authControllerProvider.overrideWith(() => AuthControllerMock()),
          languageControllerProvider.overrideWith(_TestLanguageController.new),
        ],
        child: MaterialApp.router(routerConfig: router),
      ),
    );
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(find.text('My Certificates'), 150);
    await tester.ensureVisible(find.text('My Certificates'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('My Certificates'));
    await tester.pumpAndSettle();
    expect(find.text('Certificate destination'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('password action opens the authenticated password form', (
    tester,
  ) async {
    final router = GoRouter(
      routes: [
        GoRoute(path: '/', builder: (_, _) => const ProfileScreen()),
        GoRoute(
          path: '/profile/password-change',
          builder: (_, _) => const PasswordChangeScreen(),
        ),
      ],
    );
    addTearDown(router.dispose);
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          authControllerProvider.overrideWith(() => AuthControllerMock()),
          languageControllerProvider.overrideWith(_TestLanguageController.new),
        ],
        child: MaterialApp.router(routerConfig: router),
      ),
    );
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(find.text('Change password'), 150);
    await tester.tap(find.text('Change password'));
    await tester.pumpAndSettle();
    expect(router.state.uri.path, '/profile/password-change');
    expect(find.byType(PasswordChangeScreen), findsOneWidget);
    expect(find.byType(TextFormField), findsNWidgets(3));
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'management-only profile keeps username without inventing employee details',
    (tester) async {
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            authControllerProvider.overrideWith(
              () => ProfileIdentityAuthController(
                AuthenticatedIdentity(
                  username: 'admin',
                  displayName: 'Administrator',
                ),
              ),
            ),
            languageControllerProvider.overrideWith(
              _TestLanguageController.new,
            ),
          ],
          child: MaterialApp(
            theme: AppTheme.lightTheme,
            home: const ProfileScreen(),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('admin'), findsOneWidget);
      expect(find.text('Username'), findsOneWidget);
      for (final label in [
        'Employee Code',
        'Department',
        'Job Role',
        'My Certificates',
      ]) {
        expect(find.text(label), findsNothing);
      }
      expect(find.byTooltip('Appearance'), findsOneWidget);
      await tester.scrollUntilVisible(find.text('Logout'), 150);
      await tester.pumpAndSettle();
      expect(find.text('Logout'), findsOneWidget);
    },
  );

  testWidgets('refresh keeps profile visible and displays updated data', (
    tester,
  ) async {
    final response = Completer<Employee>();
    await pumpProfile(
      tester,
      AuthControllerMock(onRefresh: () => response.future),
    );
    final refresh = tester
        .widget<RefreshIndicator>(find.byType(RefreshIndicator))
        .onRefresh();
    await tester.pump();
    expect(find.text('John Doe'), findsOneWidget);
    response.complete(
      Employee(
        username: 'jdoe',
        employeeCode: 'EMP123',
        displayName: 'Updated Name',
        department: 'Operations',
        jobRole: 'Developer',
        isActive: true,
      ),
    );
    await refresh;
    await tester.pump();
    expect(find.text('Updated Name'), findsOneWidget);
    expect(find.text('Operations'), findsOneWidget);
    expect(find.text('John Doe'), findsNothing);
  });

  testWidgets('refresh failure retains information and shows readable error', (
    tester,
  ) async {
    await pumpProfile(
      tester,
      AuthControllerMock(
        onRefresh: () async => throw ApiError.networkFailure(),
      ),
    );
    await tester
        .widget<RefreshIndicator>(find.byType(RefreshIndicator))
        .onRefresh();
    await tester.pump();
    expect(find.text('John Doe'), findsOneWidget);
    expect(find.text(ApiError.networkFailure().message), findsOneWidget);
    expect(find.byType(SnackBar), findsOneWidget);
  });

  testWidgets('logout hides employee information immediately', (tester) async {
    final auth = AuthControllerMock();
    await pumpProfile(tester, auth);
    await tester.scrollUntilVisible(find.text('Logout'), 150);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Logout'));
    await tester.pump();
    expect(auth.logoutCalls, 1);
    expect(find.text('John Doe'), findsNothing);
    expect(find.text('EMP123'), findsNothing);
  });

  testWidgets('ProfileScreen displays authenticated employee data', (
    tester,
  ) async {
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          authControllerProvider.overrideWith(() => AuthControllerMock()),
          languageControllerProvider.overrideWith(_TestLanguageController.new),
        ],
        child: const MaterialApp(home: ProfileScreen()),
      ),
    );

    await tester.pumpAndSettle();

    expect(find.text('Profile'), findsOneWidget);
    expect(find.text('John Doe'), findsOneWidget);
    expect(find.text('EMP123'), findsOneWidget);
    expect(find.text('Engineering'), findsOneWidget);
    expect(find.text('Developer'), findsOneWidget);
    expect(find.text('jdoe'), findsOneWidget);
    expect(find.text('ACTIVE'), findsOneWidget);
    expect(find.text('System Default'), findsNothing);
    await tester.tap(find.byTooltip('Appearance'));
    await tester.pumpAndSettle();
    expect(find.byType(BottomSheet), findsOneWidget);
    expect(find.text('System Default'), findsOneWidget);
    await tester.tap(find.byTooltip('Close appearance'));
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(find.text('My Certificates'), 150);
    await tester.pumpAndSettle();
    expect(find.text('My Certificates'), findsOneWidget);
    await tester.scrollUntilVisible(find.text('Logout'), 150);
    await tester.pumpAndSettle();
    expect(find.byType(SecondaryButton), findsOneWidget);
  });

  testWidgets(
    'Profile navigation cards maintain consistent 16px separation from each other and logout button',
    (tester) async {
      final employee = Employee(
        username: 'lead',
        employeeCode: 'EMP999',
        displayName: 'Lead Employee',
        department: 'Operations',
        jobRole: 'Specialist',
        isActive: true,
      );
      final identity = AuthenticatedIdentity(
        username: 'lead',
        displayName: 'Lead Employee',
        employee: employee,
        capabilities: {
          'personal_learning',
          'organization.view_department',
          'organization.view_jobrole',
        },
      );

      tester.view.physicalSize = const Size(800, 1200);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);

      for (final theme in [AppTheme.lightTheme, AppTheme.darkTheme]) {
        await tester.pumpWidget(
          ProviderScope(
            overrides: [
              authControllerProvider.overrideWith(
                () => ProfileIdentityAuthController(identity),
              ),
              languageControllerProvider.overrideWith(
                _TestLanguageController.new,
              ),
            ],
            child: MaterialApp(theme: theme, home: const ProfileScreen()),
          ),
        );
        await tester.pumpAndSettle();

        final certsFinder = find.ancestor(
          of: find.widgetWithText(ListTile, 'My Certificates'),
          matching: find.byType(Card),
        );
        final deptFinder = find.ancestor(
          of: find.widgetWithText(ListTile, 'Departments'),
          matching: find.byType(Card),
        );
        final jobFinder = find.ancestor(
          of: find.widgetWithText(ListTile, 'Job roles'),
          matching: find.byType(Card),
        );
        final passwordFinder = find.ancestor(
          of: find.widgetWithText(ListTile, 'Change password'),
          matching: find.byType(Card),
        );
        final logoutFinder = find.widgetWithText(SecondaryButton, 'Logout');

        expect(certsFinder, findsOneWidget);
        expect(deptFinder, findsOneWidget);
        expect(jobFinder, findsOneWidget);
        expect(passwordFinder, findsOneWidget);
        expect(logoutFinder, findsOneWidget);

        final certsRect = tester.getRect(certsFinder);
        final deptRect = tester.getRect(deptFinder);
        final jobRect = tester.getRect(jobFinder);
        final passwordRect = tester.getRect(passwordFinder);
        final logoutRect = tester.getRect(logoutFinder);

        expect(deptRect.top - certsRect.bottom, AppSpacing.md);
        expect(jobRect.top - deptRect.bottom, AppSpacing.md);
        expect(passwordRect.top - jobRect.bottom, AppSpacing.md);
        expect(logoutRect.top - passwordRect.bottom, AppSpacing.md);
      }
    },
  );
}
