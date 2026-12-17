import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:mocktail/mocktail.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/network/auth_session.dart';
import 'package:training_app/core/network/dio_client.dart';
import 'package:training_app/core/router/app_router.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/data/repositories/exam_review_repository.dart';

import 'management_fixtures.dart';

class ReviewRepositoryMock extends Mock implements ExamReviewRepository {}

class ReviewClientMock extends Mock implements ApiClient {}

class ReviewDioMock extends Mock implements Dio {}

class ReviewSessionMock extends Mock implements AuthSession {}

const queuePath = '/workspace/exam-reviews';
const apiPath = '/management/exam-reviews/';
const marksKey = ValueKey('review-marks-11');

Map<String, dynamic> reviewJson({bool recorded = false}) => {
  'id': 7,
  'employee': {'display_name': 'Sample Employee', 'employee_code': 'GN-17'},
  'training': {'catalog_title': 'Safety training'},
  'training_version': {'version_number': 2},
  'assessment': {'title': 'Safety exam'},
  'attempt_number': 2,
  'status': recorded ? 'SUBMITTED' : 'PENDING_REVIEW',
  'submitted_at': '2026-12-01T05:00:00Z',
  'score_points': recorded ? '3.00' : null,
  'maximum_points': '3.00',
  'passed': recorded ? true : null,
  'can_finalize': true,
};

Map<String, dynamic> answerJson(
  int id,
  String type,
  String prompt, {
  String response = '',
  String? criteria,
  String? maximum,
  String? minimum,
  String? marks,
  String? remarks,
  bool? correct,
}) => {
  'id': id,
  'position': id - 10,
  'type': type,
  'prompt': prompt,
  'response_text': response,
  'selected_options': <Object>[],
  'evaluation_criteria': criteria,
  'maximum_points': maximum,
  'minimum_passing_points': minimum,
  'points_awarded': marks,
  'review_remarks': remarks,
  'is_correct': correct,
};

Map<String, dynamic> detailJson({bool recorded = false}) => {
  ...reviewJson(recorded: recorded),
  'answers': [
    answerJson(
      11,
      'DESCRIPTIVE',
      'Describe the safe action.',
      response: 'Check safeguards.',
      criteria: 'Identify the hazard.',
      maximum: '2.00',
      minimum: '1.00',
      marks: recorded ? '2.00' : null,
      remarks: recorded ? 'Accepted' : null,
    ),
    answerJson(
      12,
      'BEHAVIORAL',
      'How do you communicate?',
      response: 'Ask first.',
    ),
    answerJson(
      13,
      'SINGLE_CHOICE',
      'What is the first step?',
      maximum: '1.00',
      marks: '1.00',
      correct: true,
    ),
  ],
};

void main() {
  late ReviewRepositoryMock repository;
  setUpAll(() => registerFallbackValue(CancelToken()));
  setUp(() {
    repository = ReviewRepositoryMock();
    for (final recorded in [false, true]) {
      when(
        () => repository.queue(
          recorded: recorded,
          page: 1,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => ExamReviewPage.fromJson({
          'results': [reviewJson(recorded: recorded)],
          'next': null,
        }),
      );
    }
    when(() => repository.detail(7, cancelToken: any(named: 'cancelToken')))
        .thenAnswer((_) async => ExamReviewDetail.fromJson(detailJson()));
  });

  Future<GoRouter> launch(
    WidgetTester tester,
    String path, {
    bool allowed = true,
    Locale locale = const Locale('en'),
  }) async {
    await tester.binding.setSurfaceSize(const Size(850, 1500));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final auth = ManagementTestAuth(
      managementIdentity(
        capabilities: {'management_workspace', if (allowed) 'exam_reviews'},
      ),
    );
    final container = ProviderContainer(
      overrides: [
        authControllerProvider.overrideWith(() => auth),
        examReviewRepositoryProvider.overrideWithValue(repository),
      ],
    );
    addTearDown(container.dispose);
    final router = container.read(appRouterProvider)..go(path);
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp.router(
          routerConfig: router,
          locale: locale,
          supportedLocales: AppLocalizations.supportedLocales,
          localizationsDelegates: const [
            AppLocalizations.delegate,
            ...GlobalMaterialLocalizations.delegates,
          ],
          builder: (context, child) => MediaQuery(
            data: MediaQuery.of(context).copyWith(disableAnimations: true),
            child: child!,
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    return router;
  }

  Future<void> tap(WidgetTester tester, String label) async {
    final finder = find.text(label);
    await tester.ensureVisible(finder.first);
    await tester.tap(finder.first);
    await tester.pumpAndSettle();
  }

  testWidgets(
    'workspace opens the pending queue and recorded history directly',
    (tester) async {
      final router = await launch(tester, '/workspace');
      await tap(tester, 'Examination reviews');
      expect(router.state.matchedLocation, queuePath);
      expect(find.text('Sample Employee'), findsOneWidget);
      await tap(tester, 'Recorded reviews');
      expect(find.textContaining('Passed'), findsOneWidget);
      verify(
        () => repository.queue(
          recorded: true,
          page: 1,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
    },
  );

  testWidgets('queue retries a failed load and shows the empty state', (
    tester,
  ) async {
    var calls = 0;
    when(
      () => repository.queue(
        recorded: false,
        page: 1,
        cancelToken: any(named: 'cancelToken'),
      ),
    ).thenAnswer((_) async {
      if (++calls == 1) throw ApiError(message: 'Unavailable', statusCode: 500);
      return ExamReviewPage.fromJson({'results': [], 'next': null});
    });
    await launch(tester, queuePath);
    expect(find.text('Retry'), findsOneWidget);
    await tap(tester, 'Retry');
    expect(
      find.text('No examinations are waiting for review.'),
      findsOneWidget,
    );
  });

  testWidgets(
    'a generic workspace grant cannot open the queue or a detail deep link',
    (tester) async {
      final router = await launch(tester, queuePath, allowed: false);
      expect(router.state.matchedLocation, '/workspace');
      expect(find.text('Examination reviews'), findsNothing);
      router.go('$queuePath/7');
      await tester.pumpAndSettle();
      expect(router.state.matchedLocation, '/workspace');
      verifyZeroInteractions(repository);
    },
  );

  testWidgets(
    'validates marks, confirms once and displays the returned immutable outcome',
    (tester) async {
      final result = Completer<ExamReviewDetail>();
      when(
        () => repository.finalize(
          7,
          any(),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) => result.future);
      await launch(tester, '$queuePath/7');
      expect(find.text('Identify the hazard.'), findsOneWidget);
      expect(find.text('Minimum passing points: 1.00'), findsOneWidget);
      expect(find.text('Behavioral response (not scored)'), findsOneWidget);
      expect(find.text('Ask first.'), findsOneWidget);
      expect(find.text('Correct'), findsOneWidget);
      expect(find.byType(TextFormField), findsNWidgets(2));
      await tester.enterText(find.byKey(marksKey), '2.001');
      await tap(tester, 'Finalize review');
      expect(find.textContaining('up to two decimal places'), findsOneWidget);
      await tester.enterText(find.byKey(marksKey), '2');
      await tap(tester, 'Finalize review');
      expect(find.text('Finalize examination review?'), findsOneWidget);
      await tap(tester, 'Cancel');
      verifyNever(
        () => repository.finalize(
          7,
          any(),
          cancelToken: any(named: 'cancelToken'),
        ),
      );
      await tap(tester, 'Finalize review');
      await tap(tester, 'Confirm finalization');
      final waiting = find.ancestor(
        of: find.text('Finalizing review…'),
        matching: find.byType(FilledButton),
      );
      expect(tester.widget<FilledButton>(waiting).onPressed, isNull);
      final grades =
          verify(
                () => repository.finalize(
                  7,
                  captureAny(),
                  cancelToken: any(named: 'cancelToken'),
                ),
              ).captured.single
              as List<ExamReviewGrade>;
      expect(grades.single.toJson(), {
        'answer_id': 11,
        'marks': '2',
        'remarks': '',
      });
      result.complete(ExamReviewDetail.fromJson(detailJson(recorded: true)));
      await tester.pumpAndSettle();
      expect(find.text('Passed'), findsOneWidget);
      expect(find.text('Final score: 3.00 / 3.00'), findsOneWidget);
      expect(find.byType(TextFormField), findsNothing);
    },
  );

  testWidgets(
    'server validation retains input and conflict reloads the recorded result',
    (tester) async {
      var calls = 0;
      when(
        () => repository.finalize(
          7,
          any(),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => throw ApiError(
          message: 'Rejected',
          statusCode: ++calls == 1 ? 400 : 409,
        ),
      );
      await launch(tester, '$queuePath/7');
      await tester.enterText(find.byKey(marksKey), '1.25');
      await tap(tester, 'Finalize review');
      await tap(tester, 'Confirm finalization');
      expect(find.text('1.25'), findsOneWidget);
      expect(find.textContaining('server rejected the grades'), findsOneWidget);
      await tap(tester, 'Finalize review');
      await tap(tester, 'Confirm finalization');
      expect(find.textContaining('Reload the recorded result'), findsOneWidget);
      expect(find.byType(TextFormField), findsNothing);
      when(() => repository.detail(7, cancelToken: any(named: 'cancelToken')))
          .thenAnswer(
            (_) async => ExamReviewDetail.fromJson(detailJson(recorded: true)),
          );
      await tap(tester, 'Retry');
      expect(find.text('Passed'), findsOneWidget);
      expect(find.text('Accepted'), findsOneWidget);
      expect(find.byType(TextFormField), findsNothing);
    },
  );

  for (final code in [403, 404]) {
    testWidgets('server $code removes review content', (tester) async {
      when(
        () => repository.finalize(
          7,
          any(),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => throw ApiError(message: 'Unavailable', statusCode: code),
      );
      await launch(tester, '$queuePath/7');
      await tester.enterText(find.byKey(marksKey), '1');
      await tap(tester, 'Finalize review');
      await tap(tester, 'Confirm finalization');
      expect(find.text('Check safeguards.'), findsNothing);
      expect(find.text('Retry'), findsOneWidget);
    });
  }

  testWidgets('Hindi labels localize review and confirmation chrome', (
    tester,
  ) async {
    const hi = AppLocalizations(Locale('hi'));
    await launch(tester, '$queuePath/7', locale: const Locale('hi'));
    expect(find.text(hi.text('Examination review')), findsOneWidget);
    expect(
      find.text(hi.text('Behavioral response (not scored)')),
      findsOneWidget,
    );
    expect(hi.text('Evaluator marks'), isNot('Evaluator marks'));
    expect(
      hi.text('Finalize examination review?'),
      isNot('Finalize examination review?'),
    );
  });

  test('repository uses fixed routes and sends only grades, preserving exact decimals', () async {
    final client = ReviewClientMock();
    final session = ReviewSessionMock();
    final dio = ReviewDioMock();
    when(() => client.session).thenReturn(session);
    when(() => session.generation).thenReturn(1);
    when(() => session.canAuthorize).thenReturn(true);
    when(() => client.dio).thenReturn(dio);
    when(
      () =>
          dio.get(apiPath, queryParameters: {'status': 'recorded', 'page': 2}),
    ).thenAnswer(
      (_) async => Response(
        requestOptions: RequestOptions(path: apiPath),
        data: {
          'results': [reviewJson(recorded: true)],
          'next': null,
        },
      ),
    );
    when(() => dio.get('${apiPath}7/', queryParameters: null)).thenAnswer(
      (_) async => Response(
        requestOptions: RequestOptions(path: '${apiPath}7/'),
        data: detailJson(),
      ),
    );
    when(() => dio.post('${apiPath}7/finalize/', data: any(named: 'data')))
        .thenAnswer(
          (_) async => Response(
            requestOptions: RequestOptions(path: '${apiPath}7/finalize/'),
            data: detailJson(recorded: true),
          ),
        );
    final repo = ExamReviewRepository(client);
    expect(
      (await repo.queue(recorded: true, page: 2)).items.single.score,
      '3.00',
    );
    expect((await repo.detail(7)).answers.first.minimum, '1.00');
    expect(
      (await repo.finalize(7, [
        const ExamReviewGrade(11, '1.25', 'Checked'),
      ])).summary.passed,
      isTrue,
    );
    verify(
      () => dio.post(
        '${apiPath}7/finalize/',
        data: {
          'grades': [
            {'answer_id': 11, 'marks': '1.25', 'remarks': 'Checked'},
          ],
        },
      ),
    ).called(1);
  });
}
