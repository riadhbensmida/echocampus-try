"""Template context processors for the accounts app."""

from .models import Notification


def unread_notifications_count(request):
    """Expose the unread notification count for the authenticated user."""
    if request.user.is_authenticated:
        count = Notification.objects.filter(
            recipient=request.user,
            is_read=False,
        ).count()
    else:
        count = 0
    return {"unread_notifications_count": count}
