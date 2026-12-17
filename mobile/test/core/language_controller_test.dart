import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/localization/language_controller.dart';
import 'package:training_app/core/localization/language_settings.dart';
import 'package:training_app/core/network/dio_client.dart';
import 'package:training_app/core/providers/core_providers.dart';
import 'package:training_app/core/storage/secure_token_storage.dart';
import 'package:training_app/features/auth/domain/models/authenticated_identity.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';

class _LanguageAuthController extends AuthController {
  @override
  AuthState build() => AuthAuthenticated.identity(
    AuthenticatedIdentity(
      userId: 7,
      username: 'learner',
      displayName: 'Learner',
    ),
  );
}

class _TokenStorage implements SecureTokenStorage {
  @override
  Future<void> saveAccessToken(String token) async {}

  @override
  Future<String?> readAccessToken() async => 'test-access-token';

  @override
  Future<void> saveRefreshToken(String token) async {}

  @override
  Future<String?> readRefreshToken() async => null;

  @override
  Future<void> deleteTokens() async {}

  @override
  Future<void> clearAuthenticationState() async {}

  @override
  Future<void> markSessionInvalid() async {}

  @override
  Future<void> clearInvalidationMarker() async {}

  @override
  Future<bool> isSessionInvalid() async => false;
}

class _LanguageAdapter implements HttpClientAdapter {
  String storedLanguage;
  bool failSave = false;
  final requests = <RequestOptions>[];

  _LanguageAdapter({this.storedLanguage = 'en'});

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requests.add(options);
    if (options.method == 'PUT') {
      if (failSave) {
        return ResponseBody.fromString(
          '{"detail":"Preference could not be saved."}',
          500,
          headers: {
            Headers.contentTypeHeader: [Headers.jsonContentType],
          },
        );
      }
      final body = options.data;
      final data = body is Map
          ? body
          : jsonDecode(body as String) as Map<String, dynamic>;
      storedLanguage = data['language'] as String;
    }
    return ResponseBody.fromString(
      jsonEncode({'language': storedLanguage}),
      200,
      headers: {
        Headers.contentTypeHeader: [Headers.jsonContentType],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

void main() {
  late ProviderContainer container;
  late _LanguageAdapter adapter;

  setUp(() {
    adapter = _LanguageAdapter(storedLanguage: 'hi');
    final dio = Dio(BaseOptions(baseUrl: 'https://example.invalid/api/v1'));
    dio.httpClientAdapter = adapter;
    final client = ApiClient(tokenStorage: _TokenStorage(), dioOverride: dio);
    container = ProviderContainer(
      overrides: [
        authControllerProvider.overrideWith(_LanguageAuthController.new),
        apiClientProvider.overrideWithValue(client),
      ],
    );
  });

  tearDown(() => container.dispose());

  Future<void> pumpUntilPreferenceIdle(WidgetTester tester) async {
    for (var attempt = 0; attempt < 20; attempt++) {
      await tester.runAsync(
        () => Future<void>.delayed(const Duration(milliseconds: 10)),
      );
      await tester.pump(const Duration(milliseconds: 100));
      if (adapter.requests.isNotEmpty &&
          !container.read(languageControllerProvider).loading) {
        return;
      }
    }
    fail(
      'Language preference request did not finish: '
      'loading=${container.read(languageControllerProvider).loading}, '
      'requests=${adapter.requests.map((request) => request.method).toList()}.',
    );
  }

  Widget app() => UncontrolledProviderScope(
    container: container,
    child: Consumer(
      builder: (context, ref, _) {
        final language = ref.watch(languageControllerProvider);
        return MaterialApp(
          locale: language.locale,
          supportedLocales: AppLocalizations.supportedLocales,
          localizationsDelegates: const [
            AppLocalizations.delegate,
            GlobalMaterialLocalizations.delegate,
            GlobalWidgetsLocalizations.delegate,
            GlobalCupertinoLocalizations.delegate,
          ],
          home: const Scaffold(body: LanguageSettings()),
        );
      },
    ),
  );

  testWidgets(
    'loads and persists the account language while switching UI copy',
    (tester) async {
      await tester.pumpWidget(app());
      await pumpUntilPreferenceIdle(tester);

      expect(container.read(languageControllerProvider).language, 'hi');
      expect(find.text('भाषा'), findsOneWidget);

      await tester.tap(find.byType(DropdownButtonFormField<String>));
      await tester.pumpAndSettle();
      await tester.tap(find.text('English').last);
      await pumpUntilPreferenceIdle(tester);

      expect(container.read(languageControllerProvider).language, 'en');
      expect(find.text('Language'), findsOneWidget);
      expect(adapter.storedLanguage, 'en');
      expect(
        adapter.requests.map((request) => request.method),
        containsAllInOrder(['GET', 'PUT']),
      );
      expect(adapter.requests.last.data, {'language': 'en'});
      expect(
        container
            .read(apiClientProvider)
            .dio
            .options
            .headers['Accept-Language'],
        'en',
      );
    },
  );

  testWidgets(
    'failed persistence retains the previous language and reports failure',
    (tester) async {
      adapter.storedLanguage = 'en';
      adapter.failSave = true;
      await tester.pumpWidget(app());
      await pumpUntilPreferenceIdle(tester);

      await tester.tap(find.byType(DropdownButtonFormField<String>));
      await tester.pumpAndSettle();
      await tester.tap(find.text('हिन्दी').last);
      await pumpUntilPreferenceIdle(tester);

      final state = container.read(languageControllerProvider);
      expect(state.language, 'en');
      expect(state.failure, LanguageFailure.save);
      expect(adapter.storedLanguage, 'en');
      expect(
        find.text('Could not save your language preference.'),
        findsOneWidget,
      );
    },
  );
}
