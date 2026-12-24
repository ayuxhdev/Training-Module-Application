import 'package:training_app/features/learning/domain/models/assignment.dart';
import 'package:training_app/features/certificates/domain/models/certificate_document.dart';

enum ReferenceKind { departments, jobRoles }

extension ReferenceKindLabels on ReferenceKind {
  String get singular =>
      this == ReferenceKind.departments ? 'department' : 'job role';
  String get path =>
      this == ReferenceKind.departments ? 'departments' : 'job-roles';
  String get title =>
      this == ReferenceKind.departments ? 'Departments' : 'Job roles';
  String get permission => this == ReferenceKind.departments
      ? 'organization.view_department'
      : 'organization.view_jobrole';
  String get addPermission => this == ReferenceKind.departments
      ? 'organization.add_department'
      : 'organization.add_jobrole';
  String get changePermission => this == ReferenceKind.departments
      ? 'organization.change_department'
      : 'organization.change_jobrole';
}

class OrganizationReference {
  final int id;
  final String code, name, description;
  final bool isActive;

  const OrganizationReference({
    required this.id,
    required this.code,
    required this.name,
    this.description = '',
    this.isActive = true,
  });

  factory OrganizationReference.fromJson(Map<String, dynamic> json) =>
      OrganizationReference(
        id: json['id'] as int,
        code: json['code'] as String,
        name: json['name'] as String,
        description: json['description'] as String? ?? '',
        isActive: json['is_active'] as bool? ?? true,
      );
}

class DirectoryEmployee {
  final int id;
  final String employeeCode, displayName;
  final String initials;
  final String? designation;
  final OrganizationReference department, jobRole;
  final String? reportingManager;
  final int? reportingManagerId;
  final bool isActive;
  final String? dateJoined, loginStatus, profileRevision;
  final EmployeeProfile? profile;

  const DirectoryEmployee({
    required this.id,
    required this.employeeCode,
    required this.displayName,
    required this.initials,
    required this.department,
    required this.jobRole,
    required this.isActive,
    this.reportingManager,
    this.reportingManagerId,
    this.designation,
    this.dateJoined,
    this.loginStatus,
    this.profileRevision,
    this.profile,
  });

  factory DirectoryEmployee.fromJson(Map<String, dynamic> json) {
    final displayName = json['display_name'] as String;
    final profileJson = json['profile'];
    return DirectoryEmployee(
      id: json['id'] as int,
      employeeCode: json['employee_code'] as String,
      displayName: displayName,
      initials: json['initials'] as String? ?? _employeeInitials(displayName),
      designation: json['designation'] as String?,
      department: OrganizationReference.fromJson(
        json['department'] as Map<String, dynamic>,
      ),
      jobRole: OrganizationReference.fromJson(
        json['job_role'] as Map<String, dynamic>,
      ),
      reportingManager: json['reporting_manager'] as String?,
      reportingManagerId: json['reporting_manager_id'] as int?,
      isActive: json['is_active'] as bool,
      // Date-only employment dates must not be shifted through a device timezone.
      dateJoined: json['date_joined'] as String?,
      loginStatus: json['login_status'] as String?,
      profileRevision: json['profile_revision'] as String?,
      profile: profileJson is Map<String, dynamic>
          ? EmployeeProfile.fromJson(profileJson)
          : null,
    );
  }
}

String _employeeInitials(String name) => name
    .trim()
    .split(RegExp(r'\s+'))
    .where((part) => part.isNotEmpty)
    .take(2)
    .map((part) => String.fromCharCode(part.runes.first).toUpperCase())
    .join();

class EmployeeProfile {
  final EmployeePrivateProfile? privateProfile;
  final bool canViewAssignments, canViewCertificates;
  final bool canViewCompetencies, canViewPerformance;
  final List<EmployeeHistoryEntry> assignments;
  final List<EmployeeHistoryEntry> assessments;
  final List<EmployeeHistoryEntry> practicalEvaluations;
  final List<EmployeeHistoryEntry> certificates;
  final List<EmployeeHistoryEntry> competencies;
  final List<EmployeeHistoryEntry> performance;

  EmployeeProfile({
    required this.privateProfile,
    required this.canViewAssignments,
    required this.canViewCertificates,
    required this.canViewCompetencies,
    required this.canViewPerformance,
    required List<EmployeeHistoryEntry> assignments,
    required List<EmployeeHistoryEntry> assessments,
    required List<EmployeeHistoryEntry> practicalEvaluations,
    required List<EmployeeHistoryEntry> certificates,
    required List<EmployeeHistoryEntry> competencies,
    required List<EmployeeHistoryEntry> performance,
  }) : assignments = List.unmodifiable(assignments),
       assessments = List.unmodifiable(assessments),
       practicalEvaluations = List.unmodifiable(practicalEvaluations),
       certificates = List.unmodifiable(certificates),
       competencies = List.unmodifiable(competencies),
       performance = List.unmodifiable(performance);

  factory EmployeeProfile.fromJson(Map<String, dynamic> json) {
    List<EmployeeHistoryEntry> entries(
      String key,
      EmployeeHistoryEntry Function(Map<String, dynamic>) parse,
    ) {
      final values = json[key];
      if (values is! List) return const [];
      return values
          .whereType<Map<String, dynamic>>()
          .map(parse)
          .toList(growable: false);
    }

    return EmployeeProfile(
      privateProfile: switch (json['private_profile']) {
        final Map<String, dynamic> profile => EmployeePrivateProfile.fromJson(
          profile,
        ),
        _ => null,
      },
      canViewAssignments: json['can_view_assignments'] as bool? ?? false,
      canViewCertificates: json['can_view_certificates'] as bool? ?? false,
      canViewCompetencies: json['can_view_competencies'] as bool? ?? false,
      canViewPerformance: json['can_view_performance'] as bool? ?? false,
      assignments: entries(
        'assignments',
        (item) => EmployeeHistoryEntry(
          title: [
            item['training'] as String? ?? '',
            item['version_title'] as String? ?? '',
          ].where((part) => part.isNotEmpty).join(' · '),
          status: item['status'] as String? ?? '',
          date: item['assigned_at'] as String?,
          detail: item['due_at'] == null ? null : 'Due ${item['due_at']}',
        ),
      ),
      assessments: entries(
        'assessments',
        (item) => EmployeeHistoryEntry(
          title: item['title'] as String? ?? '',
          status: item['status'] as String? ?? '',
          date: item['submitted_at'] as String?,
          detail: item['score_points'] == null
              ? null
              : '${item['score_points']} / ${item['maximum_points']}',
          passed: item['passed'] as bool?,
        ),
      ),
      practicalEvaluations: entries(
        'practical_evaluations',
        (item) => EmployeeHistoryEntry(
          title: [
            item['training'] as String? ?? '',
            item['training_version'] as String? ?? '',
          ].where((part) => part.isNotEmpty).join(' · '),
          status: item['status'] as String? ?? '',
          date: item['scheduled_at'] as String?,
          detail: item['attendance'] as String?,
          passed: item['passed'] as bool?,
        ),
      ),
      certificates: entries(
        'certificates',
        (item) => EmployeeHistoryEntry(
          title: item['title'] as String? ?? '',
          status: item['revoked_at'] == null ? 'VALID' : 'REVOKED',
          date: item['issued_at'] as String?,
          detail: item['number'] as String?,
        ),
      ),
      competencies: entries(
        'competencies',
        (item) => EmployeeHistoryEntry(
          title: item['name'] as String? ?? '',
          status: item['status'] as String? ?? '',
          detail: [
            item['expected_level'] as String? ?? '',
            item['observed_level'] as String? ?? '',
          ].where((part) => part.isNotEmpty).join(' · '),
        ),
      ),
      performance: entries(
        'performance',
        (item) => EmployeeHistoryEntry(
          title:
              '${item['period_start'] as String? ?? ''} – ${item['period_end'] as String? ?? ''}',
          status: item['status'] as String? ?? '',
        ),
      ),
    );
  }
}

class EmployeePrivateProfile {
  final String? dateOfBirth, personalEmail, personalPhone;
  final int? age;
  final List<EmployeeHistoryEntry> qualifications, experiences;
  final Map<String, Object?> editableFields;

  EmployeePrivateProfile({
    required this.dateOfBirth,
    required this.age,
    required this.personalEmail,
    required this.personalPhone,
    required List<EmployeeHistoryEntry> qualifications,
    required List<EmployeeHistoryEntry> experiences,
    this.editableFields = const {},
  }) : qualifications = List.unmodifiable(qualifications),
       experiences = List.unmodifiable(experiences);

  factory EmployeePrivateProfile.fromJson(Map<String, dynamic> json) {
    List<EmployeeHistoryEntry> entries(String key, String titleKey) {
      final values = json[key];
      if (values is! List) return const [];
      return values
          .whereType<Map<String, dynamic>>()
          .map((item) {
            final end = item['ended_on'] as String?;
            final start = item['started_on'] as String?;
            return EmployeeHistoryEntry(
              title: item[titleKey] as String? ?? '',
              status:
                  item['kind'] as String? ?? item['employer'] as String? ?? '',
              date:
                  item['year_awarded']?.toString() ??
                  (start == null ? null : '$start – ${end ?? 'Present'}'),
              detail:
                  item['institution'] as String? ??
                  item['description'] as String?,
            );
          })
          .toList(growable: false);
    }

    return EmployeePrivateProfile(
      dateOfBirth: json['date_of_birth'] as String?,
      age: json['age'] as int?,
      personalEmail: json['personal_email'] as String?,
      personalPhone: json['personal_phone'] as String?,
      qualifications: entries('qualifications', 'title'),
      experiences: entries('experiences', 'job_title'),
      editableFields: Map.unmodifiable({
        for (final key in ['date_of_birth', 'personal_email', 'personal_phone'])
          key: json[key],
        for (final key in ['qualifications', 'experiences'])
          key: List.unmodifiable(
            (json[key] as List? ?? [])
                .whereType<Map<String, dynamic>>()
                .where((row) => row['id'] is int)
                .map((row) => Map<String, Object?>.unmodifiable(row)),
          ),
      }),
    );
  }
}

class EmployeeHistoryEntry {
  final String title, status;
  final String? date, detail;
  final bool? passed;

  const EmployeeHistoryEntry({
    required this.title,
    required this.status,
    this.date,
    this.detail,
    this.passed,
  });
}

class EmployeeEditChoices {
  final List<OrganizationReference> departments;
  final List<OrganizationReference> jobRoles;
  final List<DirectoryEmployee> reportingManagers;

  EmployeeEditChoices({
    required List<OrganizationReference> departments,
    required List<OrganizationReference> jobRoles,
    required List<DirectoryEmployee> reportingManagers,
  }) : departments = List.unmodifiable(departments),
       jobRoles = List.unmodifiable(jobRoles),
       reportingManagers = List.unmodifiable(reportingManagers);
}

class ManagementPage<T> {
  final List<T> items;
  final int count;
  final bool hasMore;

  ManagementPage({
    required List<T> items,
    required this.count,
    required this.hasMore,
  }) : items = List.unmodifiable(items);

  factory ManagementPage.fromJson(
    Map<String, dynamic> json,
    T Function(Map<String, dynamic>) parse,
  ) {
    final count = json['count'] as int;
    final next = json['next'];
    final items = (json['results'] as List)
        .map((item) => parse(item as Map<String, dynamic>))
        .toList();
    if (count < 0 || (next != null && (next is! String || items.isEmpty))) {
      throw const FormatException('Invalid management pagination.');
    }
    return ManagementPage(items: items, count: count, hasMore: next != null);
  }
}

class ManagementMetrics {
  final int total,
      assigned,
      inProgress,
      completed,
      cancelled,
      overdue,
      eligible;
  final double completionPercent;

  const ManagementMetrics({
    required this.total,
    required this.assigned,
    required this.inProgress,
    required this.completed,
    required this.cancelled,
    required this.overdue,
    required this.eligible,
    required this.completionPercent,
  });

  factory ManagementMetrics.fromJson(Map<String, dynamic> json) =>
      ManagementMetrics(
        total: json['total'] as int,
        assigned: json['assigned'] as int,
        inProgress: json['in_progress'] as int,
        completed: json['completed'] as int,
        cancelled: json['cancelled'] as int,
        overdue: json['overdue'] as int,
        eligible: json['eligible'] as int,
        completionPercent: (json['completion_percent'] as num).toDouble(),
      );
}

class RecentFailure {
  final String assessmentTitle, employeeName, scorePoints, maximumPoints;
  final DateTime submittedAt;

  const RecentFailure({
    required this.assessmentTitle,
    required this.employeeName,
    required this.scorePoints,
    required this.maximumPoints,
    required this.submittedAt,
  });

  factory RecentFailure.fromJson(Map<String, dynamic> json) => RecentFailure(
    assessmentTitle: json['assessment_title'] as String,
    employeeName: json['employee_name'] as String,
    scorePoints: json['score_points'] as String,
    maximumPoints: json['maximum_points'] as String,
    submittedAt: DateTime.parse(json['submitted_at'] as String),
  );
}

class IncompleteEmployee {
  final int employeeId, incompleteCount, overdueCount;
  final String employeeName;

  const IncompleteEmployee({
    required this.employeeId,
    required this.employeeName,
    required this.incompleteCount,
    required this.overdueCount,
  });

  factory IncompleteEmployee.fromJson(Map<String, dynamic> json) =>
      IncompleteEmployee(
        employeeId: json['employee_id'] as int,
        employeeName: json['employee_name'] as String,
        incompleteCount: json['incomplete_assignment_count'] as int,
        overdueCount: json['overdue_assignment_count'] as int,
      );
}

class ManagementDashboard {
  final bool isCompany;
  final String dashboardMode;
  final bool canViewDetailedReports;
  final bool canExportReports;
  final bool canExportSummary;
  final bool canViewOrgChart;
  final ManagementMetrics metrics;
  final Map<String, int> summary;
  final List<DepartmentSummaryRow> departmentSummaries;
  final List<RecentFailure> recentFailures;
  final List<IncompleteEmployee> incompleteEmployees;

  ManagementDashboard({
    required this.isCompany,
    String? dashboardMode,
    this.canViewDetailedReports = true,
    this.canExportReports = true,
    this.canExportSummary = true,
    this.canViewOrgChart = true,
    required this.metrics,
    required Map<String, int> summary,
    List<DepartmentSummaryRow> departmentSummaries = const [],
    required List<RecentFailure> recentFailures,
    required List<IncompleteEmployee> incompleteEmployees,
  }) : dashboardMode = dashboardMode ?? (isCompany ? 'operational' : 'team'),
       summary = Map.unmodifiable(summary),
       departmentSummaries = List.unmodifiable(departmentSummaries),
       recentFailures = List.unmodifiable(recentFailures),
       incompleteEmployees = List.unmodifiable(incompleteEmployees);

  bool get isExecutive => dashboardMode == 'executive';
  bool get isOperational => dashboardMode == 'operational';

  factory ManagementDashboard.fromJson(Map<String, dynamic> json) {
    if (json['scope'] != 'company' && json['scope'] != 'team') {
      throw const FormatException('Invalid dashboard scope.');
    }
    final isCompany = json['scope'] == 'company';
    final rawMode = json['dashboard_mode'] as String?;
    final mode = switch (rawMode) {
      'executive' || 'operational' || 'team' => rawMode!,
      null => isCompany ? 'operational' : 'team',
      _ => throw const FormatException('Invalid dashboard mode.'),
    };
    final rawDepartments = json['department_summaries'] as List? ?? const [];
    return ManagementDashboard(
      isCompany: isCompany,
      dashboardMode: mode,
      canViewDetailedReports:
          json['can_view_detailed_reports'] as bool? ?? (mode != 'executive'),
      canExportReports:
          json['can_export_reports'] as bool? ?? (mode != 'executive'),
      canExportSummary: json['can_export_summary'] as bool? ?? true,
      canViewOrgChart:
          json['can_view_org_chart'] as bool? ?? (mode != 'executive'),
      metrics: ManagementMetrics.fromJson(
        json['metrics'] as Map<String, dynamic>,
      ),
      summary: (json['summary'] as Map<String, dynamic>).map(
        (key, value) => MapEntry(key, value as int),
      ),
      departmentSummaries: rawDepartments
          .map(
            (item) =>
                DepartmentSummaryRow.fromJson(item as Map<String, dynamic>),
          )
          .toList(),
      recentFailures: (json['recent_failures'] as List)
          .map((item) => RecentFailure.fromJson(item as Map<String, dynamic>))
          .toList(),
      incompleteEmployees: (json['incomplete_employees'] as List)
          .map(
            (item) => IncompleteEmployee.fromJson(item as Map<String, dynamic>),
          )
          .toList(),
    );
  }
}

class AssignableTrainingVersion {
  final int id;
  final int trainingId;
  final String trainingCode;
  final String trainingTitle;
  final int versionNumber;
  final String title;
  final String description;
  final String status;
  final String? publishedAt;

  const AssignableTrainingVersion({
    required this.id,
    required this.trainingId,
    required this.trainingCode,
    required this.trainingTitle,
    required this.versionNumber,
    required this.title,
    this.description = '',
    this.status = 'PUBLISHED',
    this.publishedAt,
  });

  factory AssignableTrainingVersion.fromJson(Map<String, dynamic> json) =>
      AssignableTrainingVersion(
        id: json['id'] as int,
        trainingId: (json['training_id'] ?? json['training']) as int,
        trainingCode: (json['training_code'] ?? '') as String,
        trainingTitle: (json['training_title'] ?? '') as String,
        versionNumber: json['version_number'] as int,
        title: (json['title'] ?? '') as String,
        description: (json['description'] ?? '') as String,
        status: (json['status'] ?? 'PUBLISHED') as String,
        publishedAt: json['published_at'] as String?,
      );
}

class CreatedAssignment {
  final int id;
  final int employeeId;
  final int trainingVersionId;
  final String status;
  final String source;
  final String assignedAt;
  final String? dueAt;

  const CreatedAssignment({
    required this.id,
    required this.employeeId,
    required this.trainingVersionId,
    required this.status,
    required this.source,
    required this.assignedAt,
    this.dueAt,
  });

  factory CreatedAssignment.fromJson(Map<String, dynamic> json) {
    final emp = json['employee'];
    final employeeId = emp is Map<String, dynamic>
        ? (emp['id'] as int)
        : (json['employee_id'] as int? ?? 0);
    final ver = json['training_version'];
    final trainingVersionId = ver is Map<String, dynamic>
        ? (ver['id'] as int)
        : (json['training_version_id'] as int? ?? 0);
    return CreatedAssignment(
      id: json['id'] as int,
      employeeId: employeeId,
      trainingVersionId: trainingVersionId,
      status: (json['status'] ?? 'ASSIGNED') as String,
      source: (json['source'] ?? 'MANUAL') as String,
      assignedAt: (json['assigned_at'] ?? '') as String,
      dueAt: json['due_at'] as String?,
    );
  }
}

class EmployeeAssignmentSummary {
  final int id;
  final String trainingTitle;
  final int versionNumber;
  final String status;
  final DateTime? assignedAt;
  final DateTime? dueAt;
  final DateTime? startedAt;
  final DateTime? completedAt;
  final bool isOverdue;
  final ProgressSummary? progressSummary;
  final int? trainingId;
  final int? trainingVersionId;

  const EmployeeAssignmentSummary({
    required this.id,
    required this.trainingTitle,
    required this.versionNumber,
    required this.status,
    this.assignedAt,
    this.dueAt,
    this.startedAt,
    this.completedAt,
    this.isOverdue = false,
    this.progressSummary,
    this.trainingId,
    this.trainingVersionId,
  });

  factory EmployeeAssignmentSummary.fromJson(Map<String, dynamic> json) {
    final id = (json['id'] as num?)?.toInt() ?? 0;
    final trainingId = (json['training_id'] as num?)?.toInt();
    final trainingVersionId = (json['training_version_id'] as num?)?.toInt();
    final trainingTitle =
        (json['training_title'] ?? json['trainingTitle'] ?? '') as String;
    final versionNumber =
        (json['version_number'] ??
                json['version_identifier'] ??
                json['versionNumber'] ??
                1)
            as int;
    final status = (json['status'] ?? 'ASSIGNED') as String;
    final assignedAtStr = json['assigned_at'] ?? json['assigned_date'];
    final dueAtStr = json['due_at'] ?? json['due_date'];
    final startedAtStr = json['started_at'];
    final completedAtStr = json['completed_at'] ?? json['completion_date'];
    final isOverdue = json['is_overdue'] as bool? ?? false;
    final progressJson = json['progress_summary'];

    return EmployeeAssignmentSummary(
      id: id,
      trainingTitle: trainingTitle,
      versionNumber: versionNumber,
      status: status,
      assignedAt: assignedAtStr != null
          ? DateTime.tryParse(assignedAtStr.toString())
          : null,
      dueAt: dueAtStr != null ? DateTime.tryParse(dueAtStr.toString()) : null,
      startedAt: startedAtStr != null
          ? DateTime.tryParse(startedAtStr.toString())
          : null,
      completedAt: completedAtStr != null
          ? DateTime.tryParse(completedAtStr.toString())
          : null,
      isOverdue: isOverdue,
      progressSummary: progressJson is Map<String, dynamic>
          ? ProgressSummary.fromJson(progressJson)
          : null,
      trainingId: trainingId,
      trainingVersionId: trainingVersionId,
    );
  }
}

class ManagedTraining {
  final int id;
  final String code;
  final String title;
  final String description;
  final bool isActive;
  final int? latestVersionNumber;
  final String? latestVersionStatus;

  const ManagedTraining({
    required this.id,
    required this.code,
    required this.title,
    this.description = '',
    this.isActive = true,
    this.latestVersionNumber,
    this.latestVersionStatus,
  });

  factory ManagedTraining.fromJson(Map<String, dynamic> json) =>
      ManagedTraining(
        id: json['id'] as int,
        code: (json['code'] ?? '') as String,
        title: (json['catalog_title'] ?? json['title'] ?? '') as String,
        description: (json['description'] ?? '') as String,
        isActive: (json['is_active'] ?? true) as bool,
        latestVersionNumber: (json['latest_version_number'] as num?)?.toInt(),
        latestVersionStatus: json['latest_version_status'] as String?,
      );
}

class ManagedTrainingVersionItem {
  final int id;
  final int trainingId;
  final String? trainingTitle;
  final int versionNumber;
  final String title;
  final String status;
  final String description;

  const ManagedTrainingVersionItem({
    required this.id,
    required this.trainingId,
    this.trainingTitle,
    required this.versionNumber,
    required this.title,
    required this.status,
    this.description = '',
  });

  factory ManagedTrainingVersionItem.fromJson(Map<String, dynamic> json) =>
      ManagedTrainingVersionItem(
        id: json['id'] as int,
        trainingId: (json['training_id'] ?? json['training']) as int? ?? 0,
        trainingTitle:
            (json['training_title'] ?? json['trainingTitle']) as String?,
        versionNumber:
            (json['version_number'] ?? json['versionNumber'] ?? 1) as int,
        title: (json['title'] ?? '') as String,
        status: (json['status'] ?? 'DRAFT') as String,
        description: (json['description'] ?? '') as String,
      );
}

class ManagedLessonSummary {
  final int id;
  final String title;
  final String lessonType;
  final int order;
  final bool isRequired;

  const ManagedLessonSummary({
    required this.id,
    required this.title,
    required this.lessonType,
    required this.order,
    this.isRequired = true,
  });

  factory ManagedLessonSummary.fromJson(Map<String, dynamic> json) =>
      ManagedLessonSummary(
        id: json['id'] as int,
        title: (json['title'] ?? '') as String,
        lessonType:
            (json['lesson_type'] ?? json['lessonType'] ?? 'TEXT') as String,
        order: (json['order'] as num?)?.toInt() ?? 0,
        isRequired: (json['is_required'] ?? json['isRequired'] ?? true) as bool,
      );
}

class ManagedModule {
  final int id;
  final String title;
  final String description;
  final int order;
  final List<ManagedLessonSummary> lessons;

  const ManagedModule({
    required this.id,
    required this.title,
    this.description = '',
    required this.order,
    this.lessons = const [],
  });

  factory ManagedModule.fromJson(Map<String, dynamic> json) {
    final rawLessons = json['lessons'] as List<dynamic>? ?? [];
    final lessons =
        rawLessons
            .map(
              (l) => ManagedLessonSummary.fromJson(l as Map<String, dynamic>),
            )
            .toList()
          ..sort((a, b) => a.order.compareTo(b.order));

    return ManagedModule(
      id: json['id'] as int,
      title: (json['title'] ?? '') as String,
      description: (json['description'] ?? '') as String,
      order: (json['order'] as num?)?.toInt() ?? 0,
      lessons: List.unmodifiable(lessons),
    );
  }
}

class ManagedVersionDetail {
  final int id;
  final int? trainingId;
  final String? trainingTitle;
  final String? trainingCode;
  final int versionNumber;
  final String title;
  final String status;
  final String deliveryType;
  final String description;
  final String learningObjectives;
  final String changeSummary;
  final String? publicationRevision;
  final List<ManagedModule> modules;

  const ManagedVersionDetail({
    required this.id,
    this.trainingId,
    this.trainingTitle,
    this.trainingCode,
    required this.versionNumber,
    required this.title,
    required this.status,
    this.deliveryType = 'DIGITAL',
    this.description = '',
    this.learningObjectives = '',
    this.changeSummary = '',
    this.publicationRevision,
    this.modules = const [],
  });

  factory ManagedVersionDetail.fromJson(Map<String, dynamic> json) {
    final rawModules = json['modules'] as List<dynamic>? ?? [];
    final modules =
        rawModules
            .map((m) => ManagedModule.fromJson(m as Map<String, dynamic>))
            .toList()
          ..sort((a, b) => a.order.compareTo(b.order));

    return ManagedVersionDetail(
      id: json['id'] as int,
      trainingId: (json['training_id'] ?? json['training']) as int?,
      trainingTitle: json['training_title'] as String?,
      trainingCode: json['training_code'] as String?,
      versionNumber:
          (json['version_number'] ?? json['versionNumber'] ?? 1) as int,
      title: (json['title'] ?? '') as String,
      status: (json['status'] ?? 'DRAFT') as String,
      deliveryType: (json['delivery_type'] ?? 'DIGITAL') as String,
      description: (json['description'] ?? '') as String,
      learningObjectives: (json['learning_objectives'] ?? '') as String,
      changeSummary: (json['change_summary'] ?? '') as String,
      publicationRevision: json['publication_revision'] as String?,
      modules: List.unmodifiable(modules),
    );
  }
}

class ManagedModuleDetail {
  final int id;
  final int trainingVersionId;
  final String title;
  final String description;
  final int position;

  const ManagedModuleDetail({
    required this.id,
    required this.trainingVersionId,
    required this.title,
    this.description = '',
    required this.position,
  });

  factory ManagedModuleDetail.fromJson(Map<String, dynamic> json) =>
      ManagedModuleDetail(
        id: json['id'] as int,
        trainingVersionId:
            (json['training_version_id'] ?? json['training_version']) as int,
        title: (json['title'] ?? '') as String,
        description: (json['description'] ?? '') as String,
        position: (json['position'] as num?)?.toInt() ?? 0,
      );
}

class ManagedTextLessonDetail {
  final int id;
  final int moduleId;
  final int trainingVersionId;
  final String title;
  final String contentType;
  final String body;
  final int position;
  final bool isRequired;

  const ManagedTextLessonDetail({
    required this.id,
    required this.moduleId,
    required this.trainingVersionId,
    required this.title,
    this.contentType = 'TEXT',
    required this.body,
    required this.position,
    this.isRequired = true,
  });

  factory ManagedTextLessonDetail.fromJson(Map<String, dynamic> json) =>
      ManagedTextLessonDetail(
        id: json['id'] as int,
        moduleId: (json['module_id'] ?? json['module']) as int,
        trainingVersionId:
            (json['training_version_id'] ?? json['training_version']) as int,
        title: (json['title'] ?? '') as String,
        contentType: (json['content_type'] ?? 'TEXT') as String,
        body: (json['body'] ?? '') as String,
        position: (json['position'] as num?)?.toInt() ?? 0,
        isRequired: (json['is_required'] ?? true) as bool,
      );
}

class ManagedVideoLessonDetail {
  final int id;
  final int moduleId;
  final int trainingVersionId;
  final String title;
  final String contentType;
  final int position;
  final bool isRequired;
  final String minimumWatchPercent;
  final int videoDurationSeconds;
  final bool hasVideo;

  const ManagedVideoLessonDetail({
    required this.id,
    required this.moduleId,
    required this.trainingVersionId,
    required this.title,
    this.contentType = 'VIDEO',
    required this.position,
    this.isRequired = true,
    this.minimumWatchPercent = '90.00',
    this.videoDurationSeconds = 0,
    this.hasVideo = false,
  });

  factory ManagedVideoLessonDetail.fromJson(Map<String, dynamic> json) =>
      ManagedVideoLessonDetail(
        id: json['id'] as int,
        moduleId: (json['module_id'] ?? json['module']) as int,
        trainingVersionId:
            (json['training_version_id'] ?? json['training_version']) as int,
        title: (json['title'] ?? '') as String,
        contentType: (json['content_type'] ?? 'VIDEO') as String,
        position: (json['position'] as num?)?.toInt() ?? 0,
        isRequired: (json['is_required'] ?? true) as bool,
        minimumWatchPercent:
            (json['minimum_watch_percent']?.toString() ?? '90.00'),
        videoDurationSeconds:
            (json['video_duration_seconds'] as num?)?.toInt() ?? 0,
        hasVideo: (json['has_video'] as bool?) ?? false,
      );
}

const List<String> allQuestionTypes = [
  'SINGLE_CHOICE',
  'MULTIPLE_CHOICE',
  'TRUE_FALSE',
  'BEHAVIORAL',
  'DESCRIPTIVE',
];

const Set<String> quizAllowedQuestionTypes = {'SINGLE_CHOICE', 'TRUE_FALSE'};

bool isWrittenQuestionType(String questionType) {
  final normalized = questionType.trim().toUpperCase();
  return normalized == 'BEHAVIORAL' || normalized == 'DESCRIPTIVE';
}

bool isMultiSelectQuestionType(String questionType) =>
    questionType.trim().toUpperCase() == 'MULTIPLE_CHOICE';

String questionTypeDisplayLabel(String questionType) =>
    switch (questionType.trim().toUpperCase()) {
      'SINGLE_CHOICE' => 'Single choice',
      'MULTIPLE_CHOICE' => 'Multiple choice (multiple answers)',
      'TRUE_FALSE' => 'True / False',
      'BEHAVIORAL' => 'Behavioral (non-scoring)',
      'DESCRIPTIVE' => 'Descriptive (written)',
      _ => questionType,
    };

String questionTypeDescription(String questionType) => switch (questionType
    .trim()
    .toUpperCase()) {
  'SINGLE_CHOICE' =>
    'Objective question with at least two options and one correct answer.',
  'MULTIPLE_CHOICE' => 'Objective question with at least two correct options and one incorrect option.',
  'TRUE_FALSE' =>
    'Objective question with True and False options and one correct answer.',
  'BEHAVIORAL' => 'Non-scoring written reflection for final exams. Excluded from objective marks and pass/fail criteria.',
  'DESCRIPTIVE' => 'Written response for final exams, evaluated manually using your assessment criteria.',
  _ => '',
};

class ManagedAssessment {
  final int id;
  final int trainingVersionId;
  final int? moduleId;
  final String kind;
  final String title;
  final int sequence;
  final String passPercentage;
  final int maxAttempts;
  final int? timeLimitMinutes;
  final bool isRequired;
  final bool shuffleQuestions;
  final bool shuffleOptions;

  const ManagedAssessment({
    required this.id,
    required this.trainingVersionId,
    this.moduleId,
    required this.kind,
    required this.title,
    required this.sequence,
    this.passPercentage = '80.00',
    this.maxAttempts = 3,
    this.timeLimitMinutes,
    bool? isRequired,
    this.shuffleQuestions = false,
    this.shuffleOptions = false,
  }) : isRequired = isRequired ?? (kind == 'FINAL');

  bool get isFinal => kind.toUpperCase() == 'FINAL';
  bool get isQuiz => kind.toUpperCase() == 'QUIZ';

  factory ManagedAssessment.fromJson(Map<String, dynamic> json) =>
      ManagedAssessment(
        id: json['id'] as int,
        trainingVersionId:
            (json['training_version_id'] ?? json['training_version']) as int,
        moduleId: (json['module_id'] ?? json['module']) as int?,
        kind: (json['kind'] ?? 'QUIZ') as String,
        title: (json['title'] ?? '') as String,
        sequence: (json['sequence'] as num?)?.toInt() ?? 1,
        passPercentage: json['pass_percentage']?.toString() ?? '80.00',
        maxAttempts: (json['max_attempts'] as num?)?.toInt() ?? 3,
        timeLimitMinutes: (json['time_limit_minutes'] as num?)?.toInt(),
        isRequired: json['is_required'] as bool?,
        shuffleQuestions: (json['shuffle_questions'] ?? false) as bool,
        shuffleOptions: (json['shuffle_options'] ?? false) as bool,
      );
}

class ManagedAssessmentQuestion {
  final int id;
  final int assessmentId;
  final int questionRevisionId;
  final int position;
  final String points;
  final String evaluationCriteria;
  final String? minimumPassingPoints;

  const ManagedAssessmentQuestion({
    required this.id,
    required this.assessmentId,
    required this.questionRevisionId,
    required this.position,
    this.points = '1.00',
    this.evaluationCriteria = '',
    this.minimumPassingPoints,
  });

  factory ManagedAssessmentQuestion.fromJson(Map<String, dynamic> json) =>
      ManagedAssessmentQuestion(
        id: json['id'] as int,
        assessmentId: (json['assessment_id'] ?? json['assessment']) as int,
        questionRevisionId:
            (json['question_revision_id'] ?? json['question_revision']) as int,
        position: (json['position'] as num?)?.toInt() ?? 1,
        points: json['points']?.toString() ?? '1.00',
        evaluationCriteria: (json['evaluation_criteria'] ?? '').toString(),
        minimumPassingPoints: json['minimum_passing_points']?.toString(),
      );
}

class ManagedQuestion {
  final int id;
  final String code;
  final String topic;
  final bool isActive;

  const ManagedQuestion({
    required this.id,
    required this.code,
    this.topic = '',
    this.isActive = true,
  });

  factory ManagedQuestion.fromJson(Map<String, dynamic> json) =>
      ManagedQuestion(
        id: json['id'] as int,
        code: (json['code'] ?? '') as String,
        topic: (json['topic'] ?? '') as String,
        isActive: (json['is_active'] ?? true) as bool,
      );
}

class ManagedQuestionOption {
  final int id;
  final String text;
  final int position;
  final bool isCorrect;

  const ManagedQuestionOption({
    required this.id,
    required this.text,
    required this.position,
    this.isCorrect = false,
  });

  factory ManagedQuestionOption.fromJson(Map<String, dynamic> json) =>
      ManagedQuestionOption(
        id: json['id'] as int,
        text: (json['text'] ?? '') as String,
        position: (json['position'] as num?)?.toInt() ?? 1,
        isCorrect: (json['is_correct'] ?? false) as bool,
      );

  Map<String, dynamic> toJson({bool delete = false}) => {
    'id': id,
    if (delete)
      'delete': true
    else ...{
      'text': text,
      'position': position,
      'is_correct': isCorrect,
    },
  };
}

class ManagedQuestionRevisionSummary {
  final int id;
  final int questionId;
  final int revisionNumber;
  final String questionType;
  final String status;
  final DateTime? frozenAt;

  const ManagedQuestionRevisionSummary({
    required this.id,
    required this.questionId,
    required this.revisionNumber,
    this.questionType = 'SINGLE_CHOICE',
    this.status = 'DRAFT',
    this.frozenAt,
  });

  bool get isFrozen => status.toUpperCase() == 'FROZEN';
  bool get isDraft => status.toUpperCase() == 'DRAFT';

  factory ManagedQuestionRevisionSummary.fromJson(Map<String, dynamic> json) =>
      ManagedQuestionRevisionSummary(
        id: json['id'] as int,
        questionId: (json['question_id'] ?? json['question']) as int,
        revisionNumber: (json['revision_number'] as num?)?.toInt() ?? 1,
        questionType: (json['question_type'] ?? 'SINGLE_CHOICE') as String,
        status: (json['status'] ?? 'DRAFT') as String,
        frozenAt: json['frozen_at'] != null
            ? DateTime.tryParse(json['frozen_at'] as String)
            : null,
      );
}

class ManagedQuestionRevisionDetail {
  final int id;
  final int questionId;
  final int revisionNumber;
  final String questionType;
  final String status;
  final DateTime? frozenAt;
  final String prompt;
  final String explanation;
  final List<ManagedQuestionOption> options;

  const ManagedQuestionRevisionDetail({
    required this.id,
    required this.questionId,
    required this.revisionNumber,
    this.questionType = 'SINGLE_CHOICE',
    this.status = 'DRAFT',
    this.frozenAt,
    required this.prompt,
    this.explanation = '',
    this.options = const [],
  });

  bool get isFrozen => status.toUpperCase() == 'FROZEN';
  bool get isDraft => status.toUpperCase() == 'DRAFT';

  factory ManagedQuestionRevisionDetail.fromJson(Map<String, dynamic> json) =>
      ManagedQuestionRevisionDetail(
        id: json['id'] as int,
        questionId: (json['question_id'] ?? json['question']) as int,
        revisionNumber: (json['revision_number'] as num?)?.toInt() ?? 1,
        questionType: (json['question_type'] ?? 'SINGLE_CHOICE') as String,
        status: (json['status'] ?? 'DRAFT') as String,
        frozenAt: json['frozen_at'] != null
            ? DateTime.tryParse(json['frozen_at'] as String)
            : null,
        prompt: (json['prompt'] ?? '') as String,
        explanation: (json['explanation'] ?? '') as String,
        options:
            (json['options'] as List<dynamic>?)
                ?.map(
                  (e) =>
                      ManagedQuestionOption.fromJson(e as Map<String, dynamic>),
                )
                .toList() ??
            const [],
      );
}

class RoleTrainingRequirement {
  final int id;
  final int jobRoleId;
  final String jobRoleCode;
  final String jobRoleName;
  final int trainingVersionId;
  final int trainingId;
  final String trainingTitle;
  final String versionTitle;
  final int versionNumber;
  final String versionStatus;
  final int dueInDays;
  final bool isActive;
  final DateTime createdAt;
  final DateTime updatedAt;

  const RoleTrainingRequirement({
    required this.id,
    required this.jobRoleId,
    required this.jobRoleCode,
    required this.jobRoleName,
    required this.trainingVersionId,
    required this.trainingId,
    required this.trainingTitle,
    required this.versionTitle,
    required this.versionNumber,
    required this.versionStatus,
    required this.dueInDays,
    required this.isActive,
    required this.createdAt,
    required this.updatedAt,
  });

  bool get isPublished => versionStatus.toUpperCase() == 'PUBLISHED';
  bool get isRetired => versionStatus.toUpperCase() == 'RETIRED';

  factory RoleTrainingRequirement.fromJson(Map<String, dynamic> json) {
    final id = json['id'];
    if (id is! int || id <= 0) {
      throw const FormatException('Missing or invalid requirement id.');
    }
    final jobRoleId = json['job_role_id'];
    if (jobRoleId is! int || jobRoleId <= 0) {
      throw const FormatException('Missing or invalid job_role_id.');
    }
    final jobRoleCode = json['job_role_code'];
    if (jobRoleCode is! String) {
      throw const FormatException('Missing or invalid job_role_code.');
    }
    final jobRoleName = json['job_role_name'];
    if (jobRoleName is! String) {
      throw const FormatException('Missing or invalid job_role_name.');
    }
    final trainingVersionId = json['training_version_id'];
    if (trainingVersionId is! int || trainingVersionId <= 0) {
      throw const FormatException('Missing or invalid training_version_id.');
    }
    final trainingId = json['training_id'];
    if (trainingId is! int || trainingId <= 0) {
      throw const FormatException('Missing or invalid training_id.');
    }
    final trainingTitle = json['training_title'];
    if (trainingTitle is! String) {
      throw const FormatException('Missing or invalid training_title.');
    }
    final versionTitle = json['version_title'];
    if (versionTitle is! String) {
      throw const FormatException('Missing or invalid version_title.');
    }
    final versionNumber = json['version_number'];
    if (versionNumber is! int || versionNumber <= 0) {
      throw const FormatException('Missing or invalid version_number.');
    }
    final versionStatus = json['version_status'];
    if (versionStatus is! String || versionStatus.trim().isEmpty) {
      throw const FormatException('Missing or invalid version_status.');
    }
    final dueInDays = json['due_in_days'];
    if (dueInDays is! int || dueInDays < 0) {
      throw const FormatException('Missing or invalid due_in_days.');
    }
    final isActive = json['is_active'];
    if (isActive is! bool) {
      throw const FormatException('Missing or invalid is_active.');
    }
    final createdAtStr = json['created_at'];
    if (createdAtStr is! String) {
      throw const FormatException('Missing or invalid created_at.');
    }
    final updatedAtStr = json['updated_at'];
    if (updatedAtStr is! String) {
      throw const FormatException('Missing or invalid updated_at.');
    }

    final createdAt = DateTime.tryParse(createdAtStr);
    if (createdAt == null) {
      throw const FormatException('Invalid created_at timestamp.');
    }
    final updatedAt = DateTime.tryParse(updatedAtStr);
    if (updatedAt == null) {
      throw const FormatException('Invalid updated_at timestamp.');
    }

    return RoleTrainingRequirement(
      id: id,
      jobRoleId: jobRoleId,
      jobRoleCode: jobRoleCode,
      jobRoleName: jobRoleName,
      trainingVersionId: trainingVersionId,
      trainingId: trainingId,
      trainingTitle: trainingTitle,
      versionTitle: versionTitle,
      versionNumber: versionNumber,
      versionStatus: versionStatus,
      dueInDays: dueInDays,
      isActive: isActive,
      createdAt: createdAt,
      updatedAt: updatedAt,
    );
  }
}

class RoleBatchResult {
  final int roleRequirementId;
  final int jobRoleId;
  final int trainingVersionId;
  final int createdCount;
  final int skippedCount;

  const RoleBatchResult({
    required this.roleRequirementId,
    required this.jobRoleId,
    required this.trainingVersionId,
    required this.createdCount,
    required this.skippedCount,
  });

  int get totalTargets => createdCount + skippedCount;

  factory RoleBatchResult.fromJson(Map<String, dynamic> json) {
    final roleRequirementId = json['role_requirement_id'] ?? json['id'];
    if (roleRequirementId is! int || roleRequirementId <= 0) {
      throw const FormatException('Missing or invalid role_requirement_id.');
    }
    final jobRoleId = json['job_role_id'];
    if (jobRoleId is! int || jobRoleId <= 0) {
      throw const FormatException('Missing or invalid job_role_id.');
    }
    final trainingVersionId = json['training_version_id'];
    if (trainingVersionId is! int || trainingVersionId <= 0) {
      throw const FormatException('Missing or invalid training_version_id.');
    }
    final createdCount = json['created_count'];
    if (createdCount is! int || createdCount < 0) {
      throw const FormatException('Missing or invalid created_count.');
    }
    final skippedCount = json['skipped_count'];
    if (skippedCount is! int || skippedCount < 0) {
      throw const FormatException('Missing or invalid skipped_count.');
    }

    return RoleBatchResult(
      roleRequirementId: roleRequirementId,
      jobRoleId: jobRoleId,
      trainingVersionId: trainingVersionId,
      createdCount: createdCount,
      skippedCount: skippedCount,
    );
  }
}

enum RoleRequirementOptionKind {
  jobRoles('job_roles', 'job role'),
  trainingVersions('training_versions', 'training version');

  final String queryParam;
  final String label;

  const RoleRequirementOptionKind(this.queryParam, this.label);
}

class RoleRequirementOption {
  final int id;
  final String label;

  const RoleRequirementOption({required this.id, required this.label});

  factory RoleRequirementOption.fromJson(Map<String, dynamic> json) {
    final id = json['id'];
    if (id is! int || id <= 0) {
      throw const FormatException('Missing or invalid option id.');
    }
    final label = json['label'];
    if (label is! String || label.trim().isEmpty) {
      throw const FormatException('Missing or invalid option label.');
    }
    return RoleRequirementOption(id: id, label: label.trim());
  }

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is RoleRequirementOption &&
          runtimeType == other.runtimeType &&
          id == other.id &&
          label == other.label;

  @override
  int get hashCode => Object.hash(id, label);

  @override
  String toString() => 'RoleRequirementOption(id: $id, label: $label)';
}

class ManagedCertificate {
  final int id;
  final String certificateNumber;
  final String trainingTitle;
  final int versionNumber;
  final DateTime issuedAt;
  final bool isRevoked;
  final String employeeName;
  final String employeeCode;
  final DateTime? revokedAt;

  const ManagedCertificate({
    required this.id,
    required this.certificateNumber,
    required this.trainingTitle,
    required this.versionNumber,
    required this.issuedAt,
    required this.isRevoked,
    required this.employeeName,
    required this.employeeCode,
    this.revokedAt,
  });

  factory ManagedCertificate.fromJson(Map<String, dynamic> json) {
    final id = json['id'];
    if (id is! int || id <= 0) {
      throw const FormatException('Invalid certificate id.');
    }
    final certificateNumber = json['certificate_number'];
    if (certificateNumber is! String || certificateNumber.isEmpty) {
      throw const FormatException('Invalid certificate_number.');
    }
    final trainingTitle = json['training_title'];
    if (trainingTitle is! String) {
      throw const FormatException('Invalid training_title.');
    }
    final versionNumber = json['version_number'];
    if (versionNumber is! int || versionNumber < 1) {
      throw const FormatException('Invalid version_number.');
    }
    final issuedAtRaw = json['issued_at'];
    if (issuedAtRaw is! String) {
      throw const FormatException('Invalid issued_at.');
    }
    final issuedAt = DateTime.tryParse(issuedAtRaw);
    if (issuedAt == null) {
      throw const FormatException('Cannot parse issued_at timestamp.');
    }
    final isRevoked = json['is_revoked'];
    if (isRevoked is! bool) {
      throw const FormatException('Invalid is_revoked flag.');
    }
    final employeeName = json['employee_name'];
    if (employeeName is! String) {
      throw const FormatException('Invalid employee_name.');
    }
    final employeeCode = json['employee_code'];
    if (employeeCode is! String) {
      throw const FormatException('Invalid employee_code.');
    }
    final revokedAtRaw = json['revoked_at'];
    DateTime? revokedAt;
    if (revokedAtRaw != null) {
      if (revokedAtRaw is! String) {
        throw const FormatException('Invalid revoked_at.');
      }
      revokedAt = DateTime.tryParse(revokedAtRaw);
      if (revokedAt == null) {
        throw const FormatException('Cannot parse revoked_at timestamp.');
      }
    }
    return ManagedCertificate(
      id: id,
      certificateNumber: certificateNumber,
      trainingTitle: trainingTitle,
      versionNumber: versionNumber,
      issuedAt: issuedAt,
      isRevoked: isRevoked,
      employeeName: employeeName,
      employeeCode: employeeCode,
      revokedAt: revokedAt,
    );
  }
}

class ManagedCertificateDetail {
  final int id;
  final String certificateNumber;
  final String trainingTitle;
  final int versionNumber;
  final DateTime issuedAt;
  final bool isRevoked;
  final String employeeName;
  final String employeeCode;
  final DateTime? revokedAt;
  final String? revocationReason;
  final CertificateDesign design;

  const ManagedCertificateDetail({
    required this.id,
    required this.certificateNumber,
    required this.trainingTitle,
    required this.versionNumber,
    required this.issuedAt,
    required this.isRevoked,
    required this.employeeName,
    required this.employeeCode,
    this.revokedAt,
    this.revocationReason,
    this.design = CertificateDesign.legacy,
  });

  factory ManagedCertificateDetail.fromJson(Map<String, dynamic> json) {
    final base = ManagedCertificate.fromJson(json);
    final reason = json['revocation_reason'];
    if (reason != null && reason is! String) {
      throw const FormatException('Invalid revocation_reason.');
    }
    return ManagedCertificateDetail(
      id: base.id,
      certificateNumber: base.certificateNumber,
      trainingTitle: base.trainingTitle,
      versionNumber: base.versionNumber,
      issuedAt: base.issuedAt,
      isRevoked: base.isRevoked,
      employeeName: base.employeeName,
      employeeCode: base.employeeCode,
      revokedAt: base.revokedAt,
      revocationReason: reason as String?,
      design: CertificateDesign.fromJson(json),
    );
  }
}

class CertificateRevocationResult {
  final int id;
  final bool isRevoked;
  final DateTime revokedAt;

  const CertificateRevocationResult({
    required this.id,
    required this.isRevoked,
    required this.revokedAt,
  });

  factory CertificateRevocationResult.fromJson(Map<String, dynamic> json) {
    final id = json['id'];
    if (id is! int || id <= 0) {
      throw const FormatException('Invalid certificate id.');
    }
    final isRevoked = json['is_revoked'];
    if (isRevoked is! bool) {
      throw const FormatException('Invalid is_revoked.');
    }
    final revokedAtRaw = json['revoked_at'];
    if (revokedAtRaw is! String) {
      throw const FormatException('Invalid revoked_at.');
    }
    final revokedAt = DateTime.tryParse(revokedAtRaw);
    if (revokedAt == null) {
      throw const FormatException('Cannot parse revoked_at timestamp.');
    }
    return CertificateRevocationResult(
      id: id,
      isRevoked: isRevoked,
      revokedAt: revokedAt,
    );
  }
}

class DashboardPeriodQuery {
  final String dateBasis;
  final String? period;
  final String? dateFrom;
  final String? dateTo;

  const DashboardPeriodQuery({
    this.dateBasis = 'assigned_at',
    this.period,
    this.dateFrom,
    this.dateTo,
  });

  bool get isDefault =>
      dateBasis == 'assigned_at' &&
      (period == null || period!.isEmpty) &&
      (dateFrom == null || dateFrom!.isEmpty) &&
      (dateTo == null || dateTo!.isEmpty);

  DashboardPeriodQuery copyWith({
    String? dateBasis,
    String? period,
    String? dateFrom,
    String? dateTo,
    bool clearPeriod = false,
    bool clearDateFrom = false,
    bool clearDateTo = false,
  }) {
    return DashboardPeriodQuery(
      dateBasis: dateBasis ?? this.dateBasis,
      period: clearPeriod ? null : (period ?? this.period),
      dateFrom: clearDateFrom ? null : (dateFrom ?? this.dateFrom),
      dateTo: clearDateTo ? null : (dateTo ?? this.dateTo),
    );
  }

  Map<String, dynamic> toQueryParameters() {
    final params = <String, dynamic>{};
    if (dateBasis.isNotEmpty) params['date_basis'] = dateBasis;
    if (period != null && period!.isNotEmpty) params['period'] = period;
    if (dateFrom != null && dateFrom!.isNotEmpty) {
      params['date_from'] = dateFrom;
    }
    if (dateTo != null && dateTo!.isNotEmpty) {
      params['date_to'] = dateTo;
    }
    return params;
  }

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is DashboardPeriodQuery &&
          runtimeType == other.runtimeType &&
          dateBasis == other.dateBasis &&
          period == other.period &&
          dateFrom == other.dateFrom &&
          dateTo == other.dateTo;

  @override
  int get hashCode => Object.hash(dateBasis, period, dateFrom, dateTo);
}

class DepartmentSummaryRow {
  final int? departmentId;
  final String departmentCode;
  final String departmentName;
  final bool isActive;
  final int activeEmployeeCount;
  final int total;
  final int assigned;
  final int inProgress;
  final int completed;
  final int cancelled;
  final int overdue;
  final int eligible;
  final double completionPercent;

  const DepartmentSummaryRow({
    required this.departmentId,
    required this.departmentCode,
    required this.departmentName,
    required this.isActive,
    required this.activeEmployeeCount,
    required this.total,
    required this.assigned,
    required this.inProgress,
    required this.completed,
    required this.cancelled,
    required this.overdue,
    required this.eligible,
    required this.completionPercent,
  });

  factory DepartmentSummaryRow.fromJson(Map<String, dynamic> json) =>
      DepartmentSummaryRow(
        departmentId: json['department_id'] as int?,
        departmentCode: (json['department_code'] as String?) ?? '',
        departmentName: (json['department_name'] as String?) ?? '',
        isActive: (json['is_active'] as bool?) ?? true,
        activeEmployeeCount: (json['active_employee_count'] as int?) ?? 0,
        total: json['total'] as int,
        assigned: json['assigned'] as int,
        inProgress: json['in_progress'] as int,
        completed: json['completed'] as int,
        cancelled: json['cancelled'] as int,
        overdue: json['overdue'] as int,
        eligible: json['eligible'] as int,
        completionPercent: (json['completion_percent'] as num).toDouble(),
      );
}

class DepartmentSummaryPage {
  final bool isCompany;
  final bool isAggregateOnly;
  final bool canExportSummary;
  final ManagementMetrics metrics;
  final List<DepartmentSummaryRow> results;

  DepartmentSummaryPage({
    required this.isCompany,
    required this.isAggregateOnly,
    required this.canExportSummary,
    required this.metrics,
    required List<DepartmentSummaryRow> results,
  }) : results = List.unmodifiable(results);

  factory DepartmentSummaryPage.fromJson(Map<String, dynamic> json) {
    final scope = json['scope'];
    if (scope != 'company' && scope != 'team') {
      throw const FormatException('Invalid department summary scope.');
    }
    return DepartmentSummaryPage(
      isCompany: scope == 'company',
      isAggregateOnly: (json['is_aggregate_only'] as bool?) ?? true,
      canExportSummary: (json['can_export_summary'] as bool?) ?? false,
      metrics: ManagementMetrics.fromJson(
        json['metrics'] as Map<String, dynamic>,
      ),
      results: (json['results'] as List)
          .map(
            (item) =>
                DepartmentSummaryRow.fromJson(item as Map<String, dynamic>),
          )
          .toList(),
    );
  }
}

class OrganizationChartQuery {
  final int? departmentId;
  final bool includeInactive;

  const OrganizationChartQuery({
    this.departmentId,
    this.includeInactive = false,
  });

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is OrganizationChartQuery &&
          runtimeType == other.runtimeType &&
          departmentId == other.departmentId &&
          includeInactive == other.includeInactive;

  @override
  int get hashCode => Object.hash(departmentId, includeInactive);
}

class OrganizationChartDepartment {
  final int id;
  final String code;
  final String name;

  const OrganizationChartDepartment({
    required this.id,
    required this.code,
    required this.name,
  });

  factory OrganizationChartDepartment.fromJson(Map<String, dynamic> json) =>
      OrganizationChartDepartment(
        id: json['id'] as int,
        code: (json['code'] as String?) ?? '',
        name: (json['name'] as String?) ?? '',
      );
}

class OrganizationChartNode {
  final int id;
  final String employeeCode;
  final String displayName;
  final String designation;
  final OrganizationReference? department;
  final OrganizationReference? jobRole;
  final bool isActive;
  final int directReportCount;
  final int descendantCount;
  final bool canViewProfile;
  final List<OrganizationChartNode> children;

  OrganizationChartNode({
    required this.id,
    required this.employeeCode,
    required this.displayName,
    required this.designation,
    required this.department,
    required this.jobRole,
    required this.isActive,
    required this.directReportCount,
    required this.descendantCount,
    required this.canViewProfile,
    required List<OrganizationChartNode> children,
  }) : children = List.unmodifiable(children);

  factory OrganizationChartNode.fromJson(Map<String, dynamic> json) {
    final rawDept = json['department'] as Map<String, dynamic>?;
    final rawRole = json['job_role'] as Map<String, dynamic>?;
    return OrganizationChartNode(
      id: json['id'] as int,
      employeeCode: (json['employee_code'] as String?) ?? '',
      displayName: (json['display_name'] as String?) ?? '',
      designation: (json['designation'] as String?) ?? '',
      department: rawDept == null
          ? null
          : OrganizationReference.fromJson(rawDept),
      jobRole: rawRole == null ? null : OrganizationReference.fromJson(rawRole),
      isActive: (json['is_active'] as bool?) ?? true,
      directReportCount: (json['direct_report_count'] as int?) ?? 0,
      descendantCount: (json['descendant_count'] as int?) ?? 0,
      canViewProfile: (json['can_view_profile'] as bool?) ?? false,
      children: (json['children'] as List? ?? const [])
          .map(
            (child) =>
                OrganizationChartNode.fromJson(child as Map<String, dynamic>),
          )
          .toList(),
    );
  }
}

class OrganizationChartData {
  final bool isCompany;
  final bool includeInactive;
  final bool canIncludeInactive;
  final int totalNodes;
  final List<OrganizationChartDepartment> departments;
  final List<OrganizationChartNode> roots;

  OrganizationChartData({
    required this.isCompany,
    required this.includeInactive,
    required this.canIncludeInactive,
    required this.totalNodes,
    required List<OrganizationChartDepartment> departments,
    required List<OrganizationChartNode> roots,
  }) : departments = List.unmodifiable(departments),
       roots = List.unmodifiable(roots);

  factory OrganizationChartData.fromJson(Map<String, dynamic> json) {
    final scope = json['scope'];
    if (scope != 'company' && scope != 'team') {
      throw const FormatException('Invalid organization chart scope.');
    }
    return OrganizationChartData(
      isCompany: scope == 'company',
      includeInactive: (json['include_inactive'] as bool?) ?? false,
      canIncludeInactive: (json['can_include_inactive'] as bool?) ?? false,
      totalNodes: (json['total_nodes'] as int?) ?? 0,
      departments: (json['departments'] as List? ?? const [])
          .map(
            (d) =>
                OrganizationChartDepartment.fromJson(d as Map<String, dynamic>),
          )
          .toList(),
      roots: (json['roots'] as List? ?? const [])
          .map((r) => OrganizationChartNode.fromJson(r as Map<String, dynamic>))
          .toList(),
    );
  }
}
