import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/core/router/app_router.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/data/repositories/physical_session_repository.dart';

import 'management_fixtures.dart';

const _path = '/workspace/physical-sessions';
const _version = {
  'id': 31,
  'title': 'Safety workshop',
  'number': 2,
  'delivery_type': 'PHYSICAL',
};
const _trainer = {'id': 10, 'name': 'Assigned trainer'};
const _session = {
  'id': 7,
  'version': _version,
  'trainer': _trainer,
  'scheduled_at': '2026-12-12T12:00:00+05:30',
  'ends_at': null,
  'status': 'SCHEDULED',
  'location': 'Workshop',
  'instructions': '',
  'remarks': '',
  'attendance_required': true,
  'practical_required': false,
  'participant_count': 1,
  'attendance_outstanding': 1,
  'practical_outstanding': 0,
  'overlap_count': 0,
};

class _SessionRepository implements PhysicalSessionRepository {
  final calls = <(String, String, Map<String, Object?>?)>[];
  bool present = false;

  PhysicalJson _page(List<PhysicalJson> rows) => {
    'results': rows,
    'next': null,
  };

  @override
  Future<PhysicalJson> request(
    String path, {
    String method = 'GET',
    Map<String, Object>? query,
    Map<String, Object?>? data,
    String? language,
    CancelToken? cancelToken,
  }) async {
    calls.add((path, method, data));
    return switch (path) {
      '' => _page([_session]),
      'versions/' => _page([_version]),
      'trainers/' when query?['training_version_id'] == 31 => _page([_trainer]),
      '7/' => _session,
      '7/participants/' => _page([
        {
          'id': 25,
          'employee_name': 'Test employee',
          'employee_code': 'GN-25',
          'attendance': present ? 'PRESENT' : 'NOT_RECORDED',
          'can_record_attendance': true,
        },
      ]),
      '7/participants/25/attendance/' => _saveAttendance(data),
      _ => throw StateError('Unexpected physical session path $path'),
    };
  }

  PhysicalJson _saveAttendance(Map<String, Object?>? data) {
    present = data?['attendance'] == 'PRESENT';
    return {'id': 25, 'attendance': 'PRESENT'};
  }
}

void main() {
  late _SessionRepository repository;

  setUp(() => repository = _SessionRepository());

  Future<void> launch(
    WidgetTester tester,
    String path,
    Set<String> grants, {
    String locale = 'en',
  }) async {
    await tester.binding.setSurfaceSize(const Size(850, 1250));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final container = ProviderContainer(
      overrides: [
        authControllerProvider.overrideWith(
          () => ManagementTestAuth(
            managementIdentity(
              capabilities: {'management_workspace', ...grants},
            ),
          ),
        ),
        physicalSessionRepositoryProvider.overrideWithValue(repository),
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

  test(
    'parses pinned version, status and offset and serializes local time as UTC',
    () {
      final detail = PhysicalSession.fromJson(_session);
      expect(detail.version['id'], 31);
      expect(detail.starts.toUtc(), DateTime.utc(2026, 12, 12, 6, 30));
      expect(detail.ends, isNull);
      expect(detail.status, 'SCHEDULED');
      expect(detail.allows('reschedule'), isFalse);
      expect(
        physicalScheduleFields(
          trainerId: 10,
          starts: detail.starts,
          location: ' Workshop ',
        ),
        {
          'trainer_id': 10,
          'scheduled_at': '2026-12-12T06:30:00.000Z',
          'ends_at': null,
          'location': 'Workshop',
          'instructions': '',
          'remarks': '',
        },
      );
    },
  );

  testWidgets(
    'roleless trainer sees Workspace entry and Hindi session list without scheduling',
    (tester) async {
      await launch(tester, '/workspace', {'physical_sessions'}, locale: 'hi');
      final entry = find.text('प्रत्यक्ष प्रशिक्षण सत्र');
      expect(entry, findsOneWidget);
      await tester.ensureVisible(entry);
      await tester.tap(entry);
      await tester.pumpAndSettle();
      expect(find.text('आगामी और खुले सत्र'), findsOneWidget);
      expect(find.text('सत्र निर्धारित करें'), findsNothing);
      expect(find.text('Safety workshop'), findsOneWidget);
    },
  );

  testWidgets('direct scheduling URL requires scheduling capability', (
    tester,
  ) async {
    await launch(tester, '$_path/new', {'physical_sessions'});
    expect(find.text('Schedule a session'), findsNothing);
    expect(find.byType(TextFormField), findsNothing);
    expect(repository.calls, isEmpty);
  });

  testWidgets(
    'scheduler selects an exact version before loading eligible trainers',
    (tester) async {
      await launch(tester, '$_path/new', {
        'physical_sessions',
        'schedule_physical_sessions',
      });
      await tester.tap(find.text('Training version'));
      await tester.pumpAndSettle();
      await tester.tap(find.textContaining('Safety workshop'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Trainer'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Assigned trainer'));
      await tester.pumpAndSettle();
      expect(find.text('Assigned trainer'), findsOneWidget);
      expect(
        repository.calls.map((call) => call.$1),
        containsAllInOrder(['versions/', 'trainers/']),
      );
    },
  );

  testWidgets(
    'sends attendance only after confirmation and reloads the roster',
    (tester) async {
      await launch(tester, '$_path/7', {
        'physical_sessions',
        'record_physical_attendance',
      });
      expect(find.text('Attendance: Not recorded'), findsOneWidget);
      expect(find.text('Cancel session'), findsNothing);
      await tester.tap(find.text('Mark present'));
      await tester.pumpAndSettle();
      expect(repository.calls.where((call) => call.$2 == 'POST'), isEmpty);
      await tester.tap(find.text('Save attendance'));
      await tester.pumpAndSettle();
      final write = repository.calls.singleWhere((call) => call.$2 == 'POST');
      expect(write.$1, '7/participants/25/attendance/');
      expect(write.$3, {'attendance': 'PRESENT'});
      expect(find.text('Attendance: Present'), findsOneWidget);
      expect(find.text('Mark absent'), findsOneWidget);
    },
  );
}
