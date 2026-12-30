"""Display-only template filters for badges, reopen hints, and status timeline.

These helpers never perform database writes and never change business rules.
``timeline_context`` expects ``history`` (and ``duplicate_of``) prefetched by the view.
"""

from django import template
from django.utils import timezone

from ..models import Issue
from ..permissions import REOPEN_WINDOW

register = template.Library()

_STATUS_TONES = {
    Issue.Status.NEW: "primary",
    Issue.Status.VALIDATED: "info",
    Issue.Status.IN_PROGRESS: "warning",
    Issue.Status.RESOLVED: "success",
    Issue.Status.CLOSED: "neutral",
    Issue.Status.REJECTED: "danger",
    Issue.Status.DUPLICATE: "neutral",
}

_STATUS_ICONS = {
    Issue.Status.NEW: "bi-plus-circle",
    Issue.Status.VALIDATED: "bi-check2-circle",
    Issue.Status.IN_PROGRESS: "bi-tools",
    Issue.Status.RESOLVED: "bi-check-circle",
    Issue.Status.CLOSED: "bi-archive",
    Issue.Status.REJECTED: "bi-x-circle",
    Issue.Status.DUPLICATE: "bi-files",
}

_LEVEL_TONES = {
    "CRITICAL": "danger",
    "HIGH": "warning",
    "MEDIUM": "primary",
    "LOW": "neutral",
}

_LEVEL_ICONS = {
    "CRITICAL": "bi-exclamation-octagon",
    "HIGH": "bi-arrow-up-circle",
    "MEDIUM": "bi-dash-circle",
    "LOW": "bi-arrow-down-circle",
}

_TIMELINE_STEPS = (
    (Issue.Status.NEW, "Nouveau"),
    (Issue.Status.VALIDATED, "Validé"),
    (Issue.Status.IN_PROGRESS, "En cours"),
    (Issue.Status.RESOLVED, "Résolu"),
    (Issue.Status.CLOSED, "Clôturé"),
)

_TIMELINE_ICONS = {
    Issue.Status.NEW: "bi-plus-lg",
    Issue.Status.VALIDATED: "bi-check2",
    Issue.Status.IN_PROGRESS: "bi-tools",
    Issue.Status.RESOLVED: "bi-check-circle",
    Issue.Status.CLOSED: "bi-flag",
}


@register.filter
def status_tone(status_code):
    """Return the visual tone name for an issue status badge."""
    return _STATUS_TONES.get(status_code, "neutral")


@register.filter
def status_icon(status_code):
    """Return the Bootstrap Icons class name for an issue status."""
    return _STATUS_ICONS.get(status_code, "bi-circle")


@register.filter
def level_tone(level_code):
    """Return the visual tone name for a computed priority level code."""
    return _LEVEL_TONES.get(level_code, "neutral")


@register.filter
def level_icon(level_code):
    """Return the Bootstrap Icons class name for a computed priority level."""
    return _LEVEL_ICONS.get(level_code, "bi-dash-circle")


@register.filter
def reopen_remaining(issue):
    """Return a human-readable remaining reopen duration (display only)."""
    if not issue.resolved_at:
        return ""
    remaining = (issue.resolved_at + REOPEN_WINDOW) - timezone.now()
    total_seconds = int(remaining.total_seconds())
    if total_seconds <= 0:
        return ""
    days = total_seconds // 86400
    hours = (total_seconds % 86400) // 3600
    if days >= 1:
        label = f"{days} jour{'s' if days > 1 else ''}"
        return f"{label} et {hours} h" if hours else label
    rounded_hours = max(1, total_seconds // 3600)
    return f"{rounded_hours} heure{'s' if rounded_hours > 1 else ''}"


@register.filter
def timeline_context(issue):
    """Build display state for the five-step progress timeline and end branches.

    Purely presentational: derives step states from ``issue.status`` and reads
    timestamps from the already-prefetched ``issue.history`` manager.
    """
    history_entries = list(issue.history.all())
    latest_by_status = {}
    for entry in history_entries:
        if entry.new_status not in latest_by_status:
            latest_by_status[entry.new_status] = entry.created_at

    status = issue.status
    is_branch_terminal = status in (Issue.Status.REJECTED, Issue.Status.DUPLICATE)
    is_closed_final = status == Issue.Status.CLOSED
    step_codes = [code for code, _label in _TIMELINE_STEPS]
    current_index = (
        step_codes.index(status) if status in step_codes else -1
    )
    last_index = len(_TIMELINE_STEPS) - 1

    steps = []
    for index, (code, label) in enumerate(_TIMELINE_STEPS):
        if is_branch_terminal:
            state = "done" if index == 0 else "upcoming"
            before_active = False
            after_active = False
        elif is_closed_final:
            state = "done"
            before_active = index > 0
            after_active = index < last_index
        else:
            if index < current_index:
                state = "done"
            elif index == current_index:
                state = "current"
            else:
                state = "upcoming"
            before_active = index > 0 and state != "upcoming"
            after_active = state == "done" and index < last_index

        steps.append(
            {
                "code": code,
                "label": label,
                "state": state,
                "date": latest_by_status.get(code),
                "number": index + 1,
                "icon": _TIMELINE_ICONS[code],
                "before_active": before_active,
                "after_active": after_active,
            }
        )

    terminal = None
    if is_branch_terminal:
        duplicate_of = (
            issue.duplicate_of
            if status == Issue.Status.DUPLICATE and issue.duplicate_of_id
            else None
        )
        terminal = {
            "code": status,
            "label": issue.get_status_display(),
            "date": latest_by_status.get(status),
            "duplicate_of": duplicate_of,
            "is_rejected": status == Issue.Status.REJECTED,
        }

    return {"steps": steps, "terminal": terminal}
