import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/domain/models/authenticated_identity.dart';
import 'package:training_app/features/auth/domain/models/employee.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/domain/models/management_models.dart';

class ManagementTestAuth extends AuthController {
  final AuthenticatedIdentity identity;
  bool loggedOut = false;
  ManagementTestAuth(this.identity);
  @override
  AuthState build() => AuthAuthenticated.identity(identity);
  void setAuth(AuthState auth) => state = auth;
  @override
  Future<void> logout() async {
    loggedOut = true;
    state = AuthUnauthenticated();
  }
}

AuthenticatedIdentity managementIdentity({
  bool team = false,
  String username = 'admin',
  Set<String>? capabilities,
  bool writeReferences = false,
}) => AuthenticatedIdentity(
  userId: team ? 2 : 1,
  username: username,
  displayName: username,
  employee: team
      ? Employee(
          username: username,
          employeeCode: 'MGR',
          displayName: username,
          department: 'Operations',
          jobRole: 'Operator',
          isActive: true,
        )
      : null,
  capabilities:
      capabilities ??
      {
        if (team) ...{
          'personal_learning',
          'team_workspace',
        } else ...{
          'management_workspace',
          'company_dashboard',
        },
        'organization.view_employee',
        'organization.view_department',
        'organization.view_jobrole',
        if (writeReferences) ...{
          'organization.add_department',
          'organization.change_department',
          'organization.add_jobrole',
          'organization.change_jobrole',
        },
      },
);

Map<String, dynamic> referenceJson([int id = 1]) => {
  'id': id,
  'code': 'REF$id',
  'name': 'Operations $id',
  'description': 'Organization reference',
  'is_active': true,
};

Map<String, dynamic> employeeJson([int id = 1, String? name]) => {
  'id': id,
  'employee_code': 'EMP$id',
  'display_name': name ?? 'Employee $id',
  'department': {'id': 1, 'code': 'OPS', 'name': 'Operations'},
  'job_role': {'id': 1, 'code': 'OP', 'name': 'Operator'},
  'reporting_manager': 'Team Manager',
  'is_active': true,
  'date_joined': '2020-01-02',
  'login_status': 'ACTIVE',
};

Map<String, dynamic> employeeDetailJson([int id = 1, String? name]) =>
    employeeJson(id, name)..['reporting_manager_id'] = 9;

EmployeeEditChoices employeeEditChoicesFixture({int employeeId = 1}) =>
    EmployeeEditChoices(
      departments: [
        OrganizationReference(id: 1, code: 'OPS', name: 'Operations'),
        const OrganizationReference(
          id: 2,
          code: 'ARCHIVE',
          name: 'Archived Department',
          isActive: false,
        ),
      ],
      jobRoles: [
        const OrganizationReference(id: 1, code: 'OP', name: 'Operator'),
        const OrganizationReference(
          id: 2,
          code: 'LEAD',
          name: 'Lead',
          isActive: false,
        ),
      ],
      reportingManagers: [
        for (final id in [1, 2, 3])
          if (id != employeeId)
            DirectoryEmployee.fromJson(
              employeeJson(id, id == 2 ? 'Manager Two' : 'Employee $id'),
            ),
      ],
    );

Map<String, dynamic> pageJson(
  List<Map<String, dynamic>> items, {
  int? count,
  String? next,
}) => {
  'count': count ?? items.length,
  'next': next,
  'previous': null,
  'results': items,
};

Map<String, dynamic> managementDashboardJson({bool team = false}) => {
  'scope': team ? 'team' : 'company',
  'metrics': {
    'total': 3,
    'assigned': 1,
    'in_progress': 1,
    'completed': 1,
    'cancelled': 0,
    'overdue': 1,
    'eligible': 3,
    'completion_percent': 33.3,
  },
  'summary': team
      ? {'employees_in_scope': 3, 'certificates_issued': 1}
      : {
          'active_employee_count': 4,
          'department_count': 2,
          'published_training_count': 1,
          'certificates_issued': 1,
        },
  'recent_failures': [
    {
      'assessment_title': 'Safety quiz',
      'employee_name': 'Employee 1',
      'score_points': '0.00',
      'maximum_points': '2.00',
      'submitted_at': '2026-10-20T23:00:00Z',
    },
  ],
  'incomplete_employees': team
      ? [
          {
            'employee_id': 1,
            'employee_name': 'Employee 1',
            'incomplete_assignment_count': 2,
            'overdue_assignment_count': 1,
          },
        ]
      : [],
};

ManagementDashboard dashboardFixture({bool team = false}) =>
    ManagementDashboard.fromJson(managementDashboardJson(team: team));
ManagementPage<DirectoryEmployee> employeePage({
  int id = 1,
  String? name,
  bool more = false,
}) => ManagementPage.fromJson(
  pageJson(
    [employeeJson(id, name)],
    count: more ? 2 : 1,
    next: more ? 'https://example.invalid/next' : null,
  ),
  DirectoryEmployee.fromJson,
);

Map<String, dynamic> assignableVersionJson(
  int id, {
  int trainingId = 1,
  String code = 'SAFE',
  String trainingTitle = 'Workplace safety',
  String? title,
  int versionNumber = 1,
  String? publishedAt = '2026-10-27T10:00:00Z',
}) => {
  'id': id,
  'training_id': trainingId,
  'training_code': code,
  'training_title': trainingTitle,
  'title': title ?? '$trainingTitle v$versionNumber',
  'version_number': versionNumber,
  'published_at': publishedAt,
};

Map<String, dynamic> createdAssignmentJson({
  int id = 1,
  int employeeId = 1,
  int trainingVersionId = 1,
  String? dueDate,
  String status = 'ASSIGNED',
  String source = 'MANUAL',
}) => {
  'id': id,
  'employee_id': employeeId,
  'training_version_id': trainingVersionId,
  'status': status,
  'source': source,
  'assigned_by_id': 1,
  'department_at_assignment_id': 1,
  'job_role_at_assignment_id': 1,
  'assigned_at': '2026-10-27T12:00:00Z',
  'due_at': dueDate != null ? '${dueDate}T23:59:59Z' : null,
};

ManagementPage<AssignableTrainingVersion> assignableVersionPage({
  int id = 1,
  String trainingTitle = 'Workplace safety',
  bool more = false,
}) => ManagementPage.fromJson(
  pageJson(
    [assignableVersionJson(id, trainingTitle: trainingTitle)],
    count: more ? 2 : 1,
    next: more ? 'https://example.invalid/next' : null,
  ),
  AssignableTrainingVersion.fromJson,
);

Map<String, dynamic> employeeAssignmentSummaryJson({
  int id = 1,
  String trainingTitle = 'Workplace Safety',
  int versionNumber = 1,
  String status = 'ASSIGNED',
  String assignedAt = '2026-10-27T10:00:00Z',
  String? dueAt = '2026-11-15T23:59:59Z',
  String? completedAt,
  bool isOverdue = false,
  Map<String, dynamic>? progressSummary,
}) => {
  'id': id,
  'training_title': trainingTitle,
  'version_number': versionNumber,
  'status': status,
  'assigned_at': assignedAt,
  'due_at': dueAt,
  'completed_at': completedAt,
  'is_overdue': isOverdue,
  'progress_summary': ?progressSummary,
};

ManagementPage<EmployeeAssignmentSummary> employeeAssignmentPage({
  int id = 1,
  String trainingTitle = 'Workplace Safety',
  String status = 'ASSIGNED',
  bool more = false,
  bool isOverdue = false,
  String? completedAt,
  Map<String, dynamic>? progressSummary,
}) => ManagementPage.fromJson(
  pageJson(
    [
      employeeAssignmentSummaryJson(
        id: id,
        trainingTitle: trainingTitle,
        status: status,
        isOverdue: isOverdue,
        completedAt: completedAt,
        progressSummary: progressSummary,
      ),
    ],
    count: more ? 2 : 1,
    next: more ? 'https://example.invalid/next' : null,
  ),
  EmployeeAssignmentSummary.fromJson,
);

Map<String, dynamic> managedTrainingJson({
  int id = 1,
  String code = 'TR-SAFE-001',
  String title = 'Workplace Safety Fundamentals',
  String description = 'Core safety compliance training.',
  bool isActive = true,
  int? latestVersionNumber = 2,
  String? latestVersionStatus = 'PUBLISHED',
}) => {
  'id': id,
  'code': code,
  'title': title,
  'description': description,
  'is_active': isActive,
  'latest_version_number': latestVersionNumber,
  'latest_version_status': latestVersionStatus,
};

ManagementPage<ManagedTraining> managedTrainingPage({
  int id = 1,
  String title = 'Workplace Safety Fundamentals',
  bool more = false,
  bool isActive = true,
}) => ManagementPage.fromJson(
  pageJson(
    [managedTrainingJson(id: id, title: title, isActive: isActive)],
    count: more ? 2 : 1,
    next: more ? 'https://example.invalid/next' : null,
  ),
  ManagedTraining.fromJson,
);

Map<String, dynamic> managedTrainingVersionJson({
  int id = 10,
  int trainingId = 1,
  String? trainingTitle,
  int versionNumber = 1,
  String title = 'Workplace Safety v1',
  String status = 'PUBLISHED',
  String description = 'Initial published safety version.',
  String? publishedAt = '2026-01-01T00:00:00Z',
}) => {
  'id': id,
  'training_id': trainingId,
  'training_title': ?trainingTitle,
  'version_number': versionNumber,
  'title': title,
  'status': status,
  'description': description,
  'published_at': publishedAt,
};

ManagementPage<ManagedTrainingVersionItem> managedTrainingVersionPage({
  int id = 10,
  int trainingId = 1,
  String? trainingTitle,
  int versionNumber = 1,
  String status = 'PUBLISHED',
  bool more = false,
}) => ManagementPage.fromJson(
  pageJson(
    [
      managedTrainingVersionJson(
        id: id,
        trainingId: trainingId,
        trainingTitle: trainingTitle,
        versionNumber: versionNumber,
        status: status,
      ),
    ],
    count: more ? 2 : 1,
    next: more ? 'https://example.invalid/next' : null,
  ),
  ManagedTrainingVersionItem.fromJson,
);

Map<String, dynamic> managedLessonSummaryJson({
  int id = 101,
  String title = 'Safety Orientation Video',
  String lessonType = 'VIDEO',
  int order = 1,
  bool isRequired = true,
}) => {
  'id': id,
  'title': title,
  'lesson_type': lessonType,
  'order': order,
  'is_required': isRequired,
};

Map<String, dynamic> managedModuleJson({
  int id = 51,
  String title = 'Introduction to Site Safety',
  String description = 'Basic workplace protocols.',
  int order = 1,
  List<Map<String, dynamic>>? lessons,
}) => {
  'id': id,
  'title': title,
  'description': description,
  'order': order,
  'lessons':
      lessons ??
      [
        managedLessonSummaryJson(
          id: 101,
          title: 'Safety Orientation Video',
          lessonType: 'VIDEO',
          order: 1,
          isRequired: true,
        ),
        managedLessonSummaryJson(
          id: 102,
          title: 'Hazard Reading Guide',
          lessonType: 'TEXT',
          order: 2,
          isRequired: false,
        ),
      ],
};

Map<String, dynamic> managedModuleDetailJson({
  int id = 70,
  int trainingVersionId = 42,
  String title = 'Site safety',
  String description = 'Before starting work',
  int position = 1,
}) => {
  'id': id,
  'training_version_id': trainingVersionId,
  'title': title,
  'description': description,
  'position': position,
};

Map<String, dynamic> managedTextLessonDetailJson({
  int id = 90,
  int moduleId = 70,
  int trainingVersionId = 42,
  String title = 'Before work',
  String contentType = 'TEXT',
  String body = 'Check your equipment.\nReport unsafe conditions.',
  int position = 1,
  bool isRequired = true,
}) => {
  'id': id,
  'module_id': moduleId,
  'training_version_id': trainingVersionId,
  'title': title,
  'content_type': contentType,
  'body': body,
  'position': position,
  'is_required': isRequired,
};

Map<String, dynamic> managedVideoLessonDetailJson({
  int id = 94,
  int moduleId = 70,
  int trainingVersionId = 42,
  String title = 'Equipment inspection',
  String contentType = 'VIDEO',
  int position = 2,
  bool isRequired = true,
  String minimumWatchPercent = '90.00',
  int videoDurationSeconds = 69,
  bool hasVideo = true,
}) => {
  'id': id,
  'module_id': moduleId,
  'training_version_id': trainingVersionId,
  'title': title,
  'content_type': contentType,
  'position': position,
  'is_required': isRequired,
  'minimum_watch_percent': minimumWatchPercent,
  'video_duration_seconds': videoDurationSeconds,
  'has_video': hasVideo,
};

Map<String, dynamic> managedVersionDetailJson({
  int id = 10,
  int trainingId = 1,
  String trainingTitle = 'Workplace Safety Fundamentals',
  String trainingCode = 'TR-SAFE-001',
  int versionNumber = 1,
  String title = 'Workplace Safety v1',
  String status = 'PUBLISHED',
  String description = 'Initial published safety version.',
  String? learningObjectives,
  String? changeSummary,
  String? publishedAt = '2026-01-01T00:00:00Z',
  List<Map<String, dynamic>>? modules,
}) => {
  'id': id,
  'training_id': trainingId,
  'training_title': trainingTitle,
  'training_code': trainingCode,
  'version_number': versionNumber,
  'title': title,
  'status': status,
  'description': description,
  'learning_objectives': learningObjectives,
  'change_summary': changeSummary,
  'published_at': publishedAt,
  'modules': modules ?? [managedModuleJson()],
};

Map<String, dynamic> managedAssessmentJson({
  int id = 1,
  int trainingVersionId = 20,
  int? moduleId = 51,
  String kind = 'QUIZ',
  String title = 'Module 1 Quiz',
  int sequence = 1,
  String passPercentage = '80.00',
  int maxAttempts = 3,
  int? timeLimitMinutes,
  bool isRequired = true,
  bool shuffleQuestions = false,
  bool shuffleOptions = false,
}) => {
  'id': id,
  'training_version_id': trainingVersionId,
  'module_id': moduleId,
  'kind': kind,
  'title': title,
  'sequence': sequence,
  'pass_percentage': passPercentage,
  'max_attempts': maxAttempts,
  'time_limit_minutes': timeLimitMinutes,
  'is_required': isRequired,
  'shuffle_questions': shuffleQuestions,
  'shuffle_options': shuffleOptions,
};

Map<String, dynamic> managedAssessmentQuestionJson({
  int id = 1,
  int assessmentId = 1,
  int questionRevisionId = 10,
  int position = 1,
  String points = '1.00',
  String evaluationCriteria = '',
  String? minimumPassingPoints,
}) => {
  'id': id,
  'assessment_id': assessmentId,
  'question_revision_id': questionRevisionId,
  'position': position,
  'points': points,
  'evaluation_criteria': evaluationCriteria,
  'minimum_passing_points': minimumPassingPoints,
};

Map<String, dynamic> managedQuestionJson({
  int id = 5,
  String code = 'SEC-001',
  String topic = 'Safety Equipment',
  bool isActive = true,
}) => {'id': id, 'code': code, 'topic': topic, 'is_active': isActive};

Map<String, dynamic> managedQuestionRevisionSummaryJson({
  int id = 10,
  int questionId = 5,
  int revisionNumber = 1,
  String questionType = 'SINGLE_CHOICE',
  String status = 'DRAFT',
  String? frozenAt,
}) => {
  'id': id,
  'question_id': questionId,
  'revision_number': revisionNumber,
  'question_type': questionType,
  'status': status,
  'frozen_at': frozenAt,
};

Map<String, dynamic> managedQuestionOptionJson({
  int id = 101,
  String text = 'Gloves and safety goggles',
  int position = 1,
  bool isCorrect = true,
}) => {'id': id, 'text': text, 'position': position, 'is_correct': isCorrect};

Map<String, dynamic> managedQuestionRevisionDetailJson({
  int id = 10,
  int questionId = 5,
  int revisionNumber = 1,
  String questionType = 'SINGLE_CHOICE',
  String status = 'DRAFT',
  String? frozenAt,
  String prompt = 'What PPE is required when handling chemicals?',
  String explanation = 'Gloves and safety goggles are strictly mandatory.',
  List<Map<String, dynamic>>? options,
}) => {
  'id': id,
  'question_id': questionId,
  'revision_number': revisionNumber,
  'question_type': questionType,
  'status': status,
  'frozen_at': frozenAt,
  'prompt': prompt,
  'explanation': explanation,
  'options':
      options ??
      [
        managedQuestionOptionJson(
          id: 101,
          text: 'Gloves and safety goggles',
          position: 1,
          isCorrect: true,
        ),
        managedQuestionOptionJson(
          id: 102,
          text: 'No PPE required',
          position: 2,
          isCorrect: false,
        ),
      ],
};

Map<String, dynamic> roleTrainingRequirementJson({
  int id = 1,
  int jobRoleId = 1,
  String jobRoleCode = 'OP',
  String jobRoleName = 'Operator',
  int trainingVersionId = 10,
  int trainingId = 5,
  String trainingTitle = 'Plant Safety Fundamentals',
  String versionTitle = 'Initial Release',
  int versionNumber = 1,
  String versionStatus = 'PUBLISHED',
  int dueInDays = 30,
  bool isActive = true,
  String createdAt = '2025-01-15T08:00:00Z',
  String updatedAt = '2025-01-15T08:00:00Z',
}) => {
  'id': id,
  'job_role_id': jobRoleId,
  'job_role_code': jobRoleCode,
  'job_role_name': jobRoleName,
  'training_version_id': trainingVersionId,
  'training_id': trainingId,
  'training_title': trainingTitle,
  'version_title': versionTitle,
  'version_number': versionNumber,
  'version_status': versionStatus,
  'due_in_days': dueInDays,
  'is_active': isActive,
  'created_at': createdAt,
  'updated_at': updatedAt,
};

Map<String, dynamic> roleBatchResultJson({
  int roleRequirementId = 1,
  int jobRoleId = 1,
  int trainingVersionId = 10,
  int createdCount = 3,
  int skippedCount = 2,
}) => {
  'role_requirement_id': roleRequirementId,
  'job_role_id': jobRoleId,
  'training_version_id': trainingVersionId,
  'created_count': createdCount,
  'skipped_count': skippedCount,
};
