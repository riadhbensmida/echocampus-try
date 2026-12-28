"""Reusable role-based permission helpers, decorators, and mixins.

All checks are based strictly on User.role, never on Django's is_staff flag.
"""

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied

from .models import User

STUDENT_ROLES = (User.Role.STUDENT, User.Role.CLUB_MANAGER)
STAFF_ROLES = (User.Role.STAFF, User.Role.SUPERADMIN)


def has_role(user, *roles) -> bool:
    """Return True if user is authenticated and has one of the given roles."""
    return bool(user and user.is_authenticated and user.role in roles)


def is_student_like(user) -> bool:
    """Return True for STUDENT and CLUB_MANAGER roles."""
    return has_role(user, *STUDENT_ROLES)


def is_staff_role(user) -> bool:
    """Return True for university STAFF and SUPERADMIN roles (not is_staff)."""
    return has_role(user, *STAFF_ROLES)


def role_required(*roles):
    """View decorator requiring login and one of the specified User.role values."""

    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if request.user.role not in roles:
                raise PermissionDenied("Vous n'avez pas l'autorisation d'accéder à cette page.")
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator


class RoleRequiredMixin(LoginRequiredMixin):
    """CBV mixin requiring login and one of the specified User.role values."""

    allowed_roles = ()

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if request.user.role not in self.allowed_roles:
            raise PermissionDenied("Vous n'avez pas l'autorisation d'accéder à cette page.")
        return super().dispatch(request, *args, **kwargs)
