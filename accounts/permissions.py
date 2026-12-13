from functools import wraps

from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.http import Http404


def org_required(view):
    """Logged-in user who belongs to an organization."""
    @login_required
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.organization_id:
            raise PermissionDenied("Your account is not part of a workspace.")
        return view(request, *args, **kwargs)
    return wrapper


def manager_required(view):
    @org_required
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_manager:
            raise PermissionDenied("Only managers and admins can do this.")
        return view(request, *args, **kwargs)
    return wrapper


def admin_required(view):
    @org_required
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_org_admin:
            raise PermissionDenied("Only admins can do this.")
        return view(request, *args, **kwargs)
    return wrapper


def phase2():
    """True when Semester 2 features (team, territories, pipeline, audit log) are switched on."""
    return settings.LEADLENS_PHASE >= 2


def phase2_required(view):
    """Hide a Semester 2 page completely while LEADLENS_PHASE is 1."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not phase2():
            raise Http404("This feature arrives in Semester 2.")
        return view(request, *args, **kwargs)
    return wrapper
