import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:mocktail/mocktail.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/data/repositories/management_repository.dart';
import 'package:training_app/features/management/domain/models/management_models.dart';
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
  setUpAll(() => registerFallbackValue(CancelToken()));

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
}
