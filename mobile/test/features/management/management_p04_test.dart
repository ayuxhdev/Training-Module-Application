import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:mocktail/mocktail.dart';
import 'package:training_app/core/localization/hindi_strings.dart';
import 'package:training_app/core/presentation/screens/workspace_screen.dart';
import 'package:training_app/core/router/app_router.dart';
import 'package:training_app/core/theme/app_theme.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/data/repositories/management_repository.dart';
import 'package:training_app/features/management/data/services/assignment_report_csv_service.dart';
import 'package:training_app/features/management/domain/models/management_models.dart';
import 'package:training_app/features/management/presentation/controllers/assignment_report_export_controller.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';
import 'package:training_app/features/management/presentation/models/assignment_report_view_data.dart';
import 'package:training_app/features/management/presentation/screens/assignment_report_screen.dart';
import 'package:training_app/features/management/presentation/screens/department_summary_screen.dart';
import 'package:training_app/features/management/presentation/screens/management_dashboard_screen.dart';
import 'package:training_app/features/management/presentation/screens/organization_chart_screen.dart';
import 'package:training_app/features/notifications/presentation/controllers/notification_controller.dart';

import 'management_fixtures.dart';

class _MockManagementRepository extends Mock implements ManagementRepository {}

class _ZeroUnread extends NotificationUnreadController {
  @override
  Future<int?> build() async => 0;
}

void _setTallViewport(WidgetTester tester) {
  tester.view.physicalSize = const Size(800, 1800);
  tester.view.devicePixelRatio = 1.0;
  addTearDown(() {
    tester.view.resetPhysicalSize();
    tester.view.resetDevicePixelRatio();
  });
}

void main() {
  setUpAll(() {
    registerFallbackValue(CancelToken());
    registerFallbackValue(const DashboardPeriodQuery());
    registerFallbackValue(const OrganizationChartQuery());
    registerFallbackValue(const AssignmentReportFilterQuery());
  });

  group('P04 capabilities and models', () {
    test('MD, HR, and assign-only capabilities stay strictly separated', () {
      final md = managementIdentity(
        capabilities: {
          'management_workspace',
          'company_aggregate_dashboard',
          'departmental_summary',
          'department_summary_export',
        },
      );
      expect(canViewManagementDashboard(md), isTrue);
      expect(canViewDepartmentSummary(md), isTrue);
      expect(canExportDepartmentSummary(md), isTrue);
      expect(canViewAssignmentReports(md), isFalse);
      expect(canExportAssignmentReports(md), isFalse);
      expect(canViewOrganizationChart(md), isFalse);

      final hr = managementIdentity(
        capabilities: {
          'management_workspace',
          'hr_operational_dashboard',
          'company_dashboard',
          'departmental_summary',
          'department_summary_export',
          'assignment_report',
          'assignment_report_export',
          'organization_chart',
          'organization.view_employee',
          'organization.view_company_employee_directory',
        },
      );
      expect(canViewManagementDashboard(hr), isTrue);
      expect(canViewDepartmentSummary(hr), isTrue);
      expect(canExportDepartmentSummary(hr), isTrue);
      expect(canViewAssignmentReports(hr), isTrue);
      expect(canExportAssignmentReports(hr), isTrue);
      expect(canViewOrganizationChart(hr), isTrue);
      expect(canAssignTraining(hr), isFalse);
      expect(canCreateEmployee(hr), isFalse);
      expect(canEditEmployee(hr), isFalse);
    });

    test('parses executive dashboard, department summary, and org chart JSON', () {
      final dash = ManagementDashboard.fromJson({
        ...managementDashboardJson(),
        'dashboard_mode': 'executive',
        'can_view_detailed_reports': false,
        'can_export_reports': false,
        'can_export_summary': true,
        'can_view_org_chart': false,
        'recent_failures': [],
        'incomplete_employees': [],
        'department_summaries': [
          {
            'department_id': 1,
            'department_code': 'OPS',
            'department_name': 'Operations',
            'is_active': true,
            'active_employee_count': 4,
            'total': 3,
            'assigned': 1,
            'in_progress': 1,
            'completed': 1,
            'cancelled': 0,
            'overdue': 1,
            'eligible': 3,
            'completion_percent': 33.3,
          },
        ],
      });
      expect(dash.isExecutive, isTrue);
      expect(dash.departmentSummaries.single.departmentCode, 'OPS');

      final chart = OrganizationChartData.fromJson({
        'scope': 'company',
        'include_inactive': false,
        'can_include_inactive': true,
        'total_nodes': 1,
        'departments': [
          {'id': 1, 'code': 'OPS', 'name': 'Operations'},
        ],
        'roots': [
          {
            'id': 10,
            'employee_code': 'E10',
            'display_name': 'Lead',
            'designation': 'Head',
            'department': {'id': 1, 'code': 'OPS', 'name': 'Operations'},
            'job_role': {'id': 1, 'code': 'MGR', 'name': 'Manager'},
            'is_active': true,
            'direct_report_count': 0,
            'descendant_count': 0,
            'can_view_profile': false,
            'children': [],
          },
        ],
      });
      expect(chart.isCompany, isTrue);
      expect(chart.roots.single.canViewProfile, isFalse);
    });

    test('hindiStrings includes P04 labels', () {
      expect(hindiStrings['Executive dashboard'], isNotEmpty);
      expect(hindiStrings['Department summary'], isNotEmpty);
      expect(hindiStrings['Organization chart'], isNotEmpty);
      expect(hindiStrings['Period filter'], isNotEmpty);
    });
  });

  group('P04 routing and widget separation', () {
    testWidgets('MD workspace and router hide detailed reports and org chart', (tester) async {
      _setTallViewport(tester);
      final repo = _MockManagementRepository();
      final auth = ManagementTestAuth(
        managementIdentity(
          capabilities: {
            'management_workspace',
            'company_aggregate_dashboard',
            'departmental_summary',
            'department_summary_export',
          },
        ),
      );
      final container = ProviderContainer(
        overrides: [
          authControllerProvider.overrideWith(() => auth),
          managementRepositoryProvider.overrideWithValue(repo),
          notificationUnreadCountProvider.overrideWith(_ZeroUnread.new),
        ],
      );
      addTearDown(container.dispose);

      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp(
            theme: AppTheme.lightTheme,
            home: const WorkspaceScreen(),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('Executive dashboard'), findsOneWidget);
      expect(find.text('Department summary'), findsOneWidget);
      expect(find.text('Assignment reports'), findsNothing);
      expect(find.text('Organization chart'), findsNothing);
      expect(find.text('Employee directory'), findsNothing);

      final router = container.read(appRouterProvider);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp.router(
            routerConfig: router,
            theme: AppTheme.lightTheme,
          ),
        ),
      );
      await tester.pumpAndSettle();
      router.go('/workspace/org-chart');
      await tester.pumpAndSettle();
      expect(router.state.matchedLocation, '/workspace');
    });

    testWidgets('Executive dashboard hides failures and shows departmental summary', (tester) async {
      _setTallViewport(tester);
      final repo = _MockManagementRepository();
      final auth = ManagementTestAuth(
        managementIdentity(
          capabilities: {
            'management_workspace',
            'company_aggregate_dashboard',
            'departmental_summary',
            'department_summary_export',
          },
        ),
      );
      when(() => repo.dashboard(cancelToken: any(named: 'cancelToken'))).thenAnswer(
        (_) async => ManagementDashboard.fromJson({
          ...managementDashboardJson(),
          'dashboard_mode': 'executive',
          'can_view_detailed_reports': false,
          'can_export_reports': false,
          'can_export_summary': true,
          'can_view_org_chart': false,
          'recent_failures': [],
          'incomplete_employees': [],
          'department_summaries': [
            {
              'department_id': 1,
              'department_code': 'OPS',
              'department_name': 'Operations',
              'is_active': true,
              'active_employee_count': 4,
              'total': 3,
              'assigned': 1,
              'in_progress': 1,
              'completed': 1,
              'cancelled': 0,
              'overdue': 1,
              'eligible': 3,
              'completion_percent': 33.3,
            },
          ],
        }),
      );

      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            authControllerProvider.overrideWith(() => auth),
            managementRepositoryProvider.overrideWithValue(repo),
            notificationUnreadCountProvider.overrideWith(_ZeroUnread.new),
          ],
          child: MaterialApp(
            theme: AppTheme.lightTheme,
            home: const ManagementDashboardScreen(),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('Executive dashboard'), findsOneWidget);
      expect(find.text('Operations (OPS)'), findsOneWidget);
      expect(find.text('Export summary CSV'), findsOneWidget);
      expect(find.text('Recent assessment failures'), findsNothing);
    });

    testWidgets('DepartmentSummaryScreen hides export icon when summary export missing', (tester) async {
      _setTallViewport(tester);
      final repo = _MockManagementRepository();
      final auth = ManagementTestAuth(
        managementIdentity(
          capabilities: {
            'management_workspace',
            'company_aggregate_dashboard',
            'departmental_summary',
          },
        ),
      );
      when(
        () => repo.departmentSummary(
          periodQuery: any(named: 'periodQuery'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => DepartmentSummaryPage.fromJson({
          'scope': 'company',
          'is_aggregate_only': true,
          'can_export_summary': false,
          'metrics': managementDashboardJson()['metrics'],
          'results': [
            {
              'department_id': 1,
              'department_code': 'OPS',
              'department_name': 'Operations',
              'is_active': true,
              'active_employee_count': 4,
              'total': 3,
              'assigned': 1,
              'in_progress': 1,
              'completed': 1,
              'cancelled': 0,
              'overdue': 1,
              'eligible': 3,
              'completion_percent': 33.3,
            },
          ],
        }),
      );

      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            authControllerProvider.overrideWith(() => auth),
            managementRepositoryProvider.overrideWithValue(repo),
            notificationUnreadCountProvider.overrideWith(_ZeroUnread.new),
          ],
          child: MaterialApp(
            theme: AppTheme.lightTheme,
            home: const DepartmentSummaryScreen(),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('Operations (OPS)'), findsOneWidget);
      expect(find.byTooltip('Export CSV'), findsNothing);
    });

    testWidgets('OrganizationChartScreen respects inactive toggle visibility', (tester) async {
      _setTallViewport(tester);
      final repo = _MockManagementRepository();
      final auth = ManagementTestAuth(
        managementIdentity(
          team: true,
          capabilities: {
            'personal_learning',
            'team_workspace',
            'organization_chart',
          },
        ),
      );
      when(
        () => repo.organizationChart(
          query: any(named: 'query'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => OrganizationChartData.fromJson({
          'scope': 'team',
          'include_inactive': false,
          'can_include_inactive': false,
          'total_nodes': 1,
          'departments': [
            {'id': 1, 'code': 'OPS', 'name': 'Operations'},
          ],
          'roots': [
            {
              'id': 2,
              'employee_code': 'MGR',
              'display_name': 'Manager Root',
              'designation': 'Lead',
              'department': {'id': 1, 'code': 'OPS', 'name': 'Operations'},
              'job_role': {'id': 1, 'code': 'OP', 'name': 'Operator'},
              'is_active': true,
              'direct_report_count': 0,
              'descendant_count': 0,
              'can_view_profile': false,
              'children': [],
            },
          ],
        }),
      );

      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            authControllerProvider.overrideWith(() => auth),
            managementRepositoryProvider.overrideWithValue(repo),
            notificationUnreadCountProvider.overrideWith(_ZeroUnread.new),
          ],
          child: MaterialApp(
            theme: AppTheme.lightTheme,
            home: const OrganizationChartScreen(),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('Manager Root'), findsOneWidget);
      expect(find.text('Show inactive employees'), findsNothing);
    });

    testWidgets('AssignmentReportScreen hides Export CSV when export permission missing', (tester) async {
      final repo = _MockManagementRepository();
      final auth = ManagementTestAuth(
        managementIdentity(
          capabilities: {
            'management_workspace',
            'company_dashboard',
            'assignment_report',
          },
        ),
      );
      when(
        () => repo.assignmentReport(
          query: any(named: 'query'),
          cancelToken: any(named: 'cancelToken'),
        ),
      ).thenAnswer(
        (_) async => const AssignmentReportPageViewData(
          items: [],
          count: 0,
          page: 1,
          pageSize: 20,
          hasMore: false,
        ),
      );
      when(
        () => repo.assignmentReportFilterOptions(cancelToken: any(named: 'cancelToken')),
      ).thenAnswer((_) async => const AssignmentReportFilterOptionsViewData());

      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            authControllerProvider.overrideWith(() => auth),
            managementRepositoryProvider.overrideWithValue(repo),
            notificationUnreadCountProvider.overrideWith(_ZeroUnread.new),
          ],
          child: MaterialApp(
            theme: AppTheme.lightTheme,
            home: const AssignmentReportScreen(),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.byTooltip('Export CSV'), findsNothing);
    });
  });

  group('P04 export permission boundary in controller', () {
    test('blocks assignment export without assignment_report_export capability', () async {
      final repo = _MockManagementRepository();
      final auth = ManagementTestAuth(
        managementIdentity(
          team: true,
          capabilities: {'personal_learning', 'team_workspace', 'assignment_report'},
        ),
      );
      final container = ProviderContainer(
        overrides: [
          authControllerProvider.overrideWith(() => auth),
          managementRepositoryProvider.overrideWithValue(repo),
          reportFileSaverProvider.overrideWithValue(const PlatformReportFileSaver()),
        ],
      );
      addTearDown(container.dispose);

      await container
          .read(assignmentReportExportControllerProvider.notifier)
          .exportReport(const AssignmentReportFilterQuery());
      expect(
        container.read(assignmentReportExportControllerProvider),
        isA<AssignmentReportExportError>(),
      );
      verifyNever(
        () => repo.downloadAssignmentReportCsv(
          query: any(named: 'query'),
          cancelToken: any(named: 'cancelToken'),
        ),
      );
    });
  });
}
