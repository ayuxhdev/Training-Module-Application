from django.urls import path

from . import delivery_views as views

app_name = "delivery"

urlpatterns = [
    path("calendar/", views.calendar, name="calendar"),
    path("trainers/", views.trainers, name="trainers"),
    path("trainers/new/", views.trainer_form, name="trainer-create"),
    path("trainers/<int:pk>/edit/", views.trainer_form, name="trainer-edit"),
    path("configuration/<str:mode>/", views.configuration, name="configuration"),
    path("configuration/<str:mode>/new/", views.question_form, name="question-create"),
    path("configuration/<str:mode>/<int:pk>/edit/", views.question_form, name="question-edit"),
    path("feedback/assignments/<int:assignment_id>/", views.feedback_submit, name="feedback-submit"),
    path("feedback/review/", views.feedback_review, name="feedback-review"),
    path("feedback/review/<int:pk>/", views.feedback_detail, name="feedback-detail"),
]
