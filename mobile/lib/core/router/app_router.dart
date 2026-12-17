import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/domain/models/authenticated_identity.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/auth/presentation/screens/login_screen.dart';
import 'package:training_app/core/presentation/screens/app_shell.dart';
import 'package:training_app/core/presentation/screens/workspace_screen.dart';
import 'package:training_app/features/management/presentation/screens/exam_review_screen.dart';
import 'package:training_app/features/management/presentation/screens/physical_sessions_screen.dart';
import 'package:training_app/features/management/presentation/screens/training_builder_screen.dart';
import 'package:training_app/features/management/presentation/screens/performance_screen.dart';
import 'package:training_app/features/management/presentation/screens/management_records_screen.dart';
import 'package:training_app/features/management/presentation/screens/management_dashboard_screen.dart';
import 'package:training_app/features/management/presentation/screens/organization_screens.dart';
import 'package:training_app/features/management/presentation/screens/organization_reference_form_screen.dart';
import 'package:training_app/features/management/presentation/screens/employee_profile_form_screen.dart';
import 'package:training_app/features/management/presentation/screens/employee_creation_form_screen.dart';
import 'package:training_app/features/management/presentation/screens/assign_training_screen.dart';
import 'package:training_app/features/management/presentation/screens/training_management_screen.dart';
import 'package:training_app/features/management/presentation/screens/training_catalog_screen.dart';
import 'package:training_app/features/management/presentation/screens/managed_training_detail_screen.dart';
import 'package:training_app/features/management/presentation/screens/managed_training_versions_screen.dart';
import 'package:training_app/features/management/presentation/screens/training_version_directory_screen.dart';
import 'package:training_app/features/management/presentation/screens/managed_version_detail_screen.dart';
import 'package:training_app/features/management/presentation/screens/training_course_form_screen.dart';
import 'package:training_app/features/management/presentation/screens/draft_version_form_screen.dart';
import 'package:training_app/features/management/presentation/screens/module_form_screen.dart';
import 'package:training_app/features/management/presentation/screens/text_lesson_form_screen.dart';
import 'package:training_app/features/management/presentation/screens/video_lesson_form_screen.dart';
import 'package:training_app/features/management/presentation/screens/assessment_form_screen.dart';
import 'package:training_app/features/management/presentation/screens/assessment_question_form_screen.dart';
import 'package:training_app/features/management/presentation/screens/managed_assessment_detail_screen.dart';
import 'package:training_app/features/management/presentation/screens/question_bank_screen.dart';
import 'package:training_app/features/management/presentation/screens/question_form_screen.dart';
import 'package:training_app/features/management/presentation/screens/question_detail_screen.dart';
import 'package:training_app/features/management/presentation/screens/question_revision_form_screen.dart';
import 'package:training_app/features/management/presentation/screens/question_revision_detail_screen.dart';
import 'package:training_app/features/management/presentation/screens/role_requirements_screen.dart';
import 'package:training_app/features/management/presentation/screens/managed_certificate_list_screen.dart';
import 'package:training_app/features/management/presentation/screens/managed_certificate_detail_screen.dart';
import 'package:training_app/features/management/presentation/screens/assignment_report_screen.dart';
import 'package:training_app/features/management/presentation/screens/audit_log_screen.dart';
import 'package:training_app/features/management/presentation/screens/department_summary_screen.dart';
import 'package:training_app/features/management/presentation/screens/organization_chart_screen.dart';
import 'package:training_app/features/management/domain/models/management_models.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';
import 'package:training_app/features/dashboard/presentation/screens/dashboard_screen.dart';
import 'package:training_app/features/development/presentation/competency_config_screen.dart';
import 'package:training_app/features/development/presentation/competency_history_screen.dart';
import 'package:training_app/features/development/presentation/development_screen.dart';
import 'package:training_app/features/development/presentation/learning_path_views.dart';
import 'package:training_app/features/learning/presentation/screens/learning_screen.dart';
import 'package:training_app/features/learning/presentation/screens/assignment_detail_screen.dart';
import 'package:training_app/features/learning/presentation/screens/module_list_screen.dart';
import 'package:training_app/features/learning/presentation/screens/lesson_list_screen.dart';
import 'package:training_app/features/learning/presentation/screens/text_lesson_screen.dart';
import 'package:training_app/features/learning/presentation/screens/video_lesson_screen.dart';
import 'package:training_app/features/profile/presentation/screens/profile_screen.dart';
import 'package:training_app/features/profile/presentation/screens/password_change_screen.dart';
import 'package:training_app/core/presentation/components/error_view.dart';
import 'package:training_app/features/assessments/presentation/screens/assessment_overview_screen.dart';
import 'package:training_app/features/assessments/presentation/screens/assessment_attempt_screen.dart';
import 'package:training_app/features/certificates/presentation/screens/certificate_list_screen.dart';
import 'package:training_app/features/certificates/presentation/screens/certificate_detail_screen.dart';
import 'package:training_app/features/notifications/presentation/screens/notification_center_screen.dart';

bool _canAccessWorkspacePath(String path, AuthenticatedIdentity identity) {
  if (path == managementAssignmentsRoute ||
      path.startsWith('$managementAssignmentsRoute/')) {
    return canViewEmployeeAssignments(identity);
  }
  if (path == managementFeedbackRoute ||
      path.startsWith('$managementFeedbackRoute/')) {
    return identity.capabilities.contains('feedback_review');
  }
  if (RegExp(r'^/workspace/(?:performance|training-needs)(?:/[1-9][0-9]*)?$')
      .hasMatch(path)) {
    return identity.capabilities.contains('performance_reviews');
  }
  if (path == '/workspace/physical-sessions/new' ||
      RegExp(r'^/workspace/physical-sessions/[1-9][0-9]*/edit$')
          .hasMatch(path)) {
    return canViewPhysicalSessions(identity) &&
        canSchedulePhysicalSessions(identity);
  }
  if (path == '/workspace/physical-sessions' ||
      RegExp(r'^/workspace/physical-sessions/[1-9][0-9]*$').hasMatch(path)) {
    return canViewPhysicalSessions(identity);
  }
  if (path == '/workspace/exam-reviews' ||
      RegExp(r'^/workspace/exam-reviews/[1-9][0-9]*$').hasMatch(path)) {
    return canReviewExaminations(identity);
  }
  if (path == '/workspace/dashboard') {
    return canViewManagementDashboard(identity);
  }
  if (path == '/workspace/certificates') {
    return canViewCertificates(identity);
  }
  if (RegExp(r'^/workspace/certificates/[1-9][0-9]*$').hasMatch(path)) {
    return canViewCertificates(identity);
  }
  if (path == '/workspace/reports/assignments') {
    return canViewAssignmentReports(identity);
  }
  if (path == '/workspace/reports/departments') {
    return canViewDepartmentSummary(identity);
  }
  if (path == '/workspace/org-chart') {
    return canViewOrganizationChart(identity);
  }
  if (path == '/workspace/audit-log') {
    return canViewAuditLogs(identity);
  }
  if (path == '/workspace/training') {
    return canManageTraining(identity);
  }
  if (path == trainingBuilderRoute ||
      RegExp(
        r'^/workspace/training/builder/[1-9][0-9]*(?:/(?:settings|translation|checklists|feedback|preview|readiness))?$',
      ).hasMatch(path)) {
    return canUseTrainingBuilder(identity);
  }
  if (path == '/workspace/training/role-requirements') {
    return canManageRoleRequirements(identity);
  }
  if (path == '/workspace/training/catalog') {
    return canViewTraining(identity);
  }
  if (path == '/workspace/training/catalog/new') {
    return canCreateTraining(identity);
  }
  if (RegExp(r'^/workspace/training/catalog/[1-9][0-9]*/edit$')
      .hasMatch(path)) {
    return canEditTraining(identity);
  }
  if (RegExp(r'^/workspace/training/catalog/[1-9][0-9]*/versions/new$')
      .hasMatch(path)) {
    return canCreateVersions(identity);
  }
  if (RegExp(r'^/workspace/training/catalog/[1-9][0-9]*/versions$')
      .hasMatch(path)) {
    return canViewVersions(identity);
  }
  if (RegExp(r'^/workspace/training/catalog/[1-9][0-9]*$').hasMatch(path)) {
    return canViewTraining(identity);
  }
  if (path == '/workspace/training/versions') {
    return canViewVersions(identity);
  }
  if (RegExp(r'^/workspace/training/versions/[1-9][0-9]*$').hasMatch(path)) {
    return canViewVersions(identity);
  }
  if (RegExp(r'^/workspace/training/versions/[1-9][0-9]*/modules/new$')
      .hasMatch(path)) {
    return canCreateModules(identity);
  }
  if (RegExp(
    r'^/workspace/training/versions/[1-9][0-9]*/modules/[1-9][0-9]*/edit$',
  ).hasMatch(path)) {
    return canEditModules(identity);
  }
  if (RegExp(
    r'^/workspace/training/versions/[1-9][0-9]*/modules/[1-9][0-9]*/lessons/new$',
  ).hasMatch(path)) {
    return canCreateLessons(identity);
  }
  if (RegExp(
    r'^/workspace/training/versions/[1-9][0-9]*/modules/[1-9][0-9]*/video-lessons/new$',
  ).hasMatch(path)) {
    return canCreateLessons(identity);
  }
  if (RegExp(
    r'^/workspace/training/versions/[1-9][0-9]*/modules/[1-9][0-9]*/lessons/[1-9][0-9]*/edit$',
  ).hasMatch(path)) {
    return canAccessLessonEditForm(identity);
  }
  if (RegExp(
    r'^/workspace/training/versions/[1-9][0-9]*/modules/[1-9][0-9]*/video-lessons/[1-9][0-9]*/edit$',
  ).hasMatch(path)) {
    return canAccessLessonEditForm(identity);
  }
  if (RegExp(r'^/workspace/training/versions/[1-9][0-9]*/assessments/new$')
      .hasMatch(path)) {
    return canCreateAssessments(identity);
  }
  if (RegExp(
    r'^/workspace/training/versions/[1-9][0-9]*/assessments/[1-9][0-9]*/edit$',
  ).hasMatch(path)) {
    return canAccessAssessmentEditForm(identity);
  }
  if (RegExp(
    r'^/workspace/training/versions/[1-9][0-9]*/assessments/[1-9][0-9]*/questions/new$',
  ).hasMatch(path)) {
    return canCreateAssessmentQuestions(identity);
  }
  if (RegExp(
    r'^/workspace/training/versions/[1-9][0-9]*/assessments/[1-9][0-9]*/questions/[1-9][0-9]*/edit$',
  ).hasMatch(path)) {
    return canAccessAssessmentQuestionEditForm(identity);
  }
  if (RegExp(
    r'^/workspace/training/versions/[1-9][0-9]*/assessments/[1-9][0-9]*$',
  ).hasMatch(path)) {
    return canViewAssessments(identity);
  }
  if (path == '/workspace/training/questions') {
    return canViewQuestions(identity);
  }
  if (path == '/workspace/training/questions/new') {
    return canCreateQuestions(identity);
  }
  if (RegExp(r'^/workspace/training/questions/[1-9][0-9]*/edit$')
      .hasMatch(path)) {
    return canAccessQuestionEditForm(identity);
  }
  if (RegExp(r'^/workspace/training/questions/[1-9][0-9]*/revisions/new$')
      .hasMatch(path)) {
    return canCreateQuestionRevisions(identity);
  }
  if (RegExp(
    r'^/workspace/training/questions/[1-9][0-9]*/revisions/[1-9][0-9]*$',
  ).hasMatch(path)) {
    return canViewQuestionRevisions(identity);
  }
  if (RegExp(r'^/workspace/training/questions/[1-9][0-9]*$').hasMatch(path)) {
    return canViewQuestions(identity);
  }
  if (path == '/workspace/employees' ||
      path.startsWith('/workspace/employees/')) {
    if (path == '/workspace/employees/new') {
      return canCreateEmployee(identity);
    }
    if (RegExp(r'^/workspace/employees/[1-9][0-9]*/edit$').hasMatch(path)) {
      return canEditEmployee(identity);
    }
    if (RegExp(r'^/workspace/employees/[1-9][0-9]*/assign$').hasMatch(path)) {
      return canAssignTraining(identity);
    }
    return identity.capabilities.contains('organization.view_employee');
  }
  for (final kind in ReferenceKind.values) {
    final base = '/workspace/${kind.path}';
    if (path == base) return identity.capabilities.contains(kind.permission);
    if (path == '$base/new') {
      return canCreateOrganizationReference(identity, kind);
    }
    if (RegExp('^${RegExp.escape(base)}/[1-9][0-9]*/edit\$').hasMatch(path)) {
      return canEditOrganizationReference(identity, kind);
    }
  }
  return false;
}

// Create a Listenable to trigger router redirects on auth state changes
class RouterNotifier extends ChangeNotifier {
  final Ref _ref;
  final String Function() currentPath;

  RouterNotifier(this._ref, this.currentPath) {
    _ref.listen<AuthState>(authControllerProvider, (_, next) {
      if (next is AuthUnauthenticated &&
          next.expiredIdentity != null &&
          _ref
              .read(authControllerProvider.notifier)
              .canRecoverLessonDraft(currentPath())) {
        // A push keeps its base URI. Reparsing it would discard the owned draft.
        // Subsequent navigation still passes through the normal redirect guard.
        return;
      }
      notifyListeners();
    });
  }
}

final appRouterProvider = Provider<GoRouter>((ref) {
  GoRouter? router;
  final notifier = RouterNotifier(
    ref,
    () => router?.state.matchedLocation ?? '',
  );

  router = GoRouter(
    initialLocation: '/',
    refreshListenable: notifier,
    redirect: (context, state) {
      final authState = ref.read(authControllerProvider);
      final isLoggingIn = state.matchedLocation == '/login';

      if (authState is AuthInitial || authState is AuthLoading) {
        return null;
      }

      if (authState is AuthUnauthenticated) {
        // Only the already-mounted lesson draft may remain for in-place sign-in.
        if (ref
            .read(authControllerProvider.notifier)
            .canRecoverLessonDraft(state.uri.path)) {
          return null;
        }
        return isLoggingIn ? null : '/login';
      }

      if (authState is AuthAuthenticated) {
        final identity = authState.identity;
        final hasWorkspace = canOpenManagementWorkspace(identity);
        final home = identity.dashboardPath == null && hasWorkspace
            ? '/workspace'
            : identity.homePath;
        if (isLoggingIn || state.matchedLocation == '/') {
          return home;
        }
        final path = state.uri.path;
        final personal =
            path == '/dashboard' ||
            path == '/learning' ||
            path.startsWith('/learning/') ||
            path == '/notifications' ||
            path == '/profile/certificates' ||
            path.startsWith('/profile/certificates/');
        if (personal && !identity.canLearn) return home;
        if (path == '/development' || path.startsWith('/development/')) {
          final section = state.uri.pathSegments.length > 1
              ? state.uri.pathSegments[1]
              : null;
          if (!identity.canUseDevelopment ||
              (section != null &&
                  !identity.canAccessDevelopmentSection(section))) {
            return home;
          }
        }
        if (path.startsWith('/workspace/')) {
          final allowed = _canAccessWorkspacePath(path, identity);
          if (!allowed) return home;
        }
        if (path == '/workspace' && !hasWorkspace) return home;
        return null;
      }

      if (authState is AuthError) {
        return null; // Do not force logout redirect on transient errors
      }

      return null;
    },
    routes: [
      // Protected playback sits outside the shell so fullscreen has no tab bar.
      GoRoute(
        path: '/learning/assignments/:id/modules/:moduleId/lessons/:lessonId/video',
        builder: (context, state) {
          final id = int.tryParse(state.pathParameters['id'] ?? '');
          final moduleId = int.tryParse(state.pathParameters['moduleId'] ?? '');
          final lessonId = int.tryParse(state.pathParameters['lessonId'] ?? '');
          if (id == null ||
              moduleId == null ||
              lessonId == null ||
              id <= 0 ||
              moduleId <= 0 ||
              lessonId <= 0) {
            return const Scaffold(body: ErrorView(message: 'Invalid ID'));
          }
          return VideoLessonScreen(
            assignmentId: id,
            moduleId: moduleId,
            lessonId: lessonId,
          );
        },
      ),
      GoRoute(path: '/login', builder: (context, state) => const LoginScreen()),
      GoRoute(
        path: '/',
        builder: (context, state) =>
            AppShell(location: state.uri.path, child: const SizedBox.shrink()),
      ),
      ShellRoute(
        builder: (context, state, child) =>
            AppShell(location: state.uri.path, child: child),
        routes: [
          GoRoute(
            path: '/development',
            builder: (_, _) => const DevelopmentScreen(),
            routes: [
              GoRoute(
                path: 'competency-config',
                builder: (_, _) => const CompetencyConfigScreen(),
              ),
              GoRoute(
                path: 'prerequisites',
                builder: (_, _) => const PrerequisiteManagementScreen(),
              ),
              GoRoute(
                path: 'path-catalog',
                builder: (_, _) =>
                    const DevelopmentScreen(section: 'path-catalog'),
                routes: [
                  GoRoute(
                    path: ':id',
                    builder: (_, state) {
                      final id = int.tryParse(state.pathParameters['id'] ?? '');
                      if (id == null || id <= 0) {
                        return const Scaffold(
                          body: ErrorView(message: 'Invalid ID'),
                        );
                      }
                      return LearningPathCatalogDetailScreen(pathId: id);
                    },
                  ),
                ],
              ),
              GoRoute(
                path: 'competencies/:employeeId/:competencyId',
                builder: (_, state) {
                  final employeeId = int.tryParse(
                    state.pathParameters['employeeId'] ?? '',
                  );
                  final competencyId = int.tryParse(
                    state.pathParameters['competencyId'] ?? '',
                  );
                  if (employeeId == null ||
                      employeeId <= 0 ||
                      competencyId == null ||
                      competencyId <= 0) {
                    return const Scaffold(
                      body: ErrorView(message: 'Invalid ID'),
                    );
                  }
                  return CompetencyHistoryScreen(
                    employeeId: employeeId,
                    competencyId: competencyId,
                  );
                },
              ),
              GoRoute(
                path: ':section',
                builder: (_, state) =>
                    DevelopmentScreen(section: state.pathParameters['section']),
                routes: [
                  GoRoute(
                    path: ':id',
                    builder: (_, state) => DevelopmentScreen(
                      section: state.pathParameters['section'],
                      recordId:
                          int.tryParse(state.pathParameters['id'] ?? '') ?? 0,
                    ),
                  ),
                ],
              ),
            ],
          ),
          GoRoute(
            path: '/workspace',
            builder: (context, state) => const WorkspaceScreen(),
          ),
          GoRoute(
            path: performanceRoute,
            builder: (_, _) => const PerformanceListScreen(),
          ),
          GoRoute(
            path: managementAssignmentsRoute,
            builder: (_, state) => ManagementRecordsScreen(
              key: ValueKey(state.uri.queryParameters['role_requirement_id']),
              roleRequirementId: int.tryParse(
                state.uri.queryParameters['role_requirement_id'] ?? '',
              ),
            ),
          ),
          GoRoute(
            path: '$managementAssignmentsRoute/:id',
            builder: (_, state) => ManagementRecordDetailScreen(
              id: int.tryParse(state.pathParameters['id'] ?? '') ?? 0,
            ),
          ),
          GoRoute(
            path: managementFeedbackRoute,
            builder: (_, _) => const ManagementRecordsScreen(feedback: true),
          ),
          GoRoute(
            path: '$managementFeedbackRoute/:id',
            builder: (_, state) => ManagementRecordDetailScreen(
              id: int.tryParse(state.pathParameters['id'] ?? '') ?? 0,
              feedback: true,
            ),
          ),
          GoRoute(
            path: '$performanceRoute/:id',
            builder: (_, state) => PerformanceDetailScreen(
              id: int.tryParse(state.pathParameters['id'] ?? '') ?? 0,
            ),
          ),
          GoRoute(
            path: trainingNeedsRoute,
            builder: (_, state) => PerformanceListScreen(
              key: ValueKey(state.uri.queryParameters['evaluation_id']),
              needs: true,
              evaluationId: int.tryParse(
                state.uri.queryParameters['evaluation_id'] ?? '',
              ),
            ),
          ),
          GoRoute(
            path: '$trainingNeedsRoute/:id',
            builder: (_, state) => PerformanceDetailScreen(
              id: int.tryParse(state.pathParameters['id'] ?? '') ?? 0,
              need: true,
            ),
          ),
          GoRoute(
            path: '/workspace/physical-sessions',
            builder: (_, _) => const PhysicalSessionsScreen(),
          ),
          GoRoute(
            path: '/workspace/physical-sessions/new',
            builder: (_, _) => const PhysicalSessionEditorScreen(),
          ),
          GoRoute(
            path: '/workspace/physical-sessions/:id/edit',
            builder: (_, state) => PhysicalSessionEditorScreen(
              sessionId: int.tryParse(state.pathParameters['id'] ?? '') ?? 0,
            ),
          ),
          GoRoute(
            path: '/workspace/physical-sessions/:id',
            builder: (_, state) => PhysicalSessionDetailScreen(
              sessionId: int.tryParse(state.pathParameters['id'] ?? '') ?? 0,
            ),
          ),
          GoRoute(
            path: '/workspace/exam-reviews',
            builder: (_, _) => const ExamReviewQueueScreen(),
          ),
          GoRoute(
            path: '/workspace/exam-reviews/:id',
            builder: (_, state) => ExamReviewScreen(
              attemptId: int.tryParse(state.pathParameters['id'] ?? '') ?? 0,
            ),
          ),
          GoRoute(
            path: '/workspace/dashboard',
            builder: (_, _) => const ManagementDashboardScreen(),
          ),
          GoRoute(
            path: '/workspace/training',
            builder: (_, _) => const TrainingManagementScreen(),
          ),
          GoRoute(
            path: '/workspace/training/role-requirements',
            builder: (_, _) => const RoleRequirementsScreen(),
          ),
          GoRoute(
            path: trainingBuilderRoute,
            builder: (_, _) => const BuilderVersionDirectoryScreen(),
          ),
          GoRoute(
            path: '$trainingBuilderRoute/:id',
            builder: (_, state) => TrainingBuilderSectionScreen(
              versionId: int.tryParse(state.pathParameters['id'] ?? '') ?? 0,
              section: '',
            ),
          ),
          GoRoute(
            path: '$trainingBuilderRoute/:id/:section',
            builder: (_, state) => TrainingBuilderSectionScreen(
              versionId: int.tryParse(state.pathParameters['id'] ?? '') ?? 0,
              section: state.pathParameters['section'] ?? '',
            ),
          ),
          GoRoute(
            path: '/workspace/training/catalog',
            builder: (_, _) => const TrainingCatalogScreen(),
          ),
          GoRoute(
            path: '/workspace/training/catalog/new',
            builder: (_, _) => const TrainingCourseFormScreen(),
          ),
          GoRoute(
            path: '/workspace/training/catalog/:id/edit',
            builder: (_, state) {
              final id = int.tryParse(state.pathParameters['id'] ?? '');
              if (id == null || id <= 0) {
                return const Scaffold(
                  body: ErrorView(message: 'Invalid course ID'),
                );
              }
              return TrainingCourseFormScreen(
                trainingId: id,
                initialTraining: state.extra is ManagedTraining
                    ? state.extra as ManagedTraining
                    : null,
              );
            },
          ),
          GoRoute(
            path: '/workspace/training/catalog/:id/versions/new',
            builder: (_, state) {
              final id = int.tryParse(state.pathParameters['id'] ?? '');
              if (id == null || id <= 0) {
                return const Scaffold(
                  body: ErrorView(message: 'Invalid course ID'),
                );
              }
              final course = state.extra is ManagedTraining
                  ? state.extra as ManagedTraining
                  : null;
              return DraftVersionFormScreen(
                trainingId: id,
                courseTitle: course?.title,
              );
            },
          ),
          GoRoute(
            path: '/workspace/training/catalog/:id',
            builder: (_, state) {
              final id = int.tryParse(state.pathParameters['id'] ?? '');
              if (id == null || id <= 0) {
                return const Scaffold(
                  body: ErrorView(message: 'Invalid course ID'),
                );
              }
              return ManagedTrainingDetailScreen(trainingId: id);
            },
          ),
          GoRoute(
            path: '/workspace/training/catalog/:id/versions',
            builder: (_, state) {
              final id = int.tryParse(state.pathParameters['id'] ?? '');
              if (id == null || id <= 0) {
                return const Scaffold(
                  body: ErrorView(message: 'Invalid course ID'),
                );
              }
              return ManagedTrainingVersionsScreen(trainingId: id);
            },
          ),
          GoRoute(
            path: '/workspace/training/versions',
            builder: (_, _) => const TrainingVersionDirectoryScreen(),
          ),
          GoRoute(
            path: '/workspace/training/versions/:id',
            builder: (_, state) {
              final id = int.tryParse(state.pathParameters['id'] ?? '');
              if (id == null || id <= 0) {
                return const Scaffold(
                  body: ErrorView(message: 'Invalid version ID'),
                );
              }
              return ManagedVersionDetailScreen(versionId: id);
            },
          ),
          GoRoute(
            path: '/workspace/training/versions/:versionId/modules/new',
            builder: (_, state) {
              final versionId = int.tryParse(
                state.pathParameters['versionId'] ?? '',
              );
              if (versionId == null || versionId <= 0) {
                return const Scaffold(
                  body: ErrorView(message: 'Invalid version ID'),
                );
              }
              final extra = state.extra;
              int? suggestedPos;
              if (extra is ManagedVersionDetail) {
                suggestedPos = extra.modules.isEmpty
                    ? 1
                    : (extra.modules
                              .map((m) => m.order)
                              .reduce((a, b) => a > b ? a : b) +
                          1);
              } else if (extra is int) {
                suggestedPos = extra;
              }
              return ModuleFormScreen(
                versionId: versionId,
                suggestedPosition: suggestedPos,
              );
            },
          ),
          GoRoute(
            path: '/workspace/training/versions/:versionId/modules/:moduleId/edit',
            builder: (_, state) {
              final versionId = int.tryParse(
                state.pathParameters['versionId'] ?? '',
              );
              final moduleId = int.tryParse(
                state.pathParameters['moduleId'] ?? '',
              );
              if (versionId == null ||
                  versionId <= 0 ||
                  moduleId == null ||
                  moduleId <= 0) {
                return const Scaffold(
                  body: ErrorView(message: 'Invalid module route parameters'),
                );
              }
              final extra = state.extra;
              ManagedModule? initialModule;
              if (extra is ManagedModule) {
                initialModule = extra;
              }
              return ModuleFormScreen(
                versionId: versionId,
                moduleId: moduleId,
                initialModule: initialModule,
              );
            },
          ),
          GoRoute(
            path: '/workspace/training/versions/:versionId/modules/:moduleId/lessons/new',
            builder: (_, state) {
              final versionId = int.tryParse(
                state.pathParameters['versionId'] ?? '',
              );
              final moduleId = int.tryParse(
                state.pathParameters['moduleId'] ?? '',
              );
              if (versionId == null ||
                  versionId <= 0 ||
                  moduleId == null ||
                  moduleId <= 0) {
                return const Scaffold(
                  body: ErrorView(message: 'Invalid lesson route parameters'),
                );
              }
              final extra = state.extra;
              int? suggestedPos;
              if (extra is ManagedModule) {
                suggestedPos = extra.lessons.isEmpty
                    ? 1
                    : (extra.lessons
                              .map((l) => l.order)
                              .reduce((a, b) => a > b ? a : b) +
                          1);
              } else if (extra is int) {
                suggestedPos = extra;
              }
              return TextLessonFormScreen(
                versionId: versionId,
                moduleId: moduleId,
                suggestedPosition: suggestedPos,
              );
            },
          ),
          GoRoute(
            path: '/workspace/training/versions/:versionId/modules/:moduleId/lessons/:lessonId/edit',
            builder: (_, state) {
              final versionId = int.tryParse(
                state.pathParameters['versionId'] ?? '',
              );
              final moduleId = int.tryParse(
                state.pathParameters['moduleId'] ?? '',
              );
              final lessonId = int.tryParse(
                state.pathParameters['lessonId'] ?? '',
              );
              if (versionId == null ||
                  versionId <= 0 ||
                  moduleId == null ||
                  moduleId <= 0 ||
                  lessonId == null ||
                  lessonId <= 0) {
                return const Scaffold(
                  body: ErrorView(message: 'Invalid lesson route parameters'),
                );
              }
              return TextLessonFormScreen(
                versionId: versionId,
                moduleId: moduleId,
                lessonId: lessonId,
                initialLesson: state.extra,
              );
            },
          ),
          GoRoute(
            path: '/workspace/training/versions/:versionId/modules/:moduleId/video-lessons/new',
            builder: (_, state) {
              final versionId = int.tryParse(
                state.pathParameters['versionId'] ?? '',
              );
              final moduleId = int.tryParse(
                state.pathParameters['moduleId'] ?? '',
              );
              if (versionId == null ||
                  versionId <= 0 ||
                  moduleId == null ||
                  moduleId <= 0) {
                return const Scaffold(
                  body: ErrorView(
                    message: 'Invalid video lesson route parameters',
                  ),
                );
              }
              final extra = state.extra;
              int? suggestedPos;
              if (extra is ManagedModule) {
                suggestedPos = extra.lessons.isEmpty
                    ? 1
                    : (extra.lessons
                              .map((l) => l.order)
                              .reduce((a, b) => a > b ? a : b) +
                          1);
              } else if (extra is int) {
                suggestedPos = extra;
              }
              return VideoLessonFormScreen(
                versionId: versionId,
                moduleId: moduleId,
                suggestedPosition: suggestedPos,
              );
            },
          ),
          GoRoute(
            path: '/workspace/training/versions/:versionId/modules/:moduleId/video-lessons/:lessonId/edit',
            builder: (_, state) {
              final versionId = int.tryParse(
                state.pathParameters['versionId'] ?? '',
              );
              final moduleId = int.tryParse(
                state.pathParameters['moduleId'] ?? '',
              );
              final lessonId = int.tryParse(
                state.pathParameters['lessonId'] ?? '',
              );
              if (versionId == null ||
                  versionId <= 0 ||
                  moduleId == null ||
                  moduleId <= 0 ||
                  lessonId == null ||
                  lessonId <= 0) {
                return const Scaffold(
                  body: ErrorView(
                    message: 'Invalid video lesson route parameters',
                  ),
                );
              }
              return VideoLessonFormScreen(
                versionId: versionId,
                moduleId: moduleId,
                lessonId: lessonId,
                initialLesson: state.extra,
              );
            },
          ),
          GoRoute(
            path: '/workspace/training/versions/:versionId/assessments/new',
            builder: (_, state) {
              final versionId = int.tryParse(
                state.pathParameters['versionId'] ?? '',
              );
              if (versionId == null || versionId <= 0) {
                return const Scaffold(
                  body: ErrorView(message: 'Invalid version ID'),
                );
              }
              final extra = state.extra;
              return AssessmentFormScreen(
                versionId: versionId,
                versionDetail: extra is ManagedVersionDetail ? extra : null,
              );
            },
          ),
          GoRoute(
            path: '/workspace/training/versions/:versionId/assessments/:assessmentId/edit',
            builder: (_, state) {
              final versionId = int.tryParse(
                state.pathParameters['versionId'] ?? '',
              );
              final assessmentId = int.tryParse(
                state.pathParameters['assessmentId'] ?? '',
              );
              if (versionId == null ||
                  versionId <= 0 ||
                  assessmentId == null ||
                  assessmentId <= 0) {
                return const Scaffold(
                  body: ErrorView(
                    message: 'Invalid assessment route parameters',
                  ),
                );
              }
              final extra = state.extra;
              return AssessmentFormScreen(
                versionId: versionId,
                assessmentId: assessmentId,
                initialAssessment: extra is ManagedAssessment ? extra : null,
              );
            },
          ),
          GoRoute(
            path: '/workspace/training/versions/:versionId/assessments/:assessmentId/questions/new',
            builder: (_, state) {
              final versionId = int.tryParse(
                state.pathParameters['versionId'] ?? '',
              );
              final assessmentId = int.tryParse(
                state.pathParameters['assessmentId'] ?? '',
              );
              if (versionId == null ||
                  versionId <= 0 ||
                  assessmentId == null ||
                  assessmentId <= 0) {
                return const Scaffold(
                  body: ErrorView(
                    message: 'Invalid assessment route parameters',
                  ),
                );
              }
              return AssessmentQuestionFormScreen(
                versionId: versionId,
                assessmentId: assessmentId,
              );
            },
          ),
          GoRoute(
            path: '/workspace/training/versions/:versionId/assessments/:assessmentId/questions/:itemId/edit',
            builder: (_, state) {
              final versionId = int.tryParse(
                state.pathParameters['versionId'] ?? '',
              );
              final assessmentId = int.tryParse(
                state.pathParameters['assessmentId'] ?? '',
              );
              final itemId = int.tryParse(state.pathParameters['itemId'] ?? '');
              if (versionId == null ||
                  versionId <= 0 ||
                  assessmentId == null ||
                  assessmentId <= 0 ||
                  itemId == null ||
                  itemId <= 0) {
                return const Scaffold(
                  body: ErrorView(
                    message: 'Invalid assessment question route parameters',
                  ),
                );
              }
              final extra = state.extra;
              return AssessmentQuestionFormScreen(
                versionId: versionId,
                assessmentId: assessmentId,
                itemId: itemId,
                initialItem: extra is ManagedAssessmentQuestion ? extra : null,
              );
            },
          ),
          GoRoute(
            path: '/workspace/training/versions/:versionId/assessments/:assessmentId',
            builder: (_, state) {
              final versionId = int.tryParse(
                state.pathParameters['versionId'] ?? '',
              );
              final assessmentId = int.tryParse(
                state.pathParameters['assessmentId'] ?? '',
              );
              if (versionId == null ||
                  versionId <= 0 ||
                  assessmentId == null ||
                  assessmentId <= 0) {
                return const Scaffold(
                  body: ErrorView(
                    message: 'Invalid assessment route parameters',
                  ),
                );
              }
              return ManagedAssessmentDetailScreen(
                versionId: versionId,
                assessmentId: assessmentId,
              );
            },
          ),
          GoRoute(
            path: '/workspace/training/questions',
            builder: (_, _) => const QuestionBankScreen(),
          ),
          GoRoute(
            path: '/workspace/training/questions/new',
            builder: (_, _) => const QuestionFormScreen(),
          ),
          GoRoute(
            path: '/workspace/training/questions/:questionId/edit',
            builder: (_, state) {
              final questionId = int.tryParse(
                state.pathParameters['questionId'] ?? '',
              );
              if (questionId == null || questionId <= 0) {
                return const Scaffold(
                  body: ErrorView(message: 'Invalid question ID'),
                );
              }
              final extra = state.extra;
              return QuestionFormScreen(
                questionId: questionId,
                initialQuestion: extra is ManagedQuestion ? extra : null,
              );
            },
          ),
          GoRoute(
            path: '/workspace/training/questions/:questionId/revisions/new',
            builder: (_, state) {
              final questionId = int.tryParse(
                state.pathParameters['questionId'] ?? '',
              );
              if (questionId == null || questionId <= 0) {
                return const Scaffold(
                  body: ErrorView(message: 'Invalid question ID'),
                );
              }
              return QuestionRevisionFormScreen(questionId: questionId);
            },
          ),
          GoRoute(
            path: '/workspace/training/questions/:questionId/revisions/:revisionId',
            builder: (_, state) {
              final questionId = int.tryParse(
                state.pathParameters['questionId'] ?? '',
              );
              final revisionId = int.tryParse(
                state.pathParameters['revisionId'] ?? '',
              );
              if (questionId == null ||
                  questionId <= 0 ||
                  revisionId == null ||
                  revisionId <= 0) {
                return const Scaffold(
                  body: ErrorView(
                    message: 'Invalid question revision route parameters',
                  ),
                );
              }
              final extra = state.extra;
              return QuestionRevisionDetailScreen(
                questionId: questionId,
                revisionId: revisionId,
                initialSummary: extra is ManagedQuestionRevisionSummary
                    ? extra
                    : null,
              );
            },
          ),
          GoRoute(
            path: '/workspace/training/questions/:questionId',
            builder: (_, state) {
              final questionId = int.tryParse(
                state.pathParameters['questionId'] ?? '',
              );
              if (questionId == null || questionId <= 0) {
                return const Scaffold(
                  body: ErrorView(message: 'Invalid question ID'),
                );
              }
              final extra = state.extra;
              return QuestionDetailScreen(
                questionId: questionId,
                initialQuestion: extra is ManagedQuestion ? extra : null,
              );
            },
          ),
          GoRoute(
            path: '/workspace/certificates',
            builder: (_, _) => const ManagedCertificateListScreen(),
          ),
          GoRoute(
            path: '/workspace/certificates/:certificateId',
            builder: (_, state) {
              final id = int.tryParse(
                state.pathParameters['certificateId'] ?? '',
              );
              if (id == null || id <= 0) {
                return const Scaffold(
                  body: ErrorView(message: 'Invalid certificate ID'),
                );
              }
              final extra = state.extra;
              return ManagedCertificateDetailScreen(
                certificateId: id,
                initialCertificate: extra is ManagedCertificate ? extra : null,
              );
            },
          ),
          GoRoute(
            path: '/workspace/reports/assignments',
            builder: (_, _) => const AssignmentReportScreen(),
          ),
          GoRoute(
            path: '/workspace/reports/departments',
            builder: (_, _) => const DepartmentSummaryScreen(),
          ),
          GoRoute(
            path: '/workspace/org-chart',
            builder: (_, _) => const OrganizationChartScreen(),
          ),
          GoRoute(
            path: '/workspace/audit-log',
            builder: (_, _) => const AuditLogScreen(),
          ),
          GoRoute(
            path: '/workspace/employees',
            builder: (_, _) => const OrganizationListScreen(),
          ),
          GoRoute(
            path: '/workspace/employees/new',
            builder: (_, _) => const EmployeeCreationFormScreen(),
          ),
          GoRoute(
            path: '/workspace/employees/:employeeId',
            builder: (_, state) {
              final id = int.tryParse(state.pathParameters['employeeId'] ?? '');
              if (id == null || id <= 0) {
                return const Scaffold(
                  body: ErrorView(message: 'Invalid employee ID'),
                );
              }
              return DirectoryEmployeeScreen(employeeId: id);
            },
          ),
          GoRoute(
            path: '/workspace/employees/:employeeId/edit',
            builder: (_, state) {
              final id = int.tryParse(state.pathParameters['employeeId'] ?? '');
              if (id == null || id <= 0) {
                return const Scaffold(
                  body: ErrorView(message: 'Invalid employee ID'),
                );
              }
              return EmployeeProfileFormScreen(
                employeeId: id,
                initialEmployee: state.extra is DirectoryEmployee
                    ? state.extra as DirectoryEmployee
                    : null,
              );
            },
          ),
          GoRoute(
            path: '/workspace/employees/:employeeId/assign',
            builder: (_, state) {
              final id = int.tryParse(state.pathParameters['employeeId'] ?? '');
              if (id == null || id <= 0) {
                return const Scaffold(
                  body: ErrorView(message: 'Invalid employee ID'),
                );
              }
              return AssignTrainingScreen(
                employeeId: id,
                initialEmployee: state.extra is DirectoryEmployee
                    ? state.extra as DirectoryEmployee
                    : null,
              );
            },
          ),
          GoRoute(
            path: '/workspace/departments',
            builder: (_, _) => const OrganizationListScreen(
              referenceKind: ReferenceKind.departments,
            ),
          ),
          GoRoute(
            path: '/workspace/departments/new',
            builder: (_, _) => const OrganizationReferenceFormScreen(
              kind: ReferenceKind.departments,
            ),
          ),
          GoRoute(
            path: '/workspace/departments/:referenceId/edit',
            builder: (_, state) {
              final id = int.tryParse(
                state.pathParameters['referenceId'] ?? '',
              );
              if (id == null || id <= 0) {
                return const Scaffold(
                  body: ErrorView(message: 'Invalid reference ID'),
                );
              }
              return OrganizationReferenceFormScreen(
                kind: ReferenceKind.departments,
                referenceId: id,
                initialReference: state.extra is OrganizationReference
                    ? state.extra as OrganizationReference
                    : null,
              );
            },
          ),
          GoRoute(
            path: '/workspace/job-roles',
            builder: (_, _) => const OrganizationListScreen(
              referenceKind: ReferenceKind.jobRoles,
            ),
          ),
          GoRoute(
            path: '/workspace/job-roles/new',
            builder: (_, _) => const OrganizationReferenceFormScreen(
              kind: ReferenceKind.jobRoles,
            ),
          ),
          GoRoute(
            path: '/workspace/job-roles/:referenceId/edit',
            builder: (_, state) {
              final id = int.tryParse(
                state.pathParameters['referenceId'] ?? '',
              );
              if (id == null || id <= 0) {
                return const Scaffold(
                  body: ErrorView(message: 'Invalid reference ID'),
                );
              }
              return OrganizationReferenceFormScreen(
                kind: ReferenceKind.jobRoles,
                referenceId: id,
                initialReference: state.extra is OrganizationReference
                    ? state.extra as OrganizationReference
                    : null,
              );
            },
          ),
          GoRoute(
            path: '/dashboard',
            builder: (context, state) => const DashboardScreen(),
          ),
          GoRoute(
            path: '/notifications',
            builder: (context, state) => const NotificationCenterScreen(),
          ),
          GoRoute(
            path: '/learning/assignments/:id/assessments',
            builder: (context, state) {
              final id = int.tryParse(state.pathParameters['id'] ?? '');
              final module = state.uri.queryParameters['module'];
              final moduleId = module == null ? null : int.tryParse(module);
              if (id == null ||
                  id <= 0 ||
                  (module != null && (moduleId == null || moduleId <= 0))) {
                return const Scaffold(body: ErrorView(message: 'Invalid ID'));
              }
              return AssessmentOverviewScreen(
                assignmentId: id,
                moduleId: moduleId,
              );
            },
            routes: [
              GoRoute(
                path: ':assessmentId/attempt',
                builder: _assessmentAttempt,
              ),
              GoRoute(
                path: ':assessmentId/attempts/:attemptId',
                builder: _assessmentAttempt,
              ),
            ],
          ),
          GoRoute(
            path: '/learning',
            builder: (context, state) => const LearningScreen(),
            routes: [
              GoRoute(
                path: 'assignments/:id',
                builder: (context, state) {
                  final idString = state.pathParameters['id'];
                  final id = int.tryParse(idString ?? '');
                  if (id == null) {
                    return const Scaffold(
                      body: ErrorView(message: 'Invalid assignment ID'),
                    );
                  }
                  return AssignmentDetailScreen(assignmentId: id);
                },
                routes: [
                  GoRoute(
                    path: 'modules',
                    builder: (context, state) {
                      final idString = state.pathParameters['id'];
                      final id = int.tryParse(idString ?? '');
                      if (id == null) {
                        return const Scaffold(
                          body: ErrorView(message: 'Invalid assignment ID'),
                        );
                      }
                      return ModuleListScreen(assignmentId: id);
                    },
                    routes: [
                      GoRoute(
                        path: ':moduleId/lessons',
                        builder: (context, state) {
                          final idString = state.pathParameters['id'];
                          final moduleIdString =
                              state.pathParameters['moduleId'];
                          final id = int.tryParse(idString ?? '');
                          final moduleId = int.tryParse(moduleIdString ?? '');
                          if (id == null || moduleId == null) {
                            return const Scaffold(
                              body: ErrorView(message: 'Invalid ID'),
                            );
                          }
                          return LessonListScreen(
                            assignmentId: id,
                            moduleId: moduleId,
                          );
                        },
                        routes: [
                          GoRoute(
                            path: ':lessonId/text',
                            builder: (context, state) {
                              final idString = state.pathParameters['id'];
                              final lessonIdString =
                                  state.pathParameters['lessonId'];
                              final id = int.tryParse(idString ?? '');
                              final lessonId = int.tryParse(
                                lessonIdString ?? '',
                              );
                              if (id == null || lessonId == null) {
                                return const Scaffold(
                                  body: ErrorView(message: 'Invalid ID'),
                                );
                              }
                              return TextLessonScreen(
                                assignmentId: id,
                                lessonId: lessonId,
                              );
                            },
                          ),
                        ],
                      ),
                    ],
                  ),
                ],
              ),
            ],
          ),
          GoRoute(
            path: '/profile',
            builder: (context, state) => const ProfileScreen(),
            routes: [
              GoRoute(
                path: 'password-change',
                builder: (context, state) => const PasswordChangeScreen(),
              ),
              GoRoute(
                path: 'certificates',
                builder: (context, state) => const CertificateListScreen(),
                routes: [
                  GoRoute(
                    path: ':certificateId',
                    builder: (context, state) {
                      final id = int.tryParse(
                        state.pathParameters['certificateId'] ?? '',
                      );
                      if (id == null || id <= 0) {
                        return const Scaffold(
                          body: ErrorView(message: 'Invalid ID'),
                        );
                      }
                      return CertificateDetailScreen(
                        key: ValueKey(id),
                        certificateId: id,
                      );
                    },
                  ),
                ],
              ),
            ],
          ),
        ],
      ),
    ],
  );
  return router;
});

Widget _assessmentAttempt(BuildContext context, GoRouterState state) {
  final assignmentId = int.tryParse(state.pathParameters['id'] ?? '');
  final assessmentId = int.tryParse(state.pathParameters['assessmentId'] ?? '');
  final rawAttempt = state.pathParameters['attemptId'];
  final attemptId = rawAttempt == null ? null : int.tryParse(rawAttempt);
  if (assignmentId == null ||
      assignmentId <= 0 ||
      assessmentId == null ||
      assessmentId <= 0 ||
      (rawAttempt != null && (attemptId == null || attemptId <= 0))) {
    return const Scaffold(body: ErrorView(message: 'Invalid ID'));
  }
  return AssessmentAttemptScreen(
    key: ValueKey((assignmentId, assessmentId, attemptId)),
    target: (assignmentId: assignmentId, assessmentId: assessmentId),
    attemptId: attemptId,
  );
}
