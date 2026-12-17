import 'dart:async';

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
import 'package:training_app/features/development/data/development_repository.dart';

import '../management/management_fixtures.dart';

class _Repository extends Mock implements DevelopmentRepository {}

const _token = '0123456789abcdef01234567';
const _employee = {'id': 5, 'title': 'Sample Employee', 'code': 'EMP5'};
const _reviewer = {'id': 6, 'title': 'Sample Reviewer'};

void main() {
  late _Repository repository;
  late Map<String, DevelopmentJson> reads;
  late Map<String, Future<DevelopmentJson> Function(Map<String, Object?>)>
  writes;

  setUpAll(() => registerFallbackValue(CancelToken()));
  setUp(() {
    repository = _Repository();
    reads = {};
    writes = {};
    when(
      () => repository.request(
        any(),
        data: any(named: 'data'),
        query: any(named: 'query'),
        language: any(named: 'language'),
        cancelToken: any(named: 'cancelToken'),
      ),
    ).thenAnswer((invocation) async {
      final path = invocation.positionalArguments.single as String;
      final data = invocation.namedArguments[#data] as Map<String, Object?>?;
      if (data == null) return reads[path] ?? {'results': <DevelopmentJson>[]};
      return writes[path]!(data);
    });
  });

  Future<void> launch(
    WidgetTester tester,
    String path,
    Set<String> capabilities, {
    String language = 'en',
  }) async {
    await tester.binding.setSurfaceSize(const Size(480, 920));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final owner = ProviderContainer(
      overrides: [
        authControllerProvider.overrideWith(
          () => ManagementTestAuth(
            managementIdentity(
              capabilities: {'management_workspace', ...capabilities},
            ),
          ),
        ),
        developmentRepositoryProvider.overrideWithValue(repository),
      ],
    );
    addTearDown(owner.dispose);
    final router = owner.read(appRouterProvider)..go(path);
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: owner,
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

  Finder field(String label) => find.byWidgetPredicate(
    (widget) => widget is TextField && widget.decoration?.labelText == label,
  );

  Future<void> tap(WidgetTester tester, String label) async {
    final target = find.text(label).last;
    await tester.ensureVisible(target);
    await tester.tap(target);
    await tester.pumpAndSettle();
  }

  testWidgets('configuration route denies accounts without its capability', (
    tester,
  ) async {
    await launch(tester, '/development/competency-config', {
      'competency_development',
    });
    expect(find.text('Competency configuration'), findsNothing);
    verifyNever(
      () => repository.request(
        'competency-config/rating-scales',
        query: any(named: 'query'),
        language: any(named: 'language'),
        cancelToken: any(named: 'cancelToken'),
      ),
    );
  });

  testWidgets('Hindi configuration opens the rating scale list', (
    tester,
  ) async {
    reads['competency-config/rating-scales'] = {
      'results': [
        {'id': 7, 'name': 'Shop proficiency', 'is_active': true},
      ],
    };
    await launch(tester, '/development/competency-config', {
      'competency_configuration',
    }, language: 'hi');
    expect(find.text('दक्षता कॉन्फ़िगरेशन'), findsOneWidget);
    expect(find.text('Shop proficiency'), findsOneWidget);
  });

  testWidgets(
    'plan edit sends its revision and preserves draft text on conflict',
    (tester) async {
      reads['plans/7'] = {
        'id': 7,
        'title': 'Practice plan',
        'objectives': 'Improve technique',
        'status': 'DRAFT',
        'may_edit': true,
        'version_token': _token,
      };
      final pending = Completer<DevelopmentJson>();
      final requests = <Map<String, Object?>>[];
      writes['plans/7'] = (data) {
        requests.add(data);
        return pending.future;
      };
      await launch(tester, '/development/plans/7', {'development_plans'});
      await tap(tester, 'Edit draft');
      await tester.enterText(field('Title'), 'Locally edited plan');
      await tester.tap(find.text('Save').last);
      await tester.pump();
      expect(
        tester
            .widget<FilledButton>(
              find.widgetWithText(FilledButton, 'Saving...'),
            )
            .onPressed,
        isNull,
      );
      pending.completeError(
        ApiError(
          statusCode: 409,
          message:
              'This record changed. Reload the current details before saving.',
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('Locally edited plan'), findsOneWidget);
      expect(find.text('Reload'), findsOneWidget);
      expect(requests.single, {
        'title': 'Locally edited plan',
        'objectives': 'Improve technique',
        'version_token': _token,
      });
    },
  );

  testWidgets('plan creation and milestone editor use scoped selectors', (
    tester,
  ) async {
    reads['capabilities'] = {'may_manage_plans': true};
    reads['plan-subjects'] = {
      'results': [_employee],
    };
    reads['plan-reviewers'] = {
      'results': [_reviewer],
    };
    reads['plans/7/milestone-options'] = {
      'results': [
        {
          'id': 11,
          'title': 'Safe inspection',
          'training_id': 9,
          'status': 'PENDING',
        },
      ],
    };
    final requests = <String, Map<String, Object?>>{};
    writes['plans'] = (data) async {
      requests['create'] = data;
      return reads['plans/7'] = {
        'id': 7,
        'title': 'Practice plan',
        'status': 'DRAFT',
        'version_token': _token,
        'may_add_milestone': true,
      };
    };
    writes['plans/7/milestones'] = (data) async {
      requests['milestone'] = data;
      return reads['plans/7']!;
    };
    await launch(tester, '/development/plans', {
      'development_plans',
      'manage_development_plans',
    });
    await tap(tester, 'Create development plan');
    await tap(tester, 'Select employee');
    await tap(tester, 'Sample Employee');
    await tap(tester, 'Select reviewer');
    await tap(tester, 'Sample Reviewer');
    await tester.enterText(field('Title'), 'Practice plan');
    await tester.enterText(field('Objectives'), 'Improve technique');
    await tap(tester, 'Create');
    expect(requests['create'], containsPair('employee_id', 5));
    expect(requests['create'], containsPair('reviewer_id', 6));
    await tap(tester, 'Add milestone');
    await tester.enterText(field('Title'), 'Practice');
    await tester.enterText(field('Activity'), 'Inspect independently');
    await tap(tester, 'Training need: None');
    await tap(tester, 'Safe inspection');
    await tap(tester, 'Save');
    expect(requests['milestone'], containsPair('training_need_id', 11));
    expect(requests['milestone'], containsPair('version_token', _token));
    expect(requests['milestone']!.containsKey('training_id'), isFalse);
  });

  testWidgets('publish, enroll, and retire preserve immutable learning steps', (
    tester,
  ) async {
    reads['path-catalog/8'] = {
      'id': 8,
      'title': 'Inspection path',
      'status': 'DRAFT',
      'version_token': _token,
      'may_edit': true,
      'may_publish': true,
      'steps': [
        {
          'id': 9,
          'position': 1,
          'training_title': 'Safe inspection',
          'version_title': 'Safety basics',
          'is_required': true,
          'version_number': 2,
        },
      ],
    };
    final requests = <Map<String, Object?>>[];
    reads['path-catalog/8/enroll-subjects'] = {
      'results': [_employee],
    };
    writes['path-catalog/8/transition'] = (data) async {
      requests.add(data);
      final published = data['action'] == 'publish';
      return reads['path-catalog/8'] = {
        ...reads['path-catalog/8']!,
        'status': published ? 'PUBLISHED' : 'RETIRED',
        'may_edit': false,
        'may_publish': false,
        'may_retire': published,
        'may_enroll': published,
      };
    };
    writes['path-catalog/8/enroll'] = (data) async {
      requests.add(data);
      return {'id': 20};
    };
    await launch(tester, '/development/path-catalog/8', {
      'learning_paths',
      'configure_learning_paths',
    });
    expect(find.text('1. Safe inspection · v2'), findsOneWidget);
    await tap(tester, 'Publish learning path');
    expect(requests, isEmpty);
    await tap(tester, 'Publish');
    expect(requests.single, {'action': 'publish', 'version_token': _token});
    expect(find.text('Add learning step'), findsNothing);
    expect(find.text('Retire learning path'), findsOneWidget);
    await tap(tester, 'Enroll employee');
    await tap(tester, 'Sample Employee');
    await tap(tester, 'Enroll');
    expect(requests[1], {'employee_id': 5});
    await tap(tester, 'Retire learning path');
    await tap(tester, 'Retire');
    expect(requests[2], {'action': 'retire', 'version_token': _token});
    expect(find.text('Enroll employee'), findsNothing);
    expect(find.text('1. Safe inspection · v2'), findsOneWidget);
  });

  testWidgets('follow-up picker selects a named employee and scoped reviewer', (
    tester,
  ) async {
    reads['capabilities'] = {'may_schedule_followups': true};
    reads['followup-subjects'] = {
      'results': [_employee],
    };
    reads['followup-reviewers'] = {
      'results': [_reviewer],
    };
    final requests = <Map<String, Object?>>[];
    writes['follow-ups'] = (data) async {
      requests.add(data);
      return {'id': 12};
    };
    await launch(tester, '/development/follow-ups', {
      'development_followups',
      'manage_development_followups',
    });
    await tap(tester, 'Schedule follow-up');
    await tap(tester, 'Select employee');
    await tester.enterText(field('Search'), 'Sample');
    await tester.testTextInput.receiveAction(TextInputAction.search);
    await tester.pumpAndSettle();
    await tap(tester, 'Sample Employee');
    await tap(tester, 'Select reviewer');
    await tap(tester, 'Sample Reviewer');
    await tester.enterText(field('Follow-up subject'), 'Review inspection');
    await tester.enterText(field('Objective'), 'Observe the procedure');
    await tap(tester, 'Schedule');
    expect(requests.single, {
      'employee_id': 5,
      'reviewer_id': 6,
      'title': 'Review inspection',
      'objective': 'Observe the procedure',
      'interval_days': 30,
      'competency_id': null,
      'assignment_id': null,
    });
    verify(
      () => repository.request(
        'followup-reviewers',
        query: {'employee_id': 5},
        language: any(named: 'language'),
        cancelToken: any(named: 'cancelToken'),
      ),
    ).called(1);
  });

  testWidgets('author records evidence using the selected competency rating', (
    tester,
  ) async {
    reads['capabilities'] = {'may_record_observations': true};
    reads['observation-targets'] = {
      'results': [
        {
          'id': 5,
          'employee': 'Sample Employee',
          'training_title': 'Safe inspection',
          'job_role': 'Operator',
          'status': 'ASSIGNED',
          'eligible_competencies': [
            {
              'id': 5,
              'name': 'Inspection',
              'expected_level': 'Independent',
              'rating_options': [
                {'value': 2, 'label': 'Independent'},
              ],
            },
          ],
        },
      ],
    };
    final requests = <Map<String, Object?>>[];
    writes['observations'] = (data) async {
      requests.add(data);
      return {'id': 13};
    };
    await launch(tester, '/development/observations', {
      'training_observations',
      'record_training_observations',
    });
    await tap(tester, 'Record training evaluation');
    await tap(tester, 'Select training assignment');
    await tap(tester, 'Sample Employee · Safe inspection');
    final observed = find.byWidgetPredicate(
      (widget) =>
          widget is InputDecorator &&
          widget.decoration.labelText == 'Observed level',
    );
    await tester.ensureVisible(observed);
    await tester.tap(observed);
    await tester.pumpAndSettle();
    await tap(tester, 'Independent');
    await tester.enterText(field('Supporting observations'), 'Checked guards');
    await tap(tester, 'Save');
    expect(requests.single, containsPair('assignment_id', 5));
    expect(requests.single, containsPair('competency_id', 5));
    expect(requests.single, containsPair('phase', 'BASELINE'));
    expect(requests.single, containsPair('rating', 2));
    expect(requests.single, containsPair('observations', 'Checked guards'));
  });

  testWidgets(
    'competency history renders past evidence without a correction action',
    (tester) async {
      reads['competencies/5/7/history'] = {
        'employee': {
          'name': 'Sample Employee',
          'code': 'EMP5',
          'job_role': 'Operator',
        },
        'competency': {'name': 'Inspection'},
        'observations': [
          {
            'id': 18,
            'training': 'Safe inspection',
            'phase': 'BASELINE',
            'observed_level': 'Learning',
            'revision': 1,
            'may_correct': false,
            'observations': 'Historical evidence',
          },
        ],
      };
      await launch(tester, '/development/competencies/5/7', {
        'competency_development',
      });
      expect(find.text('Inspection'), findsOneWidget);
      expect(find.textContaining('Historical evidence'), findsOneWidget);
      expect(find.text('Correct'), findsNothing);
    },
  );
}
