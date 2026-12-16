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
import 'package:training_app/features/auth/domain/models/auth_state.dart';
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
  'draft_revision': 1,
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
            'draft_revision': 1,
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
    expect(find.text('No due date'), findsOneWidget);
    expect(
      find.text('Recommended from a finalized competency gap.'),
      findsOneWidget,
    );
  });

  testWidgets(
    'stale draft 409 preserves unsaved input, confirms discard on reload, and saves refreshed revision on narrow phone',
    (tester) async {
      get('evaluations/7/', _evaluation);
      when(
        () => repository.request(
          'evaluations/7/',
          data: any(named: 'data'),
          language: any(named: 'language'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenThrow(
        ApiError(
          statusCode: 409,
          code: 'conflict',
          message: 'This evaluation draft changed since you opened it. Reload the current evaluation before saving.',
        ),
      );

      await tester.binding.setSurfaceSize(const Size(320, 640));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      final container = ProviderContainer(
        overrides: [
          authControllerProvider.overrideWith(
            () => ManagementTestAuth(
              managementIdentity(
                capabilities: {'management_workspace', 'performance_reviews'},
              ),
            ),
          ),
          performanceRepositoryProvider.overrideWithValue(repository),
        ],
      );
      addTearDown(container.dispose);
      final router = container.read(appRouterProvider)
        ..go('/workspace/performance/7');
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp.router(
            routerConfig: router,
            locale: const Locale('en'),
            supportedLocales: AppLocalizations.supportedLocales,
            localizationsDelegates: const [
              AppLocalizations.delegate,
              ...GlobalMaterialLocalizations.delegates,
            ],
          ),
        ),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.text('Edit evaluation'));
      await tester.pumpAndSettle();

      await tester.enterText(
        find.widgetWithText(TextFormField, 'Evaluation remarks'),
        'Unsaved supervisor notes',
      );
      await tester.scrollUntilVisible(
        find.text('Save draft'),
        150,
        scrollable: find
            .byWidgetPredicate(
              (w) => w is Scrollable && w.axisDirection == AxisDirection.down,
            )
            .last,
      );
      await Scrollable.ensureVisible(
        tester.element(find.widgetWithText(OutlinedButton, 'Save draft')),
        alignment: 0.5,
      );
      await tester.pumpAndSettle();
      await tester.tap(find.widgetWithText(OutlinedButton, 'Save draft'));
      await tester.pumpAndSettle();

      // Error scrolled back into small 320x640 viewport and unsaved input preserved.
      final conflictText = find.text(
        'This evaluation draft changed since you opened it. Reload the current evaluation before saving.',
      );
      expect(conflictText, findsOneWidget);
      expect(tester.getTopLeft(conflictText).dy, greaterThanOrEqualTo(0));
      expect(tester.getBottomRight(conflictText).dy, lessThanOrEqualTo(640));
      expect(
        find.widgetWithText(TextFormField, 'Unsaved supervisor notes'),
        findsOneWidget,
      );

      // Tap Reload -> cancel keeps unsaved edits; confirm fetches revision 2 and clears unsaved edits.
      await tester.tap(find.text('Reload evaluation'));
      await tester.pumpAndSettle();
      expect(find.text('Reload current evaluation?'), findsOneWidget);
      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();
      expect(
        find.widgetWithText(TextFormField, 'Unsaved supervisor notes'),
        findsOneWidget,
      );

      final refreshedDraft = {
        ..._evaluation,
        'draft_revision': 2,
        'remarks': 'Authoritative remarks',
      };
      get('evaluations/7/', refreshedDraft);

      await tester.tap(find.text('Reload evaluation'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Reload'));
      await tester.pumpAndSettle();
      post('evaluations/7/', {...refreshedDraft, 'draft_revision': 3});

      expect(
        find.widgetWithText(TextFormField, 'Authoritative remarks'),
        findsOneWidget,
      );
      await tester.scrollUntilVisible(
        find.text('Save draft'),
        150,
        scrollable: find
            .byWidgetPredicate(
              (w) => w is Scrollable && w.axisDirection == AxisDirection.down,
            )
            .last,
      );
      await Scrollable.ensureVisible(
        tester.element(find.widgetWithText(OutlinedButton, 'Save draft')),
        alignment: 0.5,
      );
      await tester.pumpAndSettle();
      await tester.tap(find.widgetWithText(OutlinedButton, 'Save draft'));
      await tester.pumpAndSettle();

      verify(
        () => repository.request(
          'evaluations/7/',
          data: {
            'action': 'save',
            'draft_revision': 2,
            'remarks': 'Authoritative remarks',
            'observations': const <PerformanceJson>[],
          },
          language: any(named: 'language'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
    },
  );

  testWidgets(
    'last-row invalid-page 404 recovers to previous page keeping search and filters',
    (tester) async {
      final page1 = {
        'count': 21,
        'next': '?page=2',
        'results': [
          {..._need, 'id': 1, 'status': 'PENDING'},
        ],
      };
      final page2 = {
        'count': 21,
        'next': null,
        'results': [
          {..._need, 'id': 21, 'status': 'PENDING'},
        ],
      };

      when(
        () => repository.request(
          'needs/',
          query: any(named: 'query'),
          language: any(named: 'language'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((invocation) async {
        final query =
            invocation.namedArguments[#query] as Map<String, Object?>? ?? {};
        final page = query['page'];
        if (page == 2) return page2;
        return page1;
      });
      get('needs/21/', {..._need, 'id': 21});
      post('needs/21/', {
        ..._need,
        'id': 21,
        'status': 'REJECTED',
        'can_approve': false,
        'can_reject': false,
        'review_remarks': 'Completed elsewhere',
      });

      await launch(tester, '/workspace/training-needs');
      await tester.enterText(
        find.widgetWithText(TextField, 'Search employee or training'),
        'Sample',
      );
      await tester.tap(find.byTooltip('Search'));
      await tester.pumpAndSettle();
      await tester.tap(find.byType(DropdownButtonFormField<String>));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Pending review').last);
      await tester.pumpAndSettle();

      await tester.tap(find.text('Next page'));
      await tester.pumpAndSettle();

      // Now page 2 disappears with 404 invalid_page after rejecting item 21.
      when(
        () => repository.request(
          'needs/',
          query: {'page': 2, 'search': 'Sample', 'status': 'PENDING'},
          language: any(named: 'language'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenThrow(
        ApiError(
          statusCode: 404,
          code: 'invalid_page',
          message: 'Invalid page.',
        ),
      );
      when(
        () => repository.request(
          'needs/',
          query: {'page': 1, 'search': 'Sample', 'status': 'PENDING'},
          language: any(named: 'language'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => {
          'count': 1,
          'next': null,
          'results': [
            {..._need, 'id': 1, 'status': 'PENDING'},
          ],
        },
      );

      await tester.tap(find.text('Safety'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Review training need'));
      await tester.pumpAndSettle();

      // Rejection disabled until remarks provided, then submits cleanly.
      expect(
        tester
            .widget<OutlinedButton>(
              find.widgetWithText(OutlinedButton, 'Reject'),
            )
            .onPressed,
        isNull,
      );
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Review remarks'),
        'Completed elsewhere',
      );
      await tester.pump();
      await tester.tap(find.widgetWithText(OutlinedButton, 'Reject'));
      await tester.pumpAndSettle();
      await tester.tap(find.widgetWithText(FilledButton, 'Reject'));
      await tester.pumpAndSettle();

      // Back to list recovers to page 1 preserving search & status filter.
      await tester.pageBack();
      await tester.pumpAndSettle();
      expect(find.text('Safety'), findsOneWidget);
      verify(
        () => repository.request(
          'needs/',
          query: {'page': 1, 'search': 'Sample', 'status': 'PENDING'},
          language: any(named: 'language'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(greaterThanOrEqualTo(1));
    },
  );

  testWidgets(
    'TNI detail renders stored reason, scoped assignment, and explicit No due date',
    (tester) async {
      get('needs/9/', {
        ..._need,
        'status': 'APPROVED',
        'can_approve': false,
        'can_reject': false,
        'reason': 'Isolation: observed Learning (2), expected Independent (4).',
        'assignment': {
          'id': 42,
          'status': 'ASSIGNED',
          'version_title': 'Safety',
          'version_number': 2,
          'due_at': null,
        },
      });
      await launch(tester, '/workspace/training-needs/9');
      expect(
        find.text(
          'Isolation: observed Learning (2), expected Independent (4).',
        ),
        findsOneWidget,
      );
      expect(find.text('No due date'), findsOneWidget);
      expect(find.text('42 · Assigned'), findsOneWidget);
    },
  );

  testWidgets(
    'unfiltered empty training needs queue shows localized readiness explanation in Hindi',
    (tester) async {
      get('needs/', {
        'results': const <PerformanceJson>[],
        'next': null,
        'empty_state': {
          'no_finalized_evaluations': true,
          'no_active_mappings': true,
          'no_published_training': false,
        },
      });
      await launch(tester, '/workspace/training-needs', language: 'hi');
      expect(
        find.text(
          'इस दायरे में कोई अंतिम रूप दिया गया कर्मचारी मूल्यांकन उपलब्ध नहीं है। उपयुक्त अनुशंसाएँ बनाने के लिए किसी मूल्यांकन को अंतिम रूप दें।',
        ),
        findsOneWidget,
      );
      expect(
        find.text(
          'कोई सक्रिय दक्षता-से-प्रशिक्षण मैपिंग सेट नहीं है। दक्षताएँ और संबंधित प्रशिक्षण सेट करने के बाद मैपिंग जोड़ें।',
        ),
        findsOneWidget,
      );
    },
  );

  testWidgets(
    'evaluation edit handles 401 recovery without replay, plus 400, 403, and expired 401 sign-in guidance in Hindi',
    (tester) async {
      get('evaluations/7/', _evaluation);
      var postCalls = 0;
      when(
        () => repository.request(
          'evaluations/7/',
          data: any(named: 'data'),
          language: any(named: 'language'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async {
        postCalls++;
        if (postCalls == 1) {
          throw ApiError(
            statusCode: 401,
            code: 'authentication_retry_required',
            message: 'Your sign-in was renewed. Check the current status before trying your action again.',
          );
        }
        if (postCalls == 2) {
          throw ApiError(
            statusCode: 400,
            message: 'अमान्य इनपुट।',
            details: {
              'remarks': ['Enter clearer evidence.'],
            },
          );
        }
        if (postCalls == 3) {
          throw ApiError(statusCode: 403, message: 'Forbidden');
        }
        throw ApiError(
          statusCode: 401,
          message: 'Your session has ended. Sign in again to continue.',
        );
      });
      await launch(tester, '/workspace/performance/7', language: 'hi');
      await tester.tap(find.text('मूल्यांकन संपादित करें'));
      await tester.pumpAndSettle();
      Future<void> tapSaveDraft() async {
        final saveDraft = find.widgetWithText(OutlinedButton, 'ड्राफ्ट सहेजें');
        await Scrollable.ensureVisible(
          tester.element(saveDraft),
          alignment: 0.5,
        );
        await tester.pumpAndSettle();
        await tester.tap(saveDraft);
        await tester.pumpAndSettle();
      }

      await tapSaveDraft();
      expect(postCalls, 1);
      expect(
        find.text(
          'आपका साइन-इन नवीनीकृत हो गया है। अपनी कार्रवाई फिर से करने से पहले वर्तमान स्थिति जांचें।',
        ),
        findsOneWidget,
      );
      expect(find.text('वर्तमान स्थिति फिर से लोड करें'), findsOneWidget);

      await tapSaveDraft();
      expect(postCalls, 2);
      expect(find.text('Enter clearer evidence.'), findsOneWidget);

      await tapSaveDraft();
      expect(postCalls, 3);
      expect(
        find.text(
          'आपको कार्य-प्रदर्शन से जुड़ी यह कार्रवाई करने की अनुमति नहीं है।',
        ),
        findsOneWidget,
      );

      await tapSaveDraft();
      expect(postCalls, 4);
      expect(
        find.text(
          'आपका सत्र समाप्त हो गया है। जारी रखने के लिए फिर से साइन इन करें।',
        ),
        findsOneWidget,
      );
      expect(
        find.text('अपने बदलाव फिर से आज़माने से पहले फिर से साइन इन करें।'),
        findsOneWidget,
      );
      final signInAuth = ProviderScope.containerOf(
        tester.element(find.text('साइन इन')),
      ).read(authControllerProvider.notifier) as ManagementTestAuth;
      await tester.tap(find.text('साइन इन'));
      await tester.pumpAndSettle();
      expect(signInAuth.loggedOut, isTrue);
      expect(signInAuth.state, isA<AuthUnauthenticated>());
    },
  );

  testWidgets(
    'genuine missing record 404 renders unavailable message without pagination reset',
    (tester) async {
      when(
        () => repository.request(
          'needs/999/',
          query: any(named: 'query'),
          language: any(named: 'language'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenThrow(ApiError(statusCode: 404, message: 'Not found.'));
      await launch(tester, '/workspace/training-needs/999');
      expect(
        find.text('This performance record is no longer available.'),
        findsOneWidget,
      );
    },
  );

  testWidgets(
    'evaluation creation explains when selected employee has no competency targets',
    (tester) async {
      get('subjects/', {
        'results': [
          {
            ..._employee,
            'job_role': 'Operator',
            'has_competency_targets': false,
          },
        ],
        'next': null,
      });
      get('evaluations/', {
        'results': const <PerformanceJson>[],
        'next': null,
        'can_create': true,
      });
      await launch(tester, '/workspace/performance');
      await tester.tap(find.text('Create evaluation'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Select employee'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Sample Employee · GN-03'));
      await tester.pumpAndSettle();
      expect(
        find.text(
          'Sample Employee · GN-03 has no active competency targets for the Operator job role.',
        ),
        findsOneWidget,
      );
    },
  );
}
