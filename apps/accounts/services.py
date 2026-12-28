"""Business logic services for the accounts app."""

from django.conf import settings

from .models import Notification
from .validators import validate_internal_link


def is_allowed_email_domain(email: str) -> bool:
    """Check whether the email domain matches ALLOWED_EMAIL_DOMAINS exactly."""
    if not email or email.count("@") != 1:
        return False
    _, domain = email.strip().lower().split("@", 1)
    if not domain:
        return False
    allowed_domains = {
        allowed.strip().lower()
        for allowed in getattr(settings, "ALLOWED_EMAIL_DOMAINS", [])
        if allowed.strip()
    }
    return domain in allowed_domains


def notify(user, message: str, link: str = "") -> Notification:
    """Create a notification for a user with a validated internal link."""
    link = link or ""
    validate_internal_link(link)
    return Notification.objects.create(
        recipient=user,
        message=message,
        link=link,
    )


def mark_notification_as_read(user, notification_id: int) -> Notification:
    """Mark a single notification owned by user as read."""
    notification = Notification.objects.get(pk=notification_id, recipient=user)
    if not notification.is_read:
        notification.is_read = True
        notification.save(update_fields=["is_read"])
    return notification


def mark_all_notifications_as_read(user) -> int:
    """Mark all unread notifications owned by user as read."""
    return Notification.objects.filter(recipient=user, is_read=False).update(
        is_read=True
    )
