from django.urls import path

from . import development_views as views


app_name = "development"

urlpatterns = [
    path("capabilities/", views.DevelopmentCapabilitiesView.as_view(), name="capabilities"),
    path("competencies/", views.CompetencyMatrixView.as_view(), name="competencies"),
    path("observations/", views.TrainingObservationListView.as_view(), name="observations"),
    path("observations/<int:pk>/", views.TrainingObservationDetailView.as_view(), name="observation-detail"),
    path("follow-ups/", views.FollowupListView.as_view(), name="follow-ups"),
    path("follow-ups/<int:pk>/", views.FollowupDetailView.as_view(), name="follow-up-detail"),
    path("plans/", views.DevelopmentPlanListView.as_view(), name="plans"),
    path("plans/<int:pk>/", views.DevelopmentPlanDetailView.as_view(), name="plan-detail"),
    path("requests/", views.TrainingRequestListView.as_view(), name="requests"),
    path("requests/<int:pk>/review/", views.TrainingRequestReviewView.as_view(), name="request-review"),
    path("request-subjects/", views.RequestSubjectsView.as_view(), name="request-subjects"),
    path("request-training/", views.RequestTrainingView.as_view(), name="request-training"),
    path("paths/", views.LearningPathListView.as_view(), name="paths"),
    path("paths/<int:pk>/", views.LearningPathDetailView.as_view(), name="path-detail"),
    path("calendar/", views.TrainingCalendarView.as_view(), name="calendar"),
    path("feedback-assignments/", views.FeedbackAssignmentListView.as_view(), name="feedback-assignments"),
    path("feedback/<int:pk>/", views.TrainingFeedbackView.as_view(), name="feedback"),
    path("practical-participants/", views.PracticalParticipantListView.as_view(), name="practical-participants"),
    path("practical/<int:pk>/", views.PracticalEvaluationView.as_view(), name="practical"),
]
