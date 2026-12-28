"""Business logic services for the campus_issues app."""

from django.core.exceptions import PermissionDenied
from django.db import transaction

from .models import Issue, IssueHistory
from .permissions import can_create_issue


def create_issue(
    *,
    author,
    title: str,
    description: str,
    category,
    location,
    gravity: int,
    photo=None,
) -> Issue:
    """Create a new issue and its initial history entry atomically."""
    if not can_create_issue(author):
        raise PermissionDenied("Seuls les étudiants peuvent créer un signalement.")

    with transaction.atomic():
        issue = Issue.objects.create(
            title=title,
            description=description,
            photo=photo,
            author=author,
            category=category,
            location=location,
            gravity=gravity,
            gravity_confirmed=False,
            status=Issue.Status.NEW,
            duplicate_of=None,
            resolved_at=None,
        )
        IssueHistory.objects.create(
            issue=issue,
            old_status="",
            new_status=Issue.Status.NEW,
            actor=author,
            comment="Signalement créé.",
        )
    return issue
