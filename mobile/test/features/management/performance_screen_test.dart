import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:mocktail/mocktail.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/router/app_router.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/data/repositories/performance_repository.dart';

import 'management_fixtures.dart';

class _Repository extends Mock implements PerformanceRepository {}

const _employee = {'id': 3, 'name': 'Sample Employee', 'code': 'GN-03'};
const _need = {
  'id': 9,
  'evaluation_id': 7,
  'employee': _employee,
  'training': {'id': 1, 'title': 'Safety'},
  'status': 'PENDING',
  'can_approve': true,
  'can_reject': true,
  'competency': {
    'name': 'Isolation',
    'expected_label': 'Independent',
    'expected_value': 4,
    'observed_label': 'Learning',
    'observed_value': 2,
    'gap': 2,
  },
};
const _evaluation = {
  'id': 7,
  'employee': _employee,
  'status': 'DRAFT',
  'period_start': '2026-01-01',
  'period_end': '2026-06-30',
  'job_role': 'Operator',
  'remarks': '',
  'evaluator': 'author',
  'reviewer': 'reviewer',
  'can_edit': true,
  'training_need_count': 0,
  'criteria': [
    {
      'id': 11,
      'name': 'Isolation',
      'description': 'Safe procedure',
      'expected_label': 'Independent',
      'expected_value': 4,
      'observed_value': null,
      'evidence': '',
      'remarks': '',
      'rating_options': [
        {'value': 2, 'label': 'Learning'},
        {'value': 4, 'label': 'Independent'},
      ],
    },
  ],
};

void main() {
  late _Repository repository;
  setUpAll(() => registerFallbackValue(CancelToken()));
  setUp(() => repository = _Repository());

  void get(String path, PerformanceJson result) => when(
    () => repository.request(
      path,
      query: any(named: 'query'),
      language: any(named: 'language'),
      cancelToken: any(named: 'cancelToken'),
    ),
  ).thenAnswer((_) async => result);

  void post(String path, PerformanceJson result) => when(
    () => repository.request(
      path,
      data: any(named: 'data'),
      language: any(named: 'language'),
      cancelToken: any(named: 'cancelToken'),
    ),
  ).thenAnswer((_) async => result);

  Future<void> launch(
    WidgetTester tester,
    String route, {
    bool allowed = true,
    String language = 'en',
  }) async {
    await tester.binding.setSurfaceSize(const Size(650, 1150));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final container = ProviderContainer(
      overrides: [
        authControllerProvider.overrideWith(
          () => ManagementTestAuth(
            managementIdentity(
              capabilities: {
                'management_workspace',
                if (allowed) 'performance_reviews',
              },
            ),
          ),
        ),
        performanceRepositoryProvider.overrideWithValue(repository),
      ],
    );
    addTearDown(container.dispose);
    final router = container.read(appRouterProvider)..go(route);
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp.router(
          routerConfig: router,
          locale: Locale(language),
          supportedLocales: AppLocalizations.supportedLocales,
          localizationsDelegates: const [
            AppLocalizations.delegate,
            ...GlobalMaterialLocalizations.delegates,
          ],
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  testWidgets(
    'Workspace opens Hindi performance history and finalized details stay read-only',
    (tester) async {
      final history = {
        ..._evaluation,
        'status': 'FINALIZED',
        'can_edit': false,
      };
      get('evaluations/', {
        'results': [history],
        'next': null,
        'can_create': false,
      });
      get('evaluations/7/', history);
      await launch(tester, '/workspace', language: 'hi');
      final entry = find.text('कार्य-प्रदर्शन समीक्षाएँ');
      await tester.ensureVisible(entry);
      await tester.tap(entry);
      await tester.pumpAndSettle();
      await tester.tap(find.text('Sample Employee · GN-03'));
      await tester.pumpAndSettle();
      expect(find.text('Isolation'), findsOneWidget);
      expect(find.text('मूल्यांकन संपादित करें'), findsNothing);
    },
  );

  testWidgets('unauthorized direct TNI route never requests a private record', (
    tester,
  ) async {
    await launch(tester, '/workspace/training-needs/7', allowed: false);
    expect(find.text('Review training need'), findsNothing);
    verifyZeroInteractions(repository);
  });

  testWidgets(
    'create uses a searchable scoped employee and sends a dated draft',
    (tester) async {
      get('evaluations/', {'results': [], 'next': null, 'can_create': true});
      get('subjects/', {
        'results': [_employee],
        'next': null,
      });
      get('evaluations/7/', _evaluation);
      post('evaluations/', _evaluation);
      await launch(tester, '/workspace/performance');
      await tester.tap(find.text('Create evaluation'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Select employee'));
      await tester.pumpAndSettle();
      await tester.enterText(
        find.descendant(
          of: find.byType(AlertDialog),
          matching: find.byType(TextField),
        ),
        'GN-03',
      );
      await tester.tap(find.byTooltip('Search'));
      await tester.pumpAndSettle();
      verify(
        () => repository.request(
          'subjects/',
          query: {'page': 1, 'search': 'GN-03'},
          language: any(named: 'language'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
      await tester.tap(find.text('Sample Employee · GN-03'));
      await tester.pumpAndSettle();
      for (final title in ['Review period start', 'Review period end']) {
        await tester.tap(find.text(title));
        await tester.pumpAndSettle();
        await tester.tap(find.text('OK'));
        await tester.pumpAndSettle();
      }
      await tester.tap(find.widgetWithText(FilledButton, 'Create evaluation'));
      await tester.pumpAndSettle();
      final payload =
          verify(
                () => repository.request(
                  'evaluations/',
                  data: captureAny(named: 'data'),
                  language: any(named: 'language'),
                  cancelToken: any(named: 'cancelToken'),
                ),
              ).captured.single
              as PerformanceJson;
      expect(payload['employee_id'], 3);
      expect(payload['period_start'], matches(r'^\d{4}-\d{2}-\d{2}$'));
      expect(payload['period_end'], payload['period_start']);
      expect(find.text('Edit evaluation'), findsOneWidget);
    },
  );

  testWidgets(
    'evaluation requires a configured rating and confirms finalization',
    (tester) async {
      get('evaluations/7/', _evaluation);
      post('evaluations/7/', {
        ..._evaluation,
        'status': 'FINALIZED',
        'can_edit': false,
      });
      await launch(tester, '/workspace/performance/7');
      await tester.tap(find.text('Edit evaluation'));
      await tester.pumpAndSettle();
      final finalize = find.widgetWithText(FilledButton, 'Finalize evaluation');
      expect(tester.widget<FilledButton>(finalize).onPressed, isNull);
      await tester.tap(find.byType(DropdownButtonFormField<int>));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Learning (2)').last);
      await tester.pumpAndSettle();
      await tester.tap(finalize);
      await tester.pumpAndSettle();
      expect(find.text('Finalize this evaluation?'), findsOneWidget);
      await tester.tap(find.text('Finalize evaluation').last);
      await tester.pumpAndSettle();
      verify(
        () => repository.request(
          'evaluations/7/',
          data: {
            'action': 'finalize',
            'remarks': '',
            'observations': [
              {'id': 11, 'observed_value': 2, 'evidence': '', 'remarks': ''},
            ],
          },
          language: any(named: 'language'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
    },
  );

  testWidgets(
    'TNI approval sends a decision for the existing recommendation only',
    (tester) async {
      get('needs/9/', _need);
      final pending = Completer<PerformanceJson>();
      when(
        () => repository.request(
          'needs/9/',
          data: any(named: 'data'),
          language: any(named: 'language'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) => pending.future);
      final approved = {
        ..._need,
        'status': 'APPROVED',
        'can_approve': false,
        'can_reject': false,
        'assignment': {
          'id': 22,
          'status': 'ASSIGNED',
          'version_title': 'Safety',
          'version_number': 2,
        },
      };
      await launch(tester, '/workspace/training-needs/9');
      await tester.tap(find.text('Review training need'));
      await tester.pumpAndSettle();
      expect(
        tester
            .widget<OutlinedButton>(
              find.widgetWithText(OutlinedButton, 'Reject'),
            )
            .onPressed,
        isNull,
      );
      await tester.tap(find.text('Approve and assign'));
      await tester.pumpAndSettle();
      expect(find.text('Approve and assign this training?'), findsOneWidget);
      await tester.tap(find.text('Approve and assign').last);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expect(
        tester
            .widget<FilledButton>(
              find.widgetWithText(FilledButton, 'Approve and assign'),
            )
            .onPressed,
        isNull,
      );
      get('needs/9/', approved);
      pending.complete(approved);
      await tester.pumpAndSettle();
      expect(find.text('22 · Assigned'), findsOneWidget);
      verify(
        () => repository.request(
          'needs/9/',
          data: {'action': 'approve', 'remarks': ''},
          language: any(named: 'language'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
    },
  );

  testWidgets('TNI history works with only scoped assignment metadata', (
    tester,
  ) async {
    get('needs/9/', {
      ..._need,
      'status': 'APPROVED',
      'can_approve': false,
      'can_reject': false,
      'assignment': {'version_title': 'Safety', 'version_number': 2},
    });
    await launch(tester, '/workspace/training-needs/9');
    expect(find.text('Safety (2)'), findsOneWidget);
    expect(find.text('Assignment reference'), findsNothing);
    expect(find.text('Review training need'), findsNothing);
  });
}
