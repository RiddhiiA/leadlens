from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied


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
