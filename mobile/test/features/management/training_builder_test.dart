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
import 'package:training_app/features/management/domain/models/management_models.dart';

import 'management_fixtures.dart';

class _Repository extends Mock implements ManagementRepository {}

const _role = {
  'training_builder',
  'training.view_trainingversion',
  'training.view_training',
  'training.change_trainingversion',
};
const _path = '/workspace/training/builder/20';
const _api = 'versions/20/builder/';

void main() {
  late _Repository repository;

  setUpAll(() => registerFallbackValue(CancelToken()));
  setUp(() => repository = _Repository());

  void read(String path, Map<String, dynamic> data) {
    when(
      () => repository.builderRequest(
        path,
        page: any(named: 'page'),
        language: any(named: 'language'),
        cancelToken: any(named: 'cancelToken'),
      ),
    ).thenAnswer((_) async => data);
  }

  Future<void> launch(
    WidgetTester tester,
    String path, {
    Set<String> capabilities = _role,
    String locale = 'en',
  }) async {
    await tester.binding.setSurfaceSize(const Size(850, 1450));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final container = ProviderContainer(
      overrides: [
        authControllerProvider.overrideWith(
          () => ManagementTestAuth(
            managementIdentity(capabilities: capabilities),
          ),
        ),
        managementRepositoryProvider.overrideWithValue(repository),
      ],
    );
    addTearDown(container.dispose);
    final router = container.read(appRouterProvider)..go(path);
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp.router(
          routerConfig: router,
          locale: Locale(locale),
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
    'physical version uses builder actions without digital curriculum',
    (tester) async {
      when(
        () => repository.versionDetail(
          20,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => ManagedVersionDetail.fromJson({
          ...managedVersionDetailJson(id: 20),
          'delivery_type': 'PHYSICAL',
        }),
      );
      read(_api, {
        'status': 'DRAFT',
        'delivery_type': 'PHYSICAL',
        'can_publish': true,
        'can_edit': true,
        'can_configure_checklist': true,
        'checklist_count': 1,
      });
      await launch(tester, '/workspace/training/versions/20', locale: 'hi');
      expect(
        find.text('पाठ्यक्रम और प्रशिक्षण पद्धति की सेटिंग'),
        findsOneWidget,
      );
      expect(find.text('व्यावहारिक जाँच सूची तय करें'), findsOneWidget);
      expect(find.text('Curriculum structure'), findsNothing);
      expect(find.text('Publish version'), findsNothing);
    },
  );

  testWidgets('readiness blocks publish using server issues', (tester) async {
    read('${_api}readiness/', {
      'ready': false,
      'issues': [
        {
          'section': 'curriculum',
          'messages': ['Enter physical training instructions.'],
        },
      ],
    });
    await launch(tester, '$_path/readiness');
    expect(
      find.text('Complete these checks before publishing.'),
      findsOneWidget,
    );
    expect(find.text('Enter physical training instructions.'), findsOneWidget);
    expect(find.text('Publish training'), findsNothing);
  });

  testWidgets('builder preview displays saved required and optional quizzes', (
    tester,
  ) async {
    read('${_api}preview/', {
      'title': 'Training preview',
      'description': '',
      'learning_objectives': '',
      'delivery_type': 'DIGITAL',
      'modules': [
        {
          'title': 'Module 1',
          'description': '',
          'lessons': [],
          'quiz': {
            'title': 'Required quiz',
            'is_required': true,
            'questions': [],
          },
        },
        {
          'title': 'Module 2',
          'description': '',
          'lessons': [],
          'quiz': {
            'title': 'Optional quiz',
            'is_required': false,
            'questions': [],
          },
        },
      ],
      'final_assessment': null,
    });
    await launch(tester, '$_path/preview');
    await tester.tap(find.text('Module 1'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Module 2'));
    await tester.pumpAndSettle();
    expect(find.text('Required quiz'), findsOneWidget);
    expect(find.text('Optional quiz'), findsOneWidget);
    expect(find.text('Required'), findsOneWidget);
    expect(find.text('Optional'), findsOneWidget);
  });

  for (final recovery in [true, false]) {
    testWidgets(
      'publish sends the reviewed revision and handles 401 recovery=$recovery',
      (tester) async {
        final revision = 'a' * 64;
        read('${_api}readiness/', {
          'ready': true,
          'issues': [],
          'publication_revision': revision,
        });
        final message =
            'Your sign-in was renewed. Check the current status before trying your action again.';
        when(
          () => repository.builderRequest(
            '${_api}publish/',
            method: 'POST',
            data: {'publication_revision': revision},
            cancelToken: any(named: 'cancelToken'),
            language: any(named: 'language'),
          ),
        ).thenThrow(
          ApiError(
            statusCode: 401,
            code: recovery
                ? 'authentication_retry_required'
                : 'token_not_valid',
            message: message,
          ),
        );
        await launch(tester, '$_path/readiness');
        await tester.tap(find.text('Publish training'));
        await tester.pumpAndSettle();
        await tester.tap(
          find.widgetWithText(FilledButton, 'Publish training').last,
        );
        await tester.pumpAndSettle();
        verify(
          () => repository.builderRequest(
            '${_api}publish/',
            method: 'POST',
            data: {'publication_revision': revision},
            cancelToken: any(named: 'cancelToken'),
            language: any(named: 'language'),
          ),
        ).called(1);
        if (recovery) {
          expect(find.text(message), findsOneWidget);
          final publish = tester.widget<FilledButton>(
            find.widgetWithText(FilledButton, 'Publish training'),
          );
          expect(publish.onPressed, isNull);
          await tester.tap(find.text('Reload current status'));
          await tester.pumpAndSettle();
          verify(
            () => repository.builderRequest(
              '${_api}readiness/',
              page: any(named: 'page'),
              language: any(named: 'language'),
              cancelToken: any(named: 'cancelToken'),
            ),
          ).called(greaterThanOrEqualTo(2));
          verifyNever(
            () => repository.builderRequest(
              '${_api}publish/',
              method: 'POST',
              data: any(named: 'data'),
              cancelToken: any(named: 'cancelToken'),
              language: any(named: 'language'),
            ),
          );
        } else {
          expect(
            find.text('Your session has ended. Sign in again to continue.'),
            findsOneWidget,
          );
          expect(find.text('Sign in'), findsOneWidget);
          expect(find.text('Reload current status'), findsNothing);
        }
      },
    );
  }

  testWidgets(
    'switching a draft from digital to hybrid shows physical fields and saves without a readiness gate',
    (tester) async {
      read(_api, {
        'can_edit': true,
        'version_lock_token': 'draft-token',
        'settings': {
          'title': 'Safety',
          'delivery_type': 'DIGITAL',
          'physical_delivery_notes': '',
          'attendance_required': false,
          'practical_evaluation_criteria': '',
          'practical_maximum_marks': null,
          'practical_passing_marks': null,
        },
      });
      when(
        () => repository.builderRequest(
          _api,
          method: 'PATCH',
          data: any(named: 'data'),
          cancelToken: any(named: 'cancelToken'),
          language: any(named: 'language'),
        ),
      ).thenAnswer((_) async => {});
      await launch(tester, '$_path/settings');
      expect(find.text('Physical training instructions'), findsNothing);
      await tester.tap(find.text('Digital'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Hybrid').last);
      await tester.pumpAndSettle();
      expect(find.text('Physical training instructions'), findsOneWidget);
      await tester.ensureVisible(find.text('Save changes'));
      await tester.tap(find.text('Save changes'));
      await tester.pumpAndSettle();
      verify(
        () => repository.builderRequest(
          _api,
          method: 'PATCH',
          data: {
            'version_lock_token': 'draft-token',
            'version': {'delivery_type': 'HYBRID'},
          },
          cancelToken: any(named: 'cancelToken'),
          language: any(named: 'language'),
        ),
      ).called(1);
    },
  );

  testWidgets('translation reviewer can see approval without an editor', (
    tester,
  ) async {
    read('${_api}translation/', {
      'status': 'DRAFT',
      'revision': 2,
      'source_digest': 'digest',
      'complete': true,
      'can_edit': false,
      'can_approve': true,
      'rows': [
        {'label': 'Training title', 'source': 'Safety', 'text': 'सुरक्षा'},
      ],
    });
    await launch(
      tester,
      '$_path/translation',
      capabilities: {'training_builder'},
      locale: 'hi',
    );
    expect(find.text('हिन्दी अनुवाद स्वीकृत करें'), findsOneWidget);
    expect(find.textContaining('सुरक्षा'), findsOneWidget);
    expect(find.byType(TextFormField), findsNothing);
  });

  testWidgets(
    'actor without builder capability cannot open a direct configuration route',
    (tester) async {
      await launch(
        tester,
        '$_path/feedback',
        capabilities: {'management_workspace'},
      );
      expect(find.text('Configure feedback'), findsNothing);
      verifyNever(
        () => repository.builderRequest(
          any(),
          page: any(named: 'page'),
          language: any(named: 'language'),
          cancelToken: any(named: 'cancelToken'),
        ),
      );
    },
  );
}
