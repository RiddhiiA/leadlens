from django.urls import path

from . import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("leads/", views.lead_list, name="lead_list"),
    path("leads/bulk-reassign/", views.bulk_reassign, name="bulk_reassign"),
    path("leads/<int:pk>/", views.lead_detail, name="lead_detail"),
    path("leads/<int:pk>/update/", views.lead_update, name="lead_update"),
    path("leads/<int:pk>/log/", views.lead_log, name="lead_log"),
    path("leads/<int:pk>/ai/pitch/", views.lead_ai, {"kind": "pitch"}, name="lead_ai_pitch"),
    path("leads/<int:pk>/ai/report/", views.lead_ai, {"kind": "report"}, name="lead_ai_report"),
    path("leads/<int:pk>/ai/sent/", views.lead_ai_sent, name="lead_ai_sent"),
    path("leads/<int:pk>/reassign/", views.lead_reassign, name="lead_reassign"),
    path("pipeline/", views.pipeline, name="pipeline"),
    path("pipeline/move/", views.pipeline_move, name="pipeline_move"),
]
