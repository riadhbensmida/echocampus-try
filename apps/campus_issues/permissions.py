"""Permission helpers for campus_issues, based strictly on User.role."""

from datetime import timedelta

from django.utils import timezone

from apps.accounts.permissions import STUDENT_ROLES, is_staff_role, is_student_like

from .models import Issue

REOPEN_WINDOW = timedelta(days=7)
SUPPORTABLE_STATUSES = (
    Issue.Status.NEW,
    Issue.Status.VALIDATED,
    Issue.Status.IN_PROGRESS,
)
FEEDBACK_STATUSES = (
    Issue.Status.RESOLVED,
    Issue.Status.CLOSED,
)


def can_create_issue(user) -> bool:
    """Only STUDENT and CLUB_MANAGER can create issues."""
    return is_student_like(user)


def can_view_issue(user, issue) -> bool:
    """Any authenticated user can view issues."""
    return bool(user and user.is_authenticated)


def can_change_status(user) -> bool:
    """Only STAFF and SUPERADMIN can perform standard status transitions."""
    return is_staff_role(user)


def can_sort_by_priority(user) -> bool:
    """Only STAFF and SUPERADMIN can sort the issue list by priority."""
    return is_staff_role(user)


def can_reopen_issue(user, issue) -> bool:
    """Only the issue author, STAFF, or SUPERADMIN can reopen a resolved issue."""
    if not user or not user.is_authenticated:
        return False
    return is_staff_role(user) or user.pk == issue.author_id


def is_within_reopen_window(issue, now=None) -> bool:
    """Return True if a resolved issue is still within the 7-day reopen window."""
    if issue.resolved_at is None:
        return False
    current_time = now or timezone.now()
    return current_time <= issue.resolved_at + REOPEN_WINDOW


def is_close_window_reached(issue, now=None) -> bool:
    """Return True if more than 7 days have passed since resolved_at."""
    if issue.resolved_at is None:
        return False
    current_time = now or timezone.now()
    return current_time > issue.resolved_at + REOPEN_WINDOW


def can_support_issue(user, issue) -> bool:
    """Only STUDENT/CLUB_MANAGER can click 'Moi aussi', never on own issue."""
    if not is_student_like(user):
        return False
    if user.pk == issue.author_id:
        return False
    return True


def can_comment_issue(user, issue) -> bool:
    """Only the issue author, STAFF, or SUPERADMIN can comment on an issue."""
    if not user or not user.is_authenticated:
        return False
    return is_staff_role(user) or user.pk == issue.author_id


def can_submit_feedback(user, issue) -> bool:
    """Only the issue author (student/club manager) can rate satisfaction."""
    return is_student_like(user) and user.pk == issue.author_id


__all__ = [
    "FEEDBACK_STATUSES",
    "REOPEN_WINDOW",
    "STUDENT_ROLES",
    "SUPPORTABLE_STATUSES",
    "can_change_status",
    "can_comment_issue",
    "can_create_issue",
    "can_reopen_issue",
    "can_sort_by_priority",
    "can_submit_feedback",
    "can_support_issue",
    "can_view_issue",
    "is_close_window_reached",
    "is_within_reopen_window",
]
