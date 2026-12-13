from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path("login/", views.AuditedLoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("signup/", views.signup, name="signup"),
    path("team/", views.team, name="team"),
    path("team/add/", views.add_member, name="add_member"),
    path("team/territory/<int:pk>/", views.set_territory_owner, name="set_territory_owner"),
    path("audit/", views.audit_log, name="audit_log"),
]
