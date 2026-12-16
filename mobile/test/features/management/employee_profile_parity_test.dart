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
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/data/repositories/management_repository.dart';
import 'package:training_app/features/management/domain/models/management_models.dart';
import 'package:training_app/features/management/presentation/screens/employee_creation_form_screen.dart';
import 'package:training_app/features/management/presentation/screens/employee_profile_form_screen.dart';
import 'package:training_app/features/management/presentation/screens/organization_chart_screen.dart';
import 'package:training_app/features/management/presentation/screens/organization_screens.dart';
import 'package:training_app/features/management/presentation/widgets/employee_deactivation_action.dart';
import 'package:training_app/features/management/presentation/widgets/employee_form_fields.dart';
import 'package:training_app/features/management/presentation/widgets/employee_login_dialog.dart';

import 'management_fixtures.dart';

class _Repository extends Mock implements ManagementRepository {}

Widget app(Widget child, {String language = 'en'}) => MaterialApp(
  locale: Locale(language),
  supportedLocales: AppLocalizations.supportedLocales,
  localizationsDelegates: const [
    AppLocalizations.delegate,
    ...GlobalMaterialLocalizations.delegates,
  ],
  home: Scaffold(body: child),
);

void main() {
  setUpAll(() {
    registerFallbackValue(CancelToken());
    registerFallbackValue(const OrganizationChartQuery());
    registerFallbackValue(DirectoryEmployee.fromJson(employeeDetailJson(1)));
  });

  testWidgets('Hindi choices support searching by the displayed name', (
    tester,
  ) async {
    int? selected;
    await tester.pumpWidget(
      app(
        SearchableEmployeeChoice(
          initialValue: null,
          decoration: const InputDecoration(labelText: 'Department'),
          items: const [
            DropdownMenuItem(value: 1, child: Text('Warehouse')),
            DropdownMenuItem(value: 2, child: Text('Quality')),
          ],
          onChanged: (value) => selected = value,
        ),
        language: 'hi',
      ),
    );
    await tester.tap(find.byTooltip('विकल्प खोजें'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), 'quality');
    await tester.pumpAndSettle();
    expect(find.widgetWithText(ListTile, 'Warehouse'), findsNothing);
    await tester.tap(find.widgetWithText(ListTile, 'Quality'));
    await tester.pumpAndSettle();
    expect(selected, 2);
  });

  testWidgets('editing one private field omits age and untouched records', (
    tester,
  ) async {
    final profile = EmployeePrivateProfile.fromJson({
      'date_of_birth': '1995-04-05',
      'age': 31,
      'personal_phone': '123',
      'personal_email': 'name@example.test',
      'qualifications': [
        {'id': 19, 'kind': 'EDUCATION', 'title': 'Diploma'},
      ],
    });
    ProfileFields result = {};
    await tester.pumpWidget(
      app(
        SingleChildScrollView(
          child: EmployeePrivateFields(
            initial: profile.editableFields,
            enabled: true,
            onChanged: (value) => result = value,
          ),
        ),
      ),
    );
    expect(profile.age, 31);
    expect(profile.editableFields.containsKey('age'), isFalse);
    await tester.enterText(find.widgetWithText(TextFormField, '123'), '456');
    expect(result, {'personal_phone': '456'});
    await tester.tap(find.byTooltip('Remove profile record'));
    await tester.pumpAndSettle();
    expect(result, {
      'personal_phone': '456',
      'qualifications': [
        {'id': 19, 'delete': true},
      ],
    });
  });

  testWidgets(
    'account creation submits after confirmation without credentials',
    (tester) async {
      final repository = _Repository();
      when(
        () => repository.employeeLoginRequest(
          7,
          'create',
          data: any(named: 'data'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async => {'employee_id': 7, 'login_status': 'INACTIVE'});
      final employee = DirectoryEmployee.fromJson(employeeDetailJson(7));
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            authControllerProvider.overrideWith(
              () => ManagementTestAuth(
                managementIdentity(capabilities: {'manage_employee_login'}),
              ),
            ),
            managementRepositoryProvider.overrideWithValue(repository),
          ],
          child: app(
            Builder(
              builder: (context) => TextButton(
                onPressed: () => showDialog<void>(
                  context: context,
                  builder: (_) => EmployeeLoginDialog(employee: employee),
                ),
                child: const Text('Open'),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.text('Open'));
      await tester.pumpAndSettle();
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Username'),
        'new.employee',
      );
      await tester.ensureVisible(find.text('Create login account'));
      await tester.tap(find.text('Create login account'));
      await tester.pumpAndSettle();
      verifyNever(
        () => repository.employeeLoginRequest(
          7,
          'create',
          data: any(named: 'data'),
          cancelToken: any(named: 'cancelToken'),
        ),
      );
      await tester.tap(find.text('Confirm'));
      await tester.pumpAndSettle();
      verify(
        () => repository.employeeLoginRequest(
          7,
          'create',
          data: {
            'confirm': true,
            'username': 'new.employee',
            'first_name': '',
            'last_name': '',
            'email': '',
          },
          cancelToken: any(named: 'cancelToken'),
        ),
      ).called(1);
    },
  );

  testWidgets(
    'private profile and employee edit grants cannot open login administration',
    (tester) async {
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            authControllerProvider.overrideWith(
              () => ManagementTestAuth(
                managementIdentity(
                  capabilities: {
                    'edit_employee_private_profile',
                    'organization.change_employee',
                  },
                ),
              ),
            ),
          ],
          child: app(
            EmployeeLoginDialog(
              employee: DirectoryEmployee.fromJson(employeeDetailJson(7)),
            ),
          ),
        ),
      );
      expect(
        find.text('You are not authorized to manage this login account.'),
        findsOneWidget,
      );
      expect(find.text('Create login account'), findsNothing);
    },
  );

  Map<String, dynamic> fullEmployeeDetailJson(
    int id, {
    String loginStatus = 'ACTIVE',
    int reportingManagerId = 9,
  }) => {
    ...employeeDetailJson(id),
    'designation': 'Senior Technician',
    'reporting_manager_id': reportingManagerId,
    'login_status': loginStatus,
    'profile': {
      'private_profile': {
        'date_of_birth': '1992-07-14',
        'age': 34,
        'personal_email': 'emp$id@example.test',
        'personal_phone': '9990001111',
        'qualifications': [
          {
            'id': 11,
            'kind': 'EDUCATION',
            'title': 'BSc Botany',
            'institution': 'State University',
            'year_awarded': 2015,
          },
          {
            'id': 12,
            'kind': 'PROFESSIONAL',
            'title': 'Safety Cert',
            'institution': 'Safety Board',
            'year_awarded': 2018,
          },
        ],
        'experiences': [
          {
            'id': 21,
            'employer': 'Green Nursery',
            'job_title': 'Supervisor',
            'started_on': '2016-01-10',
            'ended_on': '2019-12-31',
            'description': 'Floor supervision',
          },
          {
            'id': 22,
            'employer': 'Plant Care',
            'job_title': 'Trainee',
            'started_on': '2015-05-01',
            'ended_on': '2015-12-15',
            'description': 'Apprenticeship',
          },
        ],
      },
    },
  };

  OrganizationChartData chartFixture({
    String displayName = 'Employee 1',
    int totalNodes = 1,
  }) => OrganizationChartData.fromJson({
    'scope': 'company',
    'include_inactive': false,
    'can_include_inactive': true,
    'total_nodes': totalNodes,
    'departments': [
      {'id': 1, 'code': 'OPS', 'name': 'Operations'},
    ],
    'roots': [
      {
        'id': 1,
        'employee_code': 'EMP1',
        'display_name': displayName,
        'designation': 'Operator',
        'department': {'id': 1, 'code': 'OPS', 'name': 'Operations'},
        'job_role': {'id': 1, 'code': 'OP', 'name': 'Operator'},
        'is_active': true,
        'direct_report_count': 0,
        'descendant_count': 0,
        'can_view_profile': true,
        'children': const <Map<String, dynamic>>[],
      },
    ],
  });

  Future<void> reveal(WidgetTester tester, Finder target) async {
    final verticalScrollables = find.byWidgetPredicate(
      (w) => w is Scrollable && w.axisDirection == AxisDirection.down,
    );
    if (target.evaluate().isEmpty &&
        verticalScrollables.evaluate().isNotEmpty) {
      await tester.scrollUntilVisible(
        target,
        150,
        scrollable: verticalScrollables.last,
      );
    }
  }

  Future<void> scrollAndTap(WidgetTester tester, Finder target) async {
    await reveal(tester, target);
    await Scrollable.ensureVisible(tester.element(target), alignment: 0.5);
    await tester.pumpAndSettle();
    await tester.tap(target);
    await tester.pumpAndSettle();
  }

  testWidgets(
    'employee creation submits designation and authorized private fields, and hides them without permission',
    (tester) async {
      final repository = _Repository();
      when(
        () => repository.employeeCreationChoices(
          includeReportingManagers: any(named: 'includeReportingManagers'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async => employeeEditChoicesFixture());
      when(
        () => repository.createEmployee(
          employeeCode: any(named: 'employeeCode'),
          displayName: any(named: 'displayName'),
          departmentId: any(named: 'departmentId'),
          jobRoleId: any(named: 'jobRoleId'),
          dateJoined: any(named: 'dateJoined'),
          reportingManagerId: any(named: 'reportingManagerId'),
          designation: any(named: 'designation'),
          privateProfile: any(named: 'privateProfile'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => DirectoryEmployee.fromJson(employeeDetailJson(8)),
      );

      // Without edit_employee_private_profile, personal information stays hidden.
      await tester.pumpWidget(
        ProviderScope(
          key: UniqueKey(),
          overrides: [
            authControllerProvider.overrideWith(
              () => ManagementTestAuth(
                managementIdentity(
                  capabilities: {
                    'management_workspace',
                    'organization.add_employee',
                  },
                ),
              ),
            ),
            managementRepositoryProvider.overrideWithValue(repository),
          ],
          child: app(const EmployeeCreationFormScreen()),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('Personal information'), findsNothing);

      // With edit_employee_private_profile, designation + private profile submit cleanly.
      await tester.pumpWidget(
        ProviderScope(
          key: UniqueKey(),
          overrides: [
            authControllerProvider.overrideWith(
              () => ManagementTestAuth(
                managementIdentity(
                  capabilities: {
                    'management_workspace',
                    'organization.add_employee',
                    'edit_employee_private_profile',
                  },
                ),
              ),
            ),
            managementRepositoryProvider.overrideWithValue(repository),
          ],
          child: app(const EmployeeCreationFormScreen()),
        ),
      );
      await tester.pumpAndSettle();
      await reveal(tester, find.text('Personal information'));
      expect(find.text('Personal information'), findsOneWidget);

      await tester.enterText(
        find.widgetWithText(TextFormField, 'Employee code'),
        'EMP-88',
      );
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Display name'),
        'Asha Verma',
      );
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Designation'),
        'Lead Technician',
      );
      for (final (index, label) in [(0, 'Operations'), (1, 'Operator')]) {
        final field = find.byType(DropdownButtonFormField<int>).at(index);
        await scrollAndTap(tester, field);
        await tester.tap(find.text(label).last);
        await tester.pumpAndSettle();
      }
      await scrollAndTap(
        tester,
        find.byIcon(Icons.calendar_today_outlined).first,
      );
      await tester.tap(find.text('OK'));
      await tester.pumpAndSettle();

      await reveal(
        tester,
        find.widgetWithText(TextFormField, 'Personal email'),
      );
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Personal email'),
        'asha@example.test',
      );
      await reveal(
        tester,
        find.widgetWithText(TextFormField, 'Personal phone'),
      );
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Personal phone'),
        '+919876543210',
      );

      await scrollAndTap(tester, find.text('Add qualification'));
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Qualification title'),
        'Horticulture Diploma',
      );
      await tester.tap(find.text('Save changes'));
      await tester.pumpAndSettle();

      await scrollAndTap(tester, find.text('Add experience'));
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Employer'),
        'Botanical Works',
      );
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Job title'),
        'Specialist',
      );
      await tester.tap(
        find
            .descendant(
              of: find.byType(AlertDialog),
              matching: find.text('Choose date'),
            )
            .first,
      );
      await tester.pumpAndSettle();
      await tester.tap(find.text('OK'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Save changes'));
      await tester.pumpAndSettle();

      await scrollAndTap(
        tester,
        find.widgetWithText(FilledButton, 'Create employee'),
      );

      final captured =
          verify(
                () => repository.createEmployee(
                  employeeCode: 'EMP-88',
                  displayName: 'Asha Verma',
                  departmentId: 1,
                  jobRoleId: 1,
                  dateJoined: any(named: 'dateJoined'),
                  reportingManagerId: null,
                  designation: 'Lead Technician',
                  privateProfile: captureAny(named: 'privateProfile'),
                  cancelToken: any(named: 'cancelToken'),
                ),
              ).captured.single
              as Map<String, Object?>;
      expect(captured['personal_email'], 'asha@example.test');
      expect(captured['personal_phone'], '+919876543210');
      expect(
        (captured['qualifications'] as List).single['title'],
        'Horticulture Diploma',
      );
      expect(
        (captured['experiences'] as List).single['employer'],
        'Botanical Works',
      );
    },
  );

  for (final status in [401, 409]) {
    testWidgets(
      'employee editor preserves edits until confirmed recovery after HTTP $status',
      (tester) async {
        final repository = _Repository();
        final auth = ManagementTestAuth(
          managementIdentity(
            capabilities: {
              'management_workspace',
              'organization.view_employee',
              'organization.change_employee',
            },
          ),
        );
        final original = DirectoryEmployee.fromJson(
          employeeDetailJson(1, 'Original employee')
            ..['profile_revision'] = 'a' * 64,
        );
        final current = DirectoryEmployee.fromJson(
          employeeDetailJson(1, 'Current employee')
            ..['profile_revision'] = 'b' * 64,
        );
        when(
          () => repository.employeeEditChoices(
            employeeId: 1,
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer((_) async => employeeEditChoicesFixture(employeeId: 1));
        var profileReads = 0;
        when(
          () => repository.employee(1, cancelToken: any(named: 'cancelToken')),
        ).thenAnswer((_) async {
          profileReads++;
          if (profileReads == 1) {
            throw ApiError(message: 'Temporary load error');
          }
          return current;
        });
        var writes = 0;
        when(
          () => repository.updateEmployeeProfile(
            any(),
            displayName: any(named: 'displayName'),
            departmentId: any(named: 'departmentId'),
            jobRoleId: any(named: 'jobRoleId'),
            dateJoined: any(named: 'dateJoined'),
            updateReportingManager: any(named: 'updateReportingManager'),
            reportingManagerId: any(named: 'reportingManagerId'),
            designation: any(named: 'designation'),
            privateProfile: any(named: 'privateProfile'),
            cancelToken: any(named: 'cancelToken'),
          ),
        ).thenAnswer((_) async {
          writes++;
          throw ApiError(
            statusCode: status,
            code: status == 401
                ? 'authentication_retry_required'
                : 'profile_conflict',
            message: 'Review the saved employee profile.',
          );
        });
        await tester.binding.setSurfaceSize(const Size(720, 1150));
        addTearDown(() => tester.binding.setSurfaceSize(null));
        await tester.pumpWidget(
          ProviderScope(
            overrides: [
              authControllerProvider.overrideWith(() => auth),
              managementRepositoryProvider.overrideWithValue(repository),
            ],
            child: app(
              EmployeeProfileFormScreen(
                employeeId: 1,
                initialEmployee: original,
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
        await tester.enterText(
          find.widgetWithText(TextFormField, 'Display name'),
          'Unsaved employee',
        );
        await tester.pumpAndSettle();
        final save = find.widgetWithText(FilledButton, 'Save');
        await tester.ensureVisible(save);
        await tester.tap(save);
        await tester.pumpAndSettle();
        expect(writes, 1);
        expect(auth.loggedOut, isFalse);
        expect(tester.widget<FilledButton>(save).onPressed, isNull);

        final reload = find.widgetWithText(TextButton, 'Reload current status');
        Future<void> openReload() async {
          await tester.ensureVisible(reload);
          await tester.tap(reload);
          await tester.pumpAndSettle();
        }

        await openReload();
        await tester.tap(find.widgetWithText(TextButton, 'Keep editing'));
        await tester.pumpAndSettle();
        expect(find.text('Unsaved employee'), findsOneWidget);
        expect(profileReads, 0);

        for (var attempt = 0; attempt < 2; attempt++) {
          await openReload();
          await tester.tap(
            find.widgetWithText(FilledButton, 'Reload current status'),
          );
          await tester.pumpAndSettle();
          if (attempt == 0) {
            expect(find.text('Temporary load error'), findsOneWidget);
            expect(find.text('Unsaved employee'), findsOneWidget);
          }
        }
        expect(find.text('Current employee'), findsOneWidget);
        expect(find.text('Unsaved employee'), findsNothing);
        expect(profileReads, 2);
        expect(writes, 1);
      },
    );
  }

  testWidgets(
    'employee edit preserves untouched fields, supports record edit/delete, hides private fields without permission, and scrolls errors into view on small screens',
    (tester) async {
      final repository = _Repository();
      final detail = DirectoryEmployee.fromJson(fullEmployeeDetailJson(1));
      when(
        () => repository.employeeEditChoices(
          employeeId: 1,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async => employeeEditChoicesFixture(employeeId: 1));
      when(
        () => repository.updateEmployeeProfile(
          any(),
          displayName: any(named: 'displayName'),
          departmentId: any(named: 'departmentId'),
          jobRoleId: any(named: 'jobRoleId'),
          dateJoined: any(named: 'dateJoined'),
          updateReportingManager: any(named: 'updateReportingManager'),
          reportingManagerId: any(named: 'reportingManagerId'),
          designation: any(named: 'designation'),
          privateProfile: any(named: 'privateProfile'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenThrow(
        ApiError(
          statusCode: 400,
          message: 'Please correct the profile details.',
          details: {
            'private_profile': {
              'date_of_birth': ['Date of birth cannot be in the future.'],
            },
          },
        ),
      );

      // Without edit_employee_private_profile, private fields are not rendered even if loaded.
      await tester.pumpWidget(
        ProviderScope(
          key: UniqueKey(),
          overrides: [
            authControllerProvider.overrideWith(
              () => ManagementTestAuth(
                managementIdentity(
                  capabilities: {
                    'management_workspace',
                    'organization.view_employee',
                    'organization.change_employee',
                  },
                ),
              ),
            ),
            managementRepositoryProvider.overrideWithValue(repository),
          ],
          child: app(
            EmployeeProfileFormScreen(employeeId: 1, initialEmployee: detail),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('Personal information'), findsNothing);
      expect(find.text('BSc Botany'), findsNothing);

      // Small phone viewport with edit_employee_private_profile: edit, delete, submit error jumps top banner into view.
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);

      await tester.pumpWidget(
        ProviderScope(
          key: UniqueKey(),
          overrides: [
            authControllerProvider.overrideWith(
              () => ManagementTestAuth(
                managementIdentity(
                  capabilities: {
                    'management_workspace',
                    'organization.view_employee',
                    'organization.change_employee',
                    'edit_employee_private_profile',
                  },
                ),
              ),
            ),
            managementRepositoryProvider.overrideWithValue(repository),
          ],
          child: app(
            EmployeeProfileFormScreen(employeeId: 1, initialEmployee: detail),
          ),
        ),
      );
      await tester.pumpAndSettle();

      // Existing DOB, qualification and experience are shown.
      await reveal(tester, find.text('1992-07-14'));
      expect(find.text('1992-07-14'), findsOneWidget);
      await reveal(tester, find.text('BSc Botany'));
      expect(find.text('BSc Botany'), findsOneWidget);
      await reveal(tester, find.text('Supervisor'));
      expect(find.text('Supervisor'), findsOneWidget);

      // Edit one qualification title and delete one experience.
      await scrollAndTap(tester, find.text('BSc Botany'));
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Qualification title'),
        'MSc Botany',
      );
      await tester.tap(find.text('Save changes'));
      await tester.pumpAndSettle();

      await reveal(tester, find.text('Supervisor'));
      final removeSupervisor = find.descendant(
        of: find.widgetWithText(ListTile, 'Supervisor'),
        matching: find.byTooltip('Remove profile record'),
      );
      await scrollAndTap(tester, removeSupervisor);

      await scrollAndTap(tester, find.widgetWithText(FilledButton, 'Save'));

      // Top error banner is visible inside the 390x844 viewport after jumpTo(0) and entered edits remain.
      final errorBanner = find.text('Date of birth cannot be in the future.');
      expect(errorBanner, findsOneWidget);
      expect(tester.getTopLeft(errorBanner).dy, greaterThanOrEqualTo(0));
      expect(tester.getBottomRight(errorBanner).dy, lessThanOrEqualTo(844));
      expect(find.text('MSc Botany'), findsOneWidget);

      final capturedPrivate =
          verify(
                () => repository.updateEmployeeProfile(
                  any(),
                  displayName: any(named: 'displayName'),
                  departmentId: any(named: 'departmentId'),
                  jobRoleId: any(named: 'jobRoleId'),
                  dateJoined: any(named: 'dateJoined'),
                  updateReportingManager: false,
                  reportingManagerId: any(named: 'reportingManagerId'),
                  designation: any(named: 'designation'),
                  privateProfile: captureAny(named: 'privateProfile'),
                  cancelToken: any(named: 'cancelToken'),
                ),
              ).captured.single
              as Map<String, Object?>;
      expect(capturedPrivate.containsKey('personal_email'), isFalse);
      expect(capturedPrivate.containsKey('date_of_birth'), isFalse);
      expect(
        (capturedPrivate['qualifications'] as List).single,
        containsPair('title', 'MSc Botany'),
      );
      expect((capturedPrivate['experiences'] as List).single, {
        'id': 21,
        'delete': true,
      });
    },
  );

  testWidgets(
    'edit route without preloaded extra hydrates authoritative private fields via GoRouter',
    (tester) async {
      final repository = _Repository();
      final detail = DirectoryEmployee.fromJson(fullEmployeeDetailJson(1));
      when(() => repository.employee(1, cancelToken: any(named: 'cancelToken')))
          .thenAnswer((_) async => detail);
      when(
        () => repository.employeeEditChoices(
          employeeId: 1,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async => employeeEditChoicesFixture(employeeId: 1));

      final router = GoRouter(
        initialLocation: '/workspace/employees/1/edit',
        routes: [
          GoRoute(
            path: '/workspace/employees/:employeeId/edit',
            builder: (_, state) => EmployeeProfileFormScreen(
              employeeId: int.parse(state.pathParameters['employeeId']!),
              initialEmployee: state.extra is DirectoryEmployee
                  ? state.extra as DirectoryEmployee
                  : null,
            ),
          ),
        ],
      );
      addTearDown(router.dispose);

      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            authControllerProvider.overrideWith(
              () => ManagementTestAuth(
                managementIdentity(
                  capabilities: {
                    'management_workspace',
                    'organization.view_employee',
                    'organization.change_employee',
                    'edit_employee_private_profile',
                  },
                ),
              ),
            ),
            managementRepositoryProvider.overrideWithValue(repository),
          ],
          child: MaterialApp.router(
            routerConfig: router,
            supportedLocales: AppLocalizations.supportedLocales,
            localizationsDelegates: const [
              AppLocalizations.delegate,
              ...GlobalMaterialLocalizations.delegates,
            ],
          ),
        ),
      );
      await tester.pumpAndSettle();

      verify(
        () => repository.employee(1, cancelToken: any(named: 'cancelToken')),
      ).called(1);
      expect(
        find.widgetWithText(TextFormField, 'Senior Technician'),
        findsOneWidget,
      );
      await reveal(tester, find.text('1992-07-14'));
      expect(find.text('1992-07-14'), findsOneWidget);
      await reveal(tester, find.text('BSc Botany'));
      expect(find.text('BSc Botany'), findsOneWidget);
    },
  );

  testWidgets(
    'login linking supports search, pagination, duplicate-submit protection, and error contracts including Hindi',
    (tester) async {
      final repository = _Repository();
      final employee = DirectoryEmployee.fromJson(
        employeeDetailJson(7)..['login_status'] = 'NOT_LINKED',
      );
      final auth = ManagementTestAuth(
        managementIdentity(capabilities: {'manage_employee_login'}),
      );

      when(
        () => repository.employeeLoginRequest(
          7,
          'options',
          page: 1,
          search: '',
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => {
          'results': [
            {'id': 11, 'username': 'user.one', 'is_active': true},
          ],
          'next': '?page=2',
        },
      );
      when(
        () => repository.employeeLoginRequest(
          7,
          'options',
          page: 2,
          search: '',
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => {
          'results': [
            {'id': 12, 'username': 'user.two', 'is_active': false},
          ],
          'next': null,
        },
      );
      when(
        () => repository.employeeLoginRequest(
          7,
          'options',
          page: 1,
          search: 'target',
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => {
          'results': [
            {'id': 13, 'username': 'target.user', 'is_active': false},
          ],
          'next': null,
        },
      );

      final linkCompleter = Completer<Map<String, dynamic>>();
      when(
        () => repository.employeeLoginRequest(
          7,
          'link',
          data: {'confirm': true, 'account_id': 13},
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) => linkCompleter.future);

      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            authControllerProvider.overrideWith(() => auth),
            managementRepositoryProvider.overrideWithValue(repository),
          ],
          child: app(EmployeeLoginDialog(employee: employee)),
        ),
      );
      await tester.tap(find.text('Link an existing account'));
      await tester.pumpAndSettle();

      expect(find.text('user.one'), findsOneWidget);
      await tester.tap(find.text('Next page'));
      await tester.pumpAndSettle();
      expect(find.text('user.two'), findsOneWidget);

      await tester.enterText(
        find.widgetWithText(TextField, 'Search login accounts'),
        'target',
      );
      await tester.tap(find.byTooltip('Search login accounts'));
      await tester.pumpAndSettle();
      expect(find.text('target.user'), findsOneWidget);

      await tester.tap(find.text('target.user'));
      await tester.pumpAndSettle();
      verifyNever(
        () => repository.employeeLoginRequest(
          7,
          'link',
          data: any(named: 'data'),
          cancelToken: any(named: 'cancelToken'),
        ),
      );
      await tester.tap(find.text('Confirm'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));

      // While saving is in flight, dialog progress bar renders and close is disabled (duplicate submit blocked).
      expect(find.byType(LinearProgressIndicator), findsOneWidget);
      linkCompleter.completeError(
        ApiError(
          statusCode: 400,
          message: 'An inactive Employee cannot be linked to an active account here.',
        ),
      );
      await tester.pumpAndSettle();
      expect(
        find.text(
          'An inactive Employee cannot be linked to an active account here.',
        ),
        findsOneWidget,
      );

      // HTTP 404 & 409 messages render accurately (English + Hindi for conflict).
      when(
        () => repository.employeeLoginRequest(
          7,
          'link',
          data: {'confirm': true, 'account_id': 13},
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenThrow(
        ApiError(
          statusCode: 409,
          message: 'This account is already linked to an Employee.',
        ),
      );
      await tester.tap(find.text('target.user'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Confirm'));
      await tester.pumpAndSettle();
      expect(
        find.text('This account is already linked to an Employee.'),
        findsOneWidget,
      );

      when(
        () => repository.employeeLoginRequest(
          7,
          'create',
          data: any(named: 'data'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenThrow(ApiError(statusCode: 404, message: 'Not found'));
      await tester.tap(find.byType(SwitchListTile));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextFormField).first, 'missing.user');
      await scrollAndTap(tester, find.byType(FilledButton));
      await tester.tap(find.byType(FilledButton).last);
      await tester.pumpAndSettle();
      expect(
        find.text('This login account is no longer available.'),
        findsOneWidget,
      );

      // Hindi localization and 401 session logout.
      final hindiAuth = ManagementTestAuth(
        managementIdentity(capabilities: {'manage_employee_login'}),
      );
      await tester.pumpWidget(
        ProviderScope(
          key: UniqueKey(),
          overrides: [
            authControllerProvider.overrideWith(() => hindiAuth),
            managementRepositoryProvider.overrideWithValue(repository),
          ],
          child: app(EmployeeLoginDialog(employee: employee), language: 'hi'),
        ),
      );
      when(
        () => repository.employeeLoginRequest(
          7,
          'create',
          data: any(named: 'data'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenThrow(
        ApiError(
          statusCode: 409,
          message: 'This Employee already has an account link.',
        ),
      );
      await tester.enterText(find.byType(TextFormField).first, 'hindi.user');
      await scrollAndTap(tester, find.byType(FilledButton));
      await tester.tap(find.byType(FilledButton).last);
      await tester.pumpAndSettle();
      expect(
        find.text('कर्मचारी का लॉगिन खाता पहले से है। प्रोफ़ाइल ताज़ा करें।'),
        findsOneWidget,
      );

      // HTTP 401 on options load logs out the session cleanly.
      when(
        () => repository.employeeLoginRequest(
          7,
          'options',
          page: 1,
          search: '',
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenThrow(ApiError(statusCode: 401, message: 'Session expired'));
      await tester.tap(find.byType(SwitchListTile));
      await tester.pumpAndSettle();
      expect(hindiAuth.loggedOut, isTrue);
      expect(hindiAuth.state, isA<AuthUnauthenticated>());
    },
  );

  testWidgets(
    'directory detail shows Manage employee login only when authorized and NOT_LINKED',
    (tester) async {
      final repository = _Repository();
      when(() => repository.employee(5, cancelToken: any(named: 'cancelToken')))
          .thenAnswer(
            (_) async => DirectoryEmployee.fromJson(
              fullEmployeeDetailJson(5, loginStatus: 'NOT_LINKED'),
            ),
          );
      when(() => repository.employee(6, cancelToken: any(named: 'cancelToken')))
          .thenAnswer(
            (_) async => DirectoryEmployee.fromJson(
              fullEmployeeDetailJson(6, loginStatus: 'ACTIVE'),
            ),
          );

      // Authorized + NOT_LINKED shows the button.
      await tester.pumpWidget(
        ProviderScope(
          key: UniqueKey(),
          overrides: [
            authControllerProvider.overrideWith(
              () => ManagementTestAuth(
                managementIdentity(
                  capabilities: {
                    'management_workspace',
                    'organization.view_employee',
                    'manage_employee_login',
                  },
                ),
              ),
            ),
            managementRepositoryProvider.overrideWithValue(repository),
          ],
          child: app(const DirectoryEmployeeScreen(employeeId: 5)),
        ),
      );
      await tester.pumpAndSettle();
      await reveal(tester, find.text('Manage employee login'));
      expect(find.text('Manage employee login'), findsOneWidget);

      // Authorized + ACTIVE hides the button.
      await tester.pumpWidget(
        ProviderScope(
          key: UniqueKey(),
          overrides: [
            authControllerProvider.overrideWith(
              () => ManagementTestAuth(
                managementIdentity(
                  capabilities: {
                    'management_workspace',
                    'organization.view_employee',
                    'manage_employee_login',
                  },
                ),
              ),
            ),
            managementRepositoryProvider.overrideWithValue(repository),
          ],
          child: app(const DirectoryEmployeeScreen(employeeId: 6)),
        ),
      );
      await tester.pumpAndSettle();
      await reveal(tester, find.text('Login account'));
      expect(find.text('Manage employee login'), findsNothing);

      // Without manage_employee_login, NOT_LINKED hides the button.
      await tester.pumpWidget(
        ProviderScope(
          key: UniqueKey(),
          overrides: [
            authControllerProvider.overrideWith(
              () => ManagementTestAuth(
                managementIdentity(
                  capabilities: {
                    'management_workspace',
                    'organization.view_employee',
                  },
                ),
              ),
            ),
            managementRepositoryProvider.overrideWithValue(repository),
          ],
          child: app(const DirectoryEmployeeScreen(employeeId: 5)),
        ),
      );
      await tester.pumpAndSettle();
      await reveal(tester, find.text('Login account'));
      expect(find.text('Manage employee login'), findsNothing);
    },
  );

  testWidgets(
    'organization chart invalidates and reloads after employee creation, reporting edit, and deactivation',
    (tester) async {
      final repository = _Repository();
      var chartFetches = 0;
      when(
        () => repository.organizationChart(
          query: any(named: 'query'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async {
        chartFetches++;
        return chartFixture(displayName: 'Chart Version $chartFetches');
      });
      when(
        () => repository.employeeCreationChoices(
          includeReportingManagers: any(named: 'includeReportingManagers'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async => employeeEditChoicesFixture());
      when(
        () => repository.createEmployee(
          employeeCode: any(named: 'employeeCode'),
          displayName: any(named: 'displayName'),
          departmentId: any(named: 'departmentId'),
          jobRoleId: any(named: 'jobRoleId'),
          dateJoined: any(named: 'dateJoined'),
          reportingManagerId: any(named: 'reportingManagerId'),
          designation: any(named: 'designation'),
          privateProfile: any(named: 'privateProfile'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => DirectoryEmployee.fromJson(employeeDetailJson(2)),
      );
      when(
        () => repository.employeeEditChoices(
          employeeId: 1,
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer((_) async => employeeEditChoicesFixture(employeeId: 1));
      when(
        () => repository.updateEmployeeProfile(
          any(),
          displayName: any(named: 'displayName'),
          departmentId: any(named: 'departmentId'),
          jobRoleId: any(named: 'jobRoleId'),
          dateJoined: any(named: 'dateJoined'),
          updateReportingManager: any(named: 'updateReportingManager'),
          reportingManagerId: any(named: 'reportingManagerId'),
          designation: any(named: 'designation'),
          privateProfile: any(named: 'privateProfile'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => DirectoryEmployee.fromJson(
          fullEmployeeDetailJson(1, reportingManagerId: 2),
        ),
      );
      when(
        () => repository.deactivateEmployee(
          1,
          reason: any(named: 'reason'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => DirectoryEmployee.fromJson(employeeDetailJson(1)),
      );

      final detail = DirectoryEmployee.fromJson(fullEmployeeDetailJson(1));
      final router = GoRouter(
        initialLocation: '/chart',
        routes: [
          GoRoute(
            path: '/chart',
            builder: (context, _) => Scaffold(
              body: const OrganizationChartScreen(),
              bottomNavigationBar: Row(
                children: [
                  TextButton(
                    onPressed: () => context.push('/create'),
                    child: const Text('Go create'),
                  ),
                  TextButton(
                    onPressed: () => context.push('/edit'),
                    child: const Text('Go edit'),
                  ),
                  EmployeeDeactivationAction(employee: detail),
                ],
              ),
            ),
          ),
          GoRoute(
            path: '/create',
            builder: (_, _) => const EmployeeCreationFormScreen(),
          ),
          GoRoute(
            path: '/edit',
            builder: (_, _) => EmployeeProfileFormScreen(
              employeeId: 1,
              initialEmployee: detail,
            ),
          ),
        ],
      );
      addTearDown(router.dispose);

      tester.view.physicalSize = const Size(800, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            authControllerProvider.overrideWith(
              () => ManagementTestAuth(
                managementIdentity(
                  capabilities: {
                    'management_workspace',
                    'organization_chart',
                    'organization.view_employee',
                    'organization.add_employee',
                    'organization.change_employee',
                  },
                ),
              ),
            ),
            managementRepositoryProvider.overrideWithValue(repository),
          ],
          child: MaterialApp.router(
            routerConfig: router,
            supportedLocales: AppLocalizations.supportedLocales,
            localizationsDelegates: const [
              AppLocalizations.delegate,
              ...GlobalMaterialLocalizations.delegates,
            ],
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('Chart Version 1'), findsOneWidget);

      // 1. Push creation screen while chart remains mounted underneath; popping refreshes chart to version 2.
      await tester.tap(find.text('Go create'));
      await tester.pumpAndSettle();
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Employee code'),
        'EMP-9',
      );
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Display name'),
        'New Chart Node',
      );
      for (final (index, label) in [(0, 'Operations'), (1, 'Operator')]) {
        final field = find.byType(DropdownButtonFormField<int>).at(index);
        await scrollAndTap(tester, field);
        await tester.tap(find.text(label).last);
        await tester.pumpAndSettle();
      }
      await scrollAndTap(
        tester,
        find.byIcon(Icons.calendar_today_outlined).first,
      );
      await tester.tap(find.text('OK'));
      await tester.pumpAndSettle();
      await scrollAndTap(
        tester,
        find.widgetWithText(FilledButton, 'Create employee'),
      );
      expect(find.text('Chart Version 2'), findsOneWidget);
      ScaffoldMessenger.of(tester.element(find.byType(OrganizationChartScreen)))
          .clearSnackBars();
      await tester.pumpAndSettle();

      // 2. Push edit screen, change reporting manager, pop back -> chart refreshes to version 3.
      await tester.tap(find.text('Go edit'));
      await tester.pumpAndSettle();
      await scrollAndTap(
        tester,
        find.byType(DropdownButtonFormField<int>).at(2),
      );
      await tester.tap(find.textContaining('No reporting manager').last);
      await tester.pumpAndSettle();
      await scrollAndTap(tester, find.widgetWithText(FilledButton, 'Save'));
      expect(find.text('Chart Version 3'), findsOneWidget);

      // 3. Deactivate employee -> mounted chart refreshes to version 4.
      await tester.tap(find.byTooltip('Deactivate employee'));
      await tester.pumpAndSettle();
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Reason for deactivation'),
        'Transferred out',
      );
      await tester.tap(find.text('Deactivate'));
      await tester.pumpAndSettle();
      expect(find.text('Chart Version 4'), findsOneWidget);
    },
  );
}
