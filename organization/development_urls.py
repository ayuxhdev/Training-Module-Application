"""Workforce development website routes."""

from django.urls import path

from . import development_views as views


app_name = "development"

urlpatterns = [
    path("", views.index, name="index"),
    path("plans/", views.plan_list, name="plan-list"),
    path("plans/new/", views.plan_create, name="plan-create"),
    path("plans/<int:pk>/", views.plan_detail, name="plan-detail"),
    path("plans/<int:pk>/edit/", views.plan_edit, name="plan-edit"),
    path("plans/<int:pk>/transition/<slug:action>/", views.plan_transition, name="plan-transition"),
    path("plans/<int:pk>/milestones/new/", views.milestone_edit, name="milestone-create"),
    path("plans/<int:pk>/milestones/<int:milestone_id>/edit/", views.milestone_edit, name="milestone-edit"),
    path("plans/<int:pk>/milestones/<int:milestone_id>/remove/", views.milestone_remove, name="milestone-remove"),
    path("plans/<int:pk>/milestones/<int:milestone_id>/progress/", views.milestone_progress, name="milestone-progress"),
    path("requests/", views.request_list, name="request-list"),
    path("requests/new/", views.request_create, name="request-create"),
    path("requests/<int:pk>/", views.request_detail, name="request-detail"),
    path("requests/<int:pk>/review/", views.request_review, name="request-review"),
    path("paths/", views.path_list, name="path-list"),
    path("paths/new/", views.path_edit, name="path-create"),
    path("paths/<int:pk>/", views.path_detail, name="path-detail"),
    path("paths/<int:pk>/edit/", views.path_edit, name="path-edit"),
    path("paths/<int:pk>/steps/new/", views.path_step, name="path-step-create"),
    path("paths/<int:pk>/steps/<int:step_id>/edit/", views.path_step, name="path-step-edit"),
    path("paths/<int:pk>/steps/<int:step_id>/remove/", views.path_step_remove, name="path-step-remove"),
    path("paths/<int:pk>/transition/<slug:action>/", views.path_transition, name="path-transition"),
    path("paths/<int:pk>/enroll/", views.path_enroll, name="path-enroll"),
    path("paths/enrollments/<int:pk>/", views.enrollment_detail, name="enrollment-detail"),
    path("prerequisites/", views.prerequisite_list, name="prerequisite-list"),
    path("prerequisites/<int:pk>/disable/", views.prerequisite_disable, name="prerequisite-disable"),
]
