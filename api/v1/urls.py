from django.urls import include, path, re_path

from .views import APINotFoundView, APIStatusView
from .auth_views import EmployeeLoginView, EmployeeRefreshView, EmployeeLogoutView, EmployeeMeView
from .password_views import PasswordChangeView
from .performance_views import (
    PerformanceEvaluationDetail, PerformanceEvaluations, PerformanceNeedDetail,
    PerformanceNeeds, PerformanceReviewers, PerformanceSubjects,
)
from .employee_login_views import EmployeeLoginChoicesView, EmployeeLoginCreateView, EmployeeLoginLinkView
from .dashboard_views import EmployeeDashboardView
from .physical_session_views import (
    PhysicalSessionAttendanceView, PhysicalSessionDetailView, PhysicalSessionEligibleAssignmentsView,
    PhysicalSessionListView, PhysicalSessionParticipantsView, PhysicalSessionStatusView,
    PhysicalSessionTrainersView, PhysicalSessionVersionsView,
)
from .exam_review_views import (
    ExaminationReviewDetailView, ExaminationReviewFinalizeView, ExaminationReviewListView,
)
from .assignment_management_views import AssignableEmployeeListView, AssignableTrainingVersionListView, ManualAssignmentCreateView
from .assignment_monitoring_views import EmployeeAssignmentListView, ManagedAssignmentDetailView
from .feedback_review_views import FeedbackReviewDetailView, FeedbackReviewListView, FeedbackReviewOptionsView
from .role_requirement_views import (
    RequirementCreationOptionsView, RequirementListView, RequirementDetailView, RequirementRevisionView,
    RoleBatchCreateView, RoleBatchOptionsView, RoleBatchPreviewView,
)
from .curriculum_management_views import (
    ModuleCreateView, ModuleDetailView, TextLessonCreateView, TextLessonDetailView,
)
from .video_management_views import VideoLessonCreateView, VideoLessonDetailView
from .assessment_management_views import (
    AssessmentManagementDetailView, AssessmentQuestionManagementDetailView,
    AssessmentQuestionManagementView, QuestionManagementDetailView, QuestionManagementView,
    QuestionRevisionFreezeView, QuestionRevisionManagementDetailView,
    QuestionRevisionManagementView, VersionAssessmentManagementView,
)
from .training_management_views import (
    TrainingCatalogDetailView, TrainingCatalogView,
    TrainingVersionDetailView, TrainingVersionHistoryView, TrainingVersionDiscoveryView,
    TrainingVersionPublicationRevisionView, TrainingVersionPublishView, TrainingVersionRetireView,
)
from .training_builder_views import (
    BuilderClone, BuilderDeliveryQuestionDetail, BuilderDeliveryQuestions, BuilderOverview, BuilderPreview,
    BuilderPublish, BuilderReadiness, BuilderRemoveOnlineContent, BuilderTranslation, BuilderTranslationApproval,
    BuilderVersionDirectory,
)
from .management_views import (
    DepartmentReferenceUpdateView, DepartmentReferenceView, EmployeeDeactivationView,
    EmployeeDirectoryDetailView, EmployeeDirectoryView, EmployeeProfileRevisionView,
    JobRoleReferenceUpdateView, JobRoleReferenceView, ManagementDashboardView, OrganizationChartView,
)
from .certificate_views import AssignmentCertificateView, CertificateDetailView, CertificateListView, CertificatePDFView
from .language_views import LanguagePreferenceView
from .certificate_management_views import (
    CertificateManagementDetailView, CertificateManagementListView, CertificateRevocationView,
)
from .assignment_report_views import (
    AssignmentReportExportView, AssignmentReportFiltersView, AssignmentReportView,
    DepartmentSummaryExportView, DepartmentSummaryReportView,
)
from .management_audit_views import AuditLogDetailView, AuditLogFiltersView, AuditLogListView
from .notification_views import (
    NotificationListView,
    NotificationReadAllView,
    NotificationReadView,
    NotificationUnreadCountView,
)
from .assessment_views import (
    AssessmentAttemptDetailView,
    AssessmentListView,
    AssessmentSaveAnswersView,
    AssessmentStartView,
    AssessmentSubmitView,
)
from .learning_views import (
	AssignmentDetailView,
	AssignmentListView,
	LessonProgressView,
	TextLessonCompletionView,
	VideoSessionEndView,
	VideoSessionMediaView,

	VideoSessionStartView,
	VideoReplayMediaView,
)

app_name = "v1"

urlpatterns = [
    path("development/", include("api.v1.development_urls")),
    path("status/", APIStatusView.as_view(), name="status"),
    path("auth/login/", EmployeeLoginView.as_view(), name="auth-login"),
    path("auth/refresh/", EmployeeRefreshView.as_view(), name="auth-refresh"),
    path("auth/logout/", EmployeeLogoutView.as_view(), name="auth-logout"),
    path("auth/me/", EmployeeMeView.as_view(), name="auth-me"),
    path("auth/password-change/", PasswordChangeView.as_view(), name="auth-password-change"),
    path("language-preference/", LanguagePreferenceView.as_view(), name="language-preference"),
    path("dashboard/", EmployeeDashboardView.as_view(), name="dashboard"),
    path("management/dashboard/", ManagementDashboardView.as_view(), name="management-dashboard"),
    path("management/performance/evaluations/", PerformanceEvaluations.as_view(), name="management-performance-evaluations"),
    path("management/performance/evaluations/<int:pk>/", PerformanceEvaluationDetail.as_view(), name="management-performance-evaluation"),
    path("management/performance/subjects/", PerformanceSubjects.as_view(), name="management-performance-subjects"),
    path("management/performance/subjects/<int:employee_pk>/reviewers/", PerformanceReviewers.as_view(), name="management-performance-reviewers"),
    path("management/performance/needs/", PerformanceNeeds.as_view(), name="management-performance-needs"),
    path("management/performance/needs/<int:pk>/", PerformanceNeedDetail.as_view(), name="management-performance-need"),
    path("management/org-chart/", OrganizationChartView.as_view(), name="management-org-chart"),
    path("management/physical-sessions/", PhysicalSessionListView.as_view(), name="management-physical-sessions"),
    path("management/physical-sessions/versions/", PhysicalSessionVersionsView.as_view(), name="management-physical-sessions-versions"),
    path("management/physical-sessions/trainers/", PhysicalSessionTrainersView.as_view(), name="management-physical-sessions-trainers"),
    path("management/physical-sessions/<int:pk>/", PhysicalSessionDetailView.as_view(), name="management-physical-sessions-detail"),
    path("management/physical-sessions/<int:pk>/status/", PhysicalSessionStatusView.as_view(), name="management-physical-sessions-status"),
    path("management/physical-sessions/<int:pk>/participants/", PhysicalSessionParticipantsView.as_view(), name="management-physical-sessions-participants"),
    path("management/physical-sessions/<int:pk>/eligible-assignments/", PhysicalSessionEligibleAssignmentsView.as_view(), name="management-physical-sessions-eligible-assignments"),
    path("management/physical-sessions/<int:pk>/participants/<int:participant_pk>/attendance/", PhysicalSessionAttendanceView.as_view(), name="management-physical-sessions-attendance"),
    path("management/exam-reviews/", ExaminationReviewListView.as_view(), name="management-exam-reviews"),
    path("management/exam-reviews/<int:pk>/", ExaminationReviewDetailView.as_view(), name="management-exam-review-detail"),
    path("management/exam-reviews/<int:pk>/finalize/", ExaminationReviewFinalizeView.as_view(), name="management-exam-review-finalize"),
    path("management/trainings/", TrainingCatalogView.as_view(), name="management-trainings"),
    path("management/trainings/<int:pk>/", TrainingCatalogDetailView.as_view(), name="management-training-detail"),
    path("management/trainings/<int:pk>/versions/", TrainingVersionHistoryView.as_view(), name="management-training-history"),
    path("management/versions/", TrainingVersionDiscoveryView.as_view(), name="management-versions"),
    path("management/versions/<int:pk>/", TrainingVersionDetailView.as_view(), name="management-version-detail"),
    path("management/builder-versions/", BuilderVersionDirectory.as_view(), name="management-builder-versions"),
    path("management/versions/<int:pk>/builder/", BuilderOverview.as_view(), name="management-builder"),
    path("management/versions/<int:pk>/builder/readiness/", BuilderReadiness.as_view(), name="management-builder-readiness"),
    path("management/versions/<int:pk>/builder/preview/", BuilderPreview.as_view(), name="management-builder-preview"),
    path("management/versions/<int:pk>/builder/clone/", BuilderClone.as_view(), name="management-builder-clone"),
    path("management/versions/<int:pk>/builder/remove-online-content/", BuilderRemoveOnlineContent.as_view(), name="management-builder-remove-online-content"),
    path("management/versions/<int:pk>/builder/publish/", BuilderPublish.as_view(), name="management-builder-publish"),
    path("management/versions/<int:pk>/builder/translation/", BuilderTranslation.as_view(), name="management-builder-translation"),
    path("management/versions/<int:pk>/builder/translation/approve/", BuilderTranslationApproval.as_view(), name="management-builder-translation-approve"),
    path("management/versions/<int:pk>/builder/config/<str:mode>/", BuilderDeliveryQuestions.as_view(), name="management-builder-config"),
    path("management/versions/<int:pk>/builder/config/<str:mode>/<int:question_pk>/", BuilderDeliveryQuestionDetail.as_view(), name="management-builder-config-detail"),
    path(
        "management/versions/<int:pk>/publication-revision/",
        TrainingVersionPublicationRevisionView.as_view(), name="management-version-publication-revision",
    ),
    path("management/versions/<int:pk>/publish/", TrainingVersionPublishView.as_view(), name="management-version-publish"),
    path("management/versions/<int:pk>/retire/", TrainingVersionRetireView.as_view(), name="management-version-retire"),
    path("management/versions/<int:version_pk>/modules/", ModuleCreateView.as_view(), name="management-module-create"),
    path("management/versions/<int:version_pk>/modules/<int:pk>/", ModuleDetailView.as_view(), name="management-module-detail"),
    path("management/versions/<int:version_pk>/modules/<int:module_pk>/text-lessons/", TextLessonCreateView.as_view(), name="management-text-lesson-create"),
    path("management/versions/<int:version_pk>/modules/<int:module_pk>/text-lessons/<int:pk>/", TextLessonDetailView.as_view(), name="management-text-lesson-detail"),
    path("management/versions/<int:version_pk>/modules/<int:module_pk>/video-lessons/", VideoLessonCreateView.as_view(), name="management-video-lesson-create"),
    path("management/versions/<int:version_pk>/modules/<int:module_pk>/video-lessons/<int:pk>/", VideoLessonDetailView.as_view(), name="management-video-lesson-detail"),
    path("management/training-versions/", AssignableTrainingVersionListView.as_view(), name="management-training-versions"),
    path("management/versions/<int:version_pk>/assessments/", VersionAssessmentManagementView.as_view(), name="management-assessments"),
    path("management/versions/<int:version_pk>/assessments/<int:pk>/", AssessmentManagementDetailView.as_view(), name="management-assessment-detail"),
    path("management/versions/<int:version_pk>/assessments/<int:assessment_pk>/questions/", AssessmentQuestionManagementView.as_view(), name="management-assessment-questions"),
    path("management/versions/<int:version_pk>/assessments/<int:assessment_pk>/questions/<int:pk>/", AssessmentQuestionManagementDetailView.as_view(), name="management-assessment-question-detail"),
    path("management/questions/", QuestionManagementView.as_view(), name="management-questions"),
    path("management/questions/<int:pk>/", QuestionManagementDetailView.as_view(), name="management-question-detail"),
    path("management/questions/<int:question_pk>/revisions/", QuestionRevisionManagementView.as_view(), name="management-question-revisions"),
    path("management/questions/<int:question_pk>/revisions/<int:pk>/", QuestionRevisionManagementDetailView.as_view(), name="management-question-revision-detail"),
    path("management/questions/<int:question_pk>/revisions/<int:pk>/freeze/", QuestionRevisionFreezeView.as_view(), name="management-question-revision-freeze"),
    path("management/role-requirements/", RequirementListView.as_view(), name="management-role-requirements"),
    path("management/role-requirements/creation-options/", RequirementCreationOptionsView.as_view(), name="management-role-requirement-creation-options"),
    path("management/role-requirements/batch-options/", RoleBatchOptionsView.as_view(), name="management-role-batch-options"),
    path("management/role-requirements/<int:pk>/", RequirementDetailView.as_view(), name="management-role-requirement-detail"),
    path("management/role-requirements/<int:pk>/revision/", RequirementRevisionView.as_view(), name="management-role-requirement-revision"),
    path("management/role-requirements/<int:pk>/assignments/", RoleBatchCreateView.as_view(), name="management-role-requirement-assign"),
    path("management/role-requirements/<int:pk>/preview/", RoleBatchPreviewView.as_view(), name="management-role-requirement-preview"),
    path("management/assignments/", ManualAssignmentCreateView.as_view(), name="management-assignment-create"),
    path("management/assignments/<int:pk>/", ManagedAssignmentDetailView.as_view(), name="management-assignment-detail"),
    path("management/assignment-employees/", AssignableEmployeeListView.as_view(), name="management-assignment-employees"),
    path("management/feedback-reviews/", FeedbackReviewListView.as_view(), name="management-feedback-reviews"),
    path("management/feedback-reviews/options/", FeedbackReviewOptionsView.as_view(), name="management-feedback-review-options"),
    path("management/feedback-reviews/<int:pk>/", FeedbackReviewDetailView.as_view(), name="management-feedback-review-detail"),
    path("management/employees/", EmployeeDirectoryView.as_view(), name="management-employees"),
    path("management/employees/<int:pk>/", EmployeeDirectoryDetailView.as_view(), name="management-employee-detail"),
    path("management/employees/<int:pk>/revision/", EmployeeProfileRevisionView.as_view(), name="management-employee-profile-revision"),
    path("management/employees/<int:employee_id>/assignments/", EmployeeAssignmentListView.as_view(), name="management-employee-assignments"),
    path("management/employees/<int:pk>/deactivate/", EmployeeDeactivationView.as_view(), name="management-employee-deactivate"),
    path("management/employees/<int:pk>/login-account/options/", EmployeeLoginChoicesView.as_view(), name="management-employee-login-options"),
    path("management/employees/<int:pk>/login-account/create/", EmployeeLoginCreateView.as_view(), name="management-employee-login-create"),
    path("management/employees/<int:pk>/login-account/link/", EmployeeLoginLinkView.as_view(), name="management-employee-login-link"),
    path("management/departments/", DepartmentReferenceView.as_view(), name="management-departments"),
    path("management/departments/<int:pk>/", DepartmentReferenceUpdateView.as_view(), name="management-department-update"),
    path("management/job-roles/", JobRoleReferenceView.as_view(), name="management-job-roles"),
    path("management/job-roles/<int:pk>/", JobRoleReferenceUpdateView.as_view(), name="management-job-role-update"),
    path("notifications/", NotificationListView.as_view(), name="notification-list"),
    path("notifications/unread-count/", NotificationUnreadCountView.as_view(), name="notification-unread-count"),
    path("notifications/read-all/", NotificationReadAllView.as_view(), name="notification-read-all"),
    path("notifications/<int:notification_id>/read/", NotificationReadView.as_view(), name="notification-read"),
    path("management/certificates/", CertificateManagementListView.as_view(), name="management-certificates"),
    path("management/reports/departments/", DepartmentSummaryReportView.as_view(), name="management-department-summary"),
    path("management/reports/departments/export/", DepartmentSummaryExportView.as_view(), name="management-department-summary-export"),
    path("management/reports/assignments/", AssignmentReportView.as_view(), name="management-assignment-report"),
    path("management/reports/assignments/export/", AssignmentReportExportView.as_view(), name="management-assignment-report-export"),
    path("management/reports/assignments/filters/", AssignmentReportFiltersView.as_view(), name="management-assignment-report-filters"),
    path("management/audit-logs/", AuditLogListView.as_view(), name="management-audit-logs"),
    path("management/audit-logs/filters/", AuditLogFiltersView.as_view(), name="management-audit-log-filters"),
    path("management/audit-logs/<int:pk>/", AuditLogDetailView.as_view(), name="management-audit-log-detail"),
    path("management/certificates/<int:pk>/", CertificateManagementDetailView.as_view(), name="management-certificate-detail"),
    path("management/certificates/<int:pk>/revoke/", CertificateRevocationView.as_view(), name="management-certificate-revoke"),
    path("certificates/", CertificateListView.as_view(), name="certificate-list"),
    path("certificates/<int:certificate_id>/", CertificateDetailView.as_view(), name="certificate-detail"),
    path("certificates/<int:certificate_id>/pdf/", CertificatePDFView.as_view(), name="certificate-pdf"),
    path("assignments/<int:assignment_id>/certificate/", AssignmentCertificateView.as_view(), name="assignment-certificate"),
    path("assignments/", AssignmentListView.as_view(), name="assignment-list"),
    path("assignments/<int:assignment_id>/", AssignmentDetailView.as_view(), name="assignment-detail"),
    path(
        "assignments/<int:assignment_id>/assessments/",
        AssessmentListView.as_view(), name="assessment-list",
    ),
    path(
        "assignments/<int:assignment_id>/assessments/<int:assessment_id>/attempts/",
        AssessmentStartView.as_view(), name="assessment-start",
    ),
    path(
        "assessment-attempts/<int:attempt_id>/",
        AssessmentAttemptDetailView.as_view(), name="assessment-attempt-detail",
    ),
    path(
        "assessment-attempts/<int:attempt_id>/answers/",
        AssessmentSaveAnswersView.as_view(), name="assessment-save-answers",
    ),
    path(
        "assessment-attempts/<int:attempt_id>/submit/",
        AssessmentSubmitView.as_view(), name="assessment-submit",
    ),
    path(
        "assignments/<int:assignment_id>/lessons/<int:lesson_id>/progress/",
        LessonProgressView.as_view(), name="lesson-progress",
    ),
    path(
        "assignments/<int:assignment_id>/lessons/<int:lesson_id>/complete/",
        TextLessonCompletionView.as_view(), name="lesson-complete",
    ),
    path(
        "assignments/<int:assignment_id>/lessons/<int:lesson_id>/replay/media/",
        VideoReplayMediaView.as_view(), name="video-replay-media",
    ),
    path(
        "assignments/<int:assignment_id>/lessons/<int:lesson_id>/sessions/",
        VideoSessionStartView.as_view(), name="video-session-start",
    ),
    path(
        "assignments/<int:assignment_id>/lessons/<int:lesson_id>/sessions/<int:session_id>/media/",
        VideoSessionMediaView.as_view(), name="video-session-media",
    ),
    path(
        "assignments/<int:assignment_id>/lessons/<int:lesson_id>/sessions/<int:session_id>/end/",
        VideoSessionEndView.as_view(), name="video-session-end",
    ),
    re_path(r"^.*$", APINotFoundView.as_view(), name="not-found"),
]
