from django.urls import path

from . import competency_views as views


app_name = "competency"

urlpatterns = [
    path("", views.matrix, name="matrix"),
    path("<int:employee_pk>/history/<int:competency_pk>/", views.history, name="history"),
    path("evaluations/", views.observations, name="observations"),
    path("evaluations/new/", views.observation_create, name="observation-create"),
    path("evaluations/<int:pk>/", views.observation_detail, name="observation-detail"),
    path("follow-ups/", views.followups, name="followups"),
    path("follow-ups/new/", views.followup_create, name="followup-create"),
    path("follow-ups/<int:pk>/", views.followup_detail, name="followup-detail"),
]
