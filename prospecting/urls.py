from django.urls import path

from . import views

urlpatterns = [
    path("", views.search_home, name="search_home"),
    path("<int:pk>/", views.search_job, name="search_job"),
    path("<int:pk>/status/", views.search_job_status, name="search_job_status"),
    path("<int:pk>/add/", views.add_to_crm, name="add_to_crm"),
    path("<int:pk>/web/", views.web_statuses, name="web_statuses"),
    path("<int:pk>/export/", views.export_job, name="export_job"),
]
