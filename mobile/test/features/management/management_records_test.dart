import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:mocktail/mocktail.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/router/app_router.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/data/repositories/management_repository.dart';
import 'package:training_app/features/management/data/repositories/performance_repository.dart';

import 'management_fixtures.dart';

class _Management extends Mock implements ManagementRepository {}

class _Performance extends Mock implements PerformanceRepository {}

const _assignment = {
  'id': 8,
  'employee_name': 'Sample Employee',
  'employee_code': 'S8',
  'catalog_title': 'Machine Safety',
  'training_title': 'Safety for operators',
  'version_number': 2,
  'status': 'COMPLETED',
  'source': 'MANUAL',
  'certificate': {'status': 'issued'},
};

void main() {
  late _Management repository;
  late _Performance performance;
  late Map<String, Map<String, dynamic>> data;
  late List<Map<String, Object>> requests;

  setUpAll(() => registerFallbackValue(CancelToken()));
  setUp(() {
    repository = _Management();
    performance = _Performance();
    data = {};
    requests = [];
    when(
      () => repository.managementRecords(
        any(),
        filters: any(named: 'filters'),
        language: any(named: 'language'),
        cancelToken: any(named: 'cancelToken'),
      ),
    ).thenAnswer((invocation) async {
      final path = invocation.positionalArguments.single as String;
      final filters =
          invocation.namedArguments[#filters] as Map<String, Object>? ?? {};
      requests.add(filters);
      if (filters['page'] == 2) {
        throw ApiError(
          statusCode: 404,
          code: 'invalid_page',
          message: 'Invalid page.',
        );
      }
      return data[path] ?? {'results': []};
    });
  });

  Future<void> launch(
    WidgetTester tester,
    String path,
    Set<String> capabilities, {
    String language = 'en',
  }) async {
    await tester.binding.setSurfaceSize(const Size(420, 860));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final providers = ProviderContainer(
      overrides: [
        authControllerProvider.overrideWith(
          () => ManagementTestAuth(
            managementIdentity(
              capabilities: {'management_workspace', ...capabilities},
            ),
          ),
        ),
        managementRepositoryProvider.overrideWithValue(repository),
        performanceRepositoryProvider.overrideWithValue(performance),
      ],
    );
    addTearDown(providers.dispose);
    final router = providers.read(appRouterProvider)..go(path);
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: providers,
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
    'filtered directory recovers from a stale page and opens management detail',
    (tester) async {
      data['assignments/'] = {
        'results': [_assignment],
        'next': 'page=2',
      };
      data['assignments/8/'] = _assignment;
      await launch(tester, '/workspace/assignments', {'assignment_report'});
      expect(find.byTooltip('Assign training'), findsNothing);
      await tester.enterText(find.byType(TextField), 'Safety');
      await tester.tap(find.byTooltip('Search'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Next'));
      await tester.pumpAndSettle();
      expect(
        requests,
        contains(
          allOf(containsPair('page', 2), containsPair('search', 'Safety')),
        ),
      );
      expect(requests.last, {'search': 'Safety'});
      await tester.tap(find.text('Machine Safety'));
      await tester.pumpAndSettle();
      expect(find.text('Managed assignment'), findsOneWidget);
      expect(find.text('Safety for operators (v2)'), findsOneWidget);
      expect(find.text('Issued'), findsOneWidget);
      expect(find.text('Assessments and attempts'), findsNothing);
    },
  );

  testWidgets(
    'authorized TNI reference opens only the management assignment route',
    (tester) async {
      when(
        () => performance.request(
          'needs/9/',
          query: any(named: 'query'),
          language: any(named: 'language'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => {
          'id': 9,
          'evaluation_id': 3,
          'employee': {'name': 'Sample Employee', 'code': 'S8'},
          'status': 'APPROVED',
          'training': {'title': 'Machine Safety'},
          'competency': {
            'name': 'Isolation',
            'expected_label': 'Independent',
            'expected_value': 4,
            'observed_value': 2,
          },
          'assignment': {
            'version_title': 'Safety for operators',
            'version_number': 2,
          },
          'management_assignment_id': 8,
        },
      );
      data['assignments/8/'] = _assignment;
      await launch(tester, '/workspace/training-needs/9', {
        'performance_reviews',
        'assignment_report',
      });
      final link = find.text('View managed assignment');
      await tester.ensureVisible(link);
      await tester.tap(link);
      await tester.pumpAndSettle();
      expect(find.text('Managed assignment'), findsOneWidget);
      expect(find.text('Machine Safety'), findsOneWidget);
    },
  );

  testWidgets('feedback review requires its own capability', (tester) async {
    await launch(tester, '/workspace/feedback-reviews/8', {
      'assignment_report',
    });
    expect(find.text('Feedback details'), findsNothing);
    expect(requests, isEmpty);
  });

  testWidgets(
    'Hindi feedback review opens identified evidence without assignment authority',
    (tester) async {
      const response = {
        'id': 8,
        'employee': 'Sample Employee',
        'employee_code': 'S8',
        'training': 'Machine Safety',
        'version_title': 'Safety for operators',
        'version_number': 2,
        'submitted_at': '2026-01-03T09:00:00Z',
      };
      data['feedback-reviews/'] = {
        'results': [response],
      };
      data['feedback-reviews/8/'] = {
        ...response,
        'responses': [
          {'prompt': 'Was it useful?', 'answer': 5},
        ],
      };
      await launch(tester, '/workspace/feedback-reviews', {
        'feedback_review',
      }, language: 'hi');
      expect(
        find.text('प्रशिक्षण प्रतिक्रिया की समीक्षा करें'),
        findsOneWidget,
      );
      await tester.tap(find.text('Machine Safety'));
      await tester.pumpAndSettle();
      expect(find.text('Was it useful?'), findsOneWidget);
      expect(find.text('5'), findsOneWidget);
      expect(find.text('Sample Employee · S8'), findsOneWidget);
      expect(find.byIcon(Icons.assignment_outlined), findsNothing);
    },
  );
}
