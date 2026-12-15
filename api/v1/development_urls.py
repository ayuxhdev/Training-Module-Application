from django.urls import path

from . import development_management_views as mgmt_views
from . import development_views as views


app_name = "development"

urlpatterns = [
    path("capabilities/", views.DevelopmentCapabilitiesView.as_view(), name="capabilities"),
    path("competencies/", views.CompetencyMatrixView.as_view(), name="competencies"),
    path("competency-filters/", mgmt_views.CompetencyFilterOptionsView.as_view(), name="competency-filters"),
    path(
        "competencies/<int:employee_id>/<int:competency_id>/history/",
        mgmt_views.CompetencyHistoryView.as_view(),
        name="competency-history",
    ),
    path("competency-config-options/", mgmt_views.CompetencyConfigOptionsView.as_view(), name="competency-config-options"),
    path("competency-config/<slug:section>/", mgmt_views.CompetencyConfigListView.as_view(), name="competency-config"),
    path(
        "competency-config/<slug:section>/<int:pk>/",
        mgmt_views.CompetencyConfigDetailView.as_view(),
        name="competency-config-detail",
    ),
    path("observations/", views.TrainingObservationListView.as_view(), name="observations"),
    path("observation-targets/", mgmt_views.ObservationTargetsView.as_view(), name="observation-targets"),
    path("observations/<int:pk>/", views.TrainingObservationDetailView.as_view(), name="observation-detail"),
    path("follow-ups/", views.FollowupListView.as_view(), name="follow-ups"),
    path("followup-subjects/", mgmt_views.FollowupSubjectsView.as_view(), name="followup-subjects"),
    path("followup-reviewers/", mgmt_views.FollowupReviewersView.as_view(), name="followup-reviewers"),
    path("followup-options/", mgmt_views.FollowupOptionsView.as_view(), name="followup-options"),
    path("follow-ups/<int:pk>/", views.FollowupDetailView.as_view(), name="follow-up-detail"),
    path("plans/", views.DevelopmentPlanListView.as_view(), name="plans"),
    path("plan-subjects/", mgmt_views.PlanSubjectsView.as_view(), name="plan-subjects"),
    path("plan-reviewers/", mgmt_views.PlanReviewersView.as_view(), name="plan-reviewers"),
    path("plans/<int:pk>/", views.DevelopmentPlanDetailView.as_view(), name="plan-detail"),
    path("plans/<int:pk>/transition/", mgmt_views.PlanTransitionView.as_view(), name="plan-transition"),
    path("plans/<int:pk>/milestone-options/", mgmt_views.PlanMilestoneOptionsView.as_view(), name="plan-milestone-options"),
    path("plans/<int:pk>/milestones/", mgmt_views.PlanMilestoneSaveView.as_view(), name="plan-milestones"),
    path(
        "plans/<int:pk>/milestones/<int:milestone_id>/remove/",
        mgmt_views.PlanMilestoneRemoveView.as_view(),
        name="plan-milestone-remove",
    ),
    path(
        "plans/<int:pk>/milestones/<int:milestone_id>/progress/",
        mgmt_views.PlanMilestoneProgressView.as_view(),
        name="plan-milestone-progress",
    ),
    path("requests/", views.TrainingRequestListView.as_view(), name="requests"),
    path("requests/<int:pk>/review/", views.TrainingRequestReviewView.as_view(), name="request-review"),
    path("request-subjects/", views.RequestSubjectsView.as_view(), name="request-subjects"),
    path("request-training/", views.RequestTrainingView.as_view(), name="request-training"),
    path("paths/", views.LearningPathListView.as_view(), name="paths"),
    path("paths/<int:pk>/", views.LearningPathDetailView.as_view(), name="path-detail"),
    path("path-catalog/", mgmt_views.LearningPathCatalogView.as_view(), name="path-catalog"),
    path("path-options/", mgmt_views.LearningPathOptionsView.as_view(), name="path-options"),
    path("path-catalog/<int:pk>/", mgmt_views.LearningPathCatalogDetailView.as_view(), name="path-catalog-detail"),
    path("path-catalog/<int:pk>/steps/", mgmt_views.LearningPathStepSaveView.as_view(), name="path-steps"),
    path(
        "path-catalog/<int:pk>/steps/<int:step_id>/remove/",
        mgmt_views.LearningPathStepRemoveView.as_view(),
        name="path-step-remove",
    ),
    path("path-catalog/<int:pk>/transition/", mgmt_views.LearningPathTransitionView.as_view(), name="path-transition"),
    path(
        "path-catalog/<int:pk>/enroll-subjects/",
        mgmt_views.LearningPathEnrollSubjectsView.as_view(),
        name="path-enroll-subjects",
    ),
    path("path-catalog/<int:pk>/enroll/", mgmt_views.LearningPathEnrollView.as_view(), name="path-enroll"),
    path("prerequisites/", mgmt_views.PrerequisiteListView.as_view(), name="prerequisites"),
    path("prerequisite-options/", mgmt_views.PrerequisiteOptionsView.as_view(), name="prerequisite-options"),
    path("prerequisites/<int:pk>/disable/", mgmt_views.PrerequisiteDisableView.as_view(), name="prerequisite-disable"),
    path("calendar/", views.TrainingCalendarView.as_view(), name="calendar"),
    path("feedback-assignments/", views.FeedbackAssignmentListView.as_view(), name="feedback-assignments"),
    path("feedback/<int:pk>/", views.TrainingFeedbackView.as_view(), name="feedback"),
    path("practical-participants/", views.PracticalParticipantListView.as_view(), name="practical-participants"),
    path("practical/<int:pk>/", views.PracticalEvaluationView.as_view(), name="practical"),
]
