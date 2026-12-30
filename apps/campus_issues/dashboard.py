"""Read-only dashboard view served at the root URL for authenticated users."""

from django.db.models import Count, Q
from django.shortcuts import render
from django.utils import timezone

from apps.accounts.models import Notification
from apps.accounts.permissions import is_staff_role

from .models import Issue
from .permissions import (
    REOPEN_WINDOW,
    can_create_issue,
    can_reopen_issue,
    is_within_reopen_window,
)
from .services import (
    OPEN_STATUSES,
    attach_priorities,
    sort_issues_by_priority,
)

STATUS_BAR_ORDER = (
    Issue.Status.NEW,
    Issue.Status.VALIDATED,
    Issue.Status.IN_PROGRESS,
    Issue.Status.RESOLVED,
    Issue.Status.CLOSED,
    Issue.Status.REJECTED,
    Issue.Status.DUPLICATE,
)


def home_view(request):
    """Render the welcome page for visitors or the role-based dashboard for users."""
    user = request.user
    if not user.is_authenticated:
        return render(request, "home.html")

    now = timezone.now()
    if is_staff_role(user):
        context = _staff_dashboard_context(now)
        context["dashboard_kind"] = "staff"
    else:
        context = _student_dashboard_context(user, now)
        context["dashboard_kind"] = "student"

    context["can_create"] = can_create_issue(user)
    return render(request, "dashboard.html", context)


def _annotated_issues(queryset):
    return queryset.select_related(
        "author", "category", "location"
    ).annotate(support_count=Count("supports", distinct=True))


def _student_dashboard_context(user, now):
    own_issues = Issue.objects.filter(author=user)
    counts = own_issues.aggregate(
        open_count=Count("pk", filter=Q(status__in=OPEN_STATUSES)),
        resolved_count=Count("pk", filter=Q(status=Issue.Status.RESOLVED)),
        closed_count=Count("pk", filter=Q(status=Issue.Status.CLOSED)),
    )

    latest_issues = attach_priorities(
        list(
            _annotated_issues(own_issues)
            .order_by("-created_at", "-pk")[:5]
        ),
        now=now,
    )

    reopen_candidates = list(
        _annotated_issues(
            own_issues.filter(
                status=Issue.Status.RESOLVED,
                resolved_at__isnull=False,
                resolved_at__gte=now - REOPEN_WINDOW,
            )
        )
        .order_by("-resolved_at", "-pk")[:20]
    )
    reopenable_issues = [
        issue
        for issue in reopen_candidates
        if is_within_reopen_window(issue, now=now) and can_reopen_issue(user, issue)
    ][:5]

    unread_notifications = list(
        Notification.objects.filter(recipient=user, is_read=False).order_by(
            "-created_at"
        )[:4]
    )

    return {
        "open_count": counts["open_count"],
        "resolved_count": counts["resolved_count"],
        "closed_count": counts["closed_count"],
        "latest_issues": latest_issues,
        "reopenable_issues": reopenable_issues,
        "unread_notifications": unread_notifications,
    }


def _staff_dashboard_context(now):
    counts = Issue.objects.aggregate(
        new_count=Count("pk", filter=Q(status=Issue.Status.NEW)),
        in_progress_count=Count("pk", filter=Q(status=Issue.Status.IN_PROGRESS)),
        resolved_count=Count("pk", filter=Q(status=Issue.Status.RESOLVED)),
    )

    open_issues = list(
        _annotated_issues(Issue.objects.filter(status__in=OPEN_STATUSES))
    )
    attach_priorities(open_issues, now=now)
    critical_open_count = sum(
        1 for item in open_issues if item.priority.level_code == "CRITICAL"
    )
    urgent_issues = sort_issues_by_priority(open_issues)[:5]

    raw_status_counts = {
        row["status"]: row["total"]
        for row in Issue.objects.values("status").annotate(total=Count("pk"))
    }
    total_issues = sum(raw_status_counts.values())
    labels_by_status = dict(Issue.Status.choices)

    status_segments = []
    for status_code in STATUS_BAR_ORDER:
        count = raw_status_counts.get(status_code, 0)
        pct = round(count * 100.0 / total_issues, 1) if total_issues else 0
        status_segments.append(
            {
                "code": status_code,
                "label": labels_by_status[status_code],
                "count": count,
                "pct": min(max(pct, 0), 100),
            }
        )

    bar_summary = ", ".join(
        f"{seg['label']} : {seg['count']}" for seg in status_segments
    )

    return {
        "new_count": counts["new_count"],
        "in_progress_count": counts["in_progress_count"],
        "critical_open_count": critical_open_count,
        "resolved_count": counts["resolved_count"],
        "urgent_issues": urgent_issues,
        "status_segments": status_segments,
        "total_issues": total_issues,
        "bar_summary": bar_summary,
    }
