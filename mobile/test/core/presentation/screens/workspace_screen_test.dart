import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/presentation/components/gardens_need_logo.dart';
import 'package:training_app/core/presentation/screens/workspace_screen.dart';
import 'package:training_app/core/theme/app_theme.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/domain/models/authenticated_identity.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/development/data/development_repository.dart';

class WorkspaceTestAuthController extends AuthController {
  WorkspaceTestAuthController(this.identity);

  final AuthenticatedIdentity identity;

  @override
  AuthState build() => AuthAuthenticated.identity(identity);

  void switchAccount(AuthenticatedIdentity next) {
    state = AuthAuthenticated.identity(next);
  }
}

void main() {
  AuthenticatedIdentity account(Set<String> capabilities) =>
      AuthenticatedIdentity(
        username: 'synthetic',
        displayName: 'Synthetic user',
        capabilities: capabilities,
      );

  testWidgets(
    'mixed capabilities show scoped groups and a single report entry',
    (tester) async {
      await tester.binding.setSurfaceSize(const Size(620, 1250));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      final auth = WorkspaceTestAuthController(
        account({
          'management_workspace',
          'team_workspace',
          'hr_operational_dashboard',
          'organization.view_employee',
          'certifications.view_certificate',
        }),
      );
      final router = GoRouter(
        initialLocation: '/workspace',
        routes: [
          GoRoute(
            path: '/workspace',
            builder: (_, _) => const WorkspaceScreen(),
          ),
          GoRoute(
            path: '/workspace/reports/assignments',
            builder: (_, _) => Scaffold(
              appBar: AppBar(title: const Text('Scoped assignment report')),
            ),
          ),
        ],
      );
      addTearDown(router.dispose);
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            authControllerProvider.overrideWith(() => auth),
            developmentDataProvider(developmentQuery('capabilities'))
                .overrideWith((ref) async => {'may_evaluate_practical': false}),
          ],
          child: MaterialApp.router(routerConfig: router),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('HR dashboard'), findsOneWidget);
      expect(find.text('Employee directory'), findsOneWidget);
      expect(find.text('Certificates'), findsOneWidget);
      expect(find.text('Training calendar'), findsOneWidget);
      expect(find.text('Practical evaluations'), findsNothing);
      expect(find.text('Assignment reports'), findsOneWidget);
      expect(find.text('Team Assignments'), findsNothing);
      await tester.tap(find.text('Assignment reports'));
      await tester.pumpAndSettle();
      expect(find.text('Scoped assignment report'), findsOneWidget);
      router.pop();
      await tester.pumpAndSettle();
      expect(find.text('Assignment reports'), findsOneWidget);

      auth.switchAccount(account({'company_aggregate_dashboard'}));
      await tester.pumpAndSettle();
      expect(find.text('Executive dashboard'), findsOneWidget);
      expect(find.text('Assignment reports'), findsNothing);
      expect(find.text('Employee directory'), findsNothing);
      expect(find.text('Training calendar'), findsNothing);
    },
  );

  testWidgets('practical shortcut requires the server workflow capability', (
    tester,
  ) async {
    await tester.binding.setSurfaceSize(const Size(540, 1100));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          authControllerProvider.overrideWith(
            () => WorkspaceTestAuthController(account({'team_workspace'})),
          ),
          developmentDataProvider(developmentQuery('capabilities'))
              .overrideWith((ref) async => {'may_evaluate_practical': true}),
        ],
        child: const MaterialApp(home: WorkspaceScreen()),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('Practical evaluations'), findsOneWidget);
  });

  testWidgets('narrow Hindi workspace retains the brand and dark appearance', (
    tester,
  ) async {
    await tester.binding.setSurfaceSize(const Size(320, 640));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          authControllerProvider.overrideWith(
            () => WorkspaceTestAuthController(
              account({'company_aggregate_dashboard'}),
            ),
          ),
        ],
        child: MaterialApp(
          theme: AppTheme.darkTheme,
          supportedLocales: AppLocalizations.supportedLocales,
          localizationsDelegates: const [
            AppLocalizations.delegate,
            GlobalMaterialLocalizations.delegate,
            GlobalWidgetsLocalizations.delegate,
            GlobalCupertinoLocalizations.delegate,
          ],
          locale: const Locale('hi'),
          home: const MediaQuery(
            data: MediaQueryData(textScaler: TextScaler.linear(1.6)),
            child: WorkspaceScreen(),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    final hindi = const AppLocalizations(Locale('hi'));
    final executive = hindi.text('Executive dashboard');
    expect(executive, isNot('Executive dashboard'));
    expect(find.text(executive), findsOneWidget);
    expect(find.byType(GardensNeedHeaderMark), findsOneWidget);
    expect(
      Theme.of(tester.element(find.byType(WorkspaceScreen))).brightness,
      Brightness.dark,
    );
    expect(tester.takeException(), isNull);
  });
}
