"""Permission helpers for campus_issues, based strictly on User.role."""

from apps.accounts.permissions import STUDENT_ROLES, is_student_like


def can_create_issue(user) -> bool:
    """Only STUDENT and CLUB_MANAGER can create issues."""
    return is_student_like(user)


def can_view_issue(user, issue) -> bool:
    """Any authenticated user can view issues."""
    return bool(user and user.is_authenticated)


__all__ = ["STUDENT_ROLES", "can_create_issue", "can_view_issue"]
