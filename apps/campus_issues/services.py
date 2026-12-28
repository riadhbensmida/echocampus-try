"""Business logic services for the campus_issues app."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from apps.accounts.services import notify
from apps.community.services import award_points

from .models import Issue, IssueHistory
from .permissions import (
    can_change_status,
    can_create_issue,
    can_reopen_issue,
    is_close_window_reached,
    is_within_reopen_window,
)

ALLOWED_TRANSITIONS = {
    Issue.Status.NEW: (
        Issue.Status.VALIDATED,
        Issue.Status.REJECTED,
        Issue.Status.DUPLICATE,
    ),
    Issue.Status.VALIDATED: (Issue.Status.IN_PROGRESS,),
    Issue.Status.IN_PROGRESS: (Issue.Status.RESOLVED,),
    Issue.Status.RESOLVED: (
        Issue.Status.CLOSED,
        Issue.Status.IN_PROGRESS,
    ),
    Issue.Status.CLOSED: (),
    Issue.Status.REJECTED: (),
    Issue.Status.DUPLICATE: (),
}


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


def get_available_transitions(user, issue, has_duplicates=None) -> list[str]:
    """Return valid next statuses that user is currently allowed to trigger."""
    if not user or not user.is_authenticated:
        return []

    if has_duplicates is None:
        has_duplicates = issue.duplicates.exists()

    available = []
    for target in ALLOWED_TRANSITIONS.get(issue.status, ()):
        if issue.status == Issue.Status.RESOLVED and target == Issue.Status.IN_PROGRESS:
            if can_reopen_issue(user, issue) and is_within_reopen_window(issue):
                available.append(target)
            continue

        if not can_change_status(user):
            continue

        if issue.status == Issue.Status.RESOLVED and target == Issue.Status.CLOSED:
            if not is_close_window_reached(issue):
                continue

        if (
            target in (Issue.Status.REJECTED, Issue.Status.DUPLICATE)
            and has_duplicates
        ):
            continue

        available.append(target)

    return available


def _build_transition_message(issue: Issue, new_status: str, comment: str) -> str:
    status_label = Issue.Status(new_status).label
    message = f"Votre signalement « {issue.title} » est passé au statut : {status_label}."
    if comment:
        message = f"{message} Motif : {comment}"
    return message


def transition_issue(
    *,
    issue_id: int,
    new_status: str,
    actor=None,
    comment: str = "",
    gravity: int | None = None,
    is_abusive: bool = False,
    duplicate_of_id: int | None = None,
    is_system: bool = False,
    expected_from_status: str | None = None,
) -> Issue:
    """Apply a workflow transition atomically while locking the issue row.

    Validates role permissions, allowed transitions, business constraints,
    updates the issue, records IssueHistory, notifies the author, and calls
    award_points when applicable — all inside one transaction.atomic().
    """
    valid_statuses = {choice.value for choice in Issue.Status}
    if new_status not in valid_statuses:
        raise ValidationError("Statut cible invalide.")

    comment = (comment or "").strip()

    with transaction.atomic():
        if duplicate_of_id is not None and duplicate_of_id != issue_id:
            ids_to_lock = sorted([issue_id, duplicate_of_id])
            locked_rows = {
                row.pk: row
                for row in Issue.objects.select_for_update()
                .select_related("author")
                .filter(pk__in=ids_to_lock)
                .order_by("pk")
            }
            issue = locked_rows.get(issue_id)
            duplicate_target = locked_rows.get(duplicate_of_id)
        else:
            issue = (
                Issue.objects.select_for_update()
                .select_related("author")
                .filter(pk=issue_id)
                .first()
            )
            duplicate_target = None

        if issue is None:
            raise Issue.DoesNotExist(f"Issue {issue_id} does not exist.")

        old_status = issue.status
        is_reopen = (
            old_status == Issue.Status.RESOLVED
            and new_status == Issue.Status.IN_PROGRESS
        )

        # Permission checks (evaluated before transition validation on reopen URL)
        if is_system:
            if not (
                old_status == Issue.Status.RESOLVED
                and new_status == Issue.Status.CLOSED
            ):
                raise ValidationError(
                    "L'action système ne peut que fermer un signalement résolu."
                )
        elif expected_from_status == Issue.Status.RESOLVED and new_status == Issue.Status.IN_PROGRESS:
            if not can_reopen_issue(actor, issue):
                raise PermissionDenied(
                    "Seuls l'auteur et l'administration peuvent rouvrir ce signalement."
                )
            if old_status != Issue.Status.RESOLVED:
                raise ValidationError(
                    "Seul un signalement résolu peut être rouvert."
                )
        elif is_reopen:
            if not can_reopen_issue(actor, issue):
                raise PermissionDenied(
                    "Seuls l'auteur et l'administration peuvent rouvrir ce signalement."
                )
        else:
            if not can_change_status(actor):
                raise PermissionDenied(
                    "Seule l'administration peut modifier le statut de ce signalement."
                )

        if expected_from_status is not None and old_status != expected_from_status:
            raise ValidationError(
                f"Transition non autorisée depuis le statut {issue.get_status_display()}."
            )

        if new_status not in ALLOWED_TRANSITIONS.get(old_status, ()):
            raise ValidationError(
                f"Transition interdite : {Issue.Status(old_status).label} → {Issue.Status(new_status).label}."
            )

        # Business rules per target status
        points_action = None

        if new_status == Issue.Status.VALIDATED:
            if gravity is not None:
                try:
                    gravity_value = int(gravity)
                except (TypeError, ValueError) as exc:
                    raise ValidationError("La gravité doit être comprise entre 1 et 4.") from exc
                if gravity_value < 1 or gravity_value > 4:
                    raise ValidationError("La gravité doit être comprise entre 1 et 4.")
                issue.gravity = gravity_value
            issue.gravity_confirmed = True
            points_action = "issue_validated"

        elif new_status == Issue.Status.REJECTED:
            if issue.duplicates.exists():
                raise ValidationError(
                    "Impossible de rejeter un signalement qui possède déjà des doublons."
                )
            if not comment:
                raise ValidationError("Un motif est obligatoire pour rejeter un signalement.")
            if is_abusive:
                points_action = "issue_rejected_abuse"

        elif new_status == Issue.Status.DUPLICATE:
            if issue.duplicates.exists():
                raise ValidationError(
                    "Impossible de marquer comme doublon un signalement qui possède déjà des doublons."
                )
            if duplicate_of_id is None:
                raise ValidationError("Vous devez sélectionner le signalement d'origine.")
            if duplicate_of_id == issue.pk:
                raise ValidationError("Un signalement ne peut pas être son propre doublon.")
            if duplicate_target is None:
                raise ValidationError("Le signalement cible est introuvable.")
            if duplicate_target.status in (Issue.Status.REJECTED, Issue.Status.DUPLICATE):
                raise ValidationError(
                    "Le signalement cible ne peut pas être rejeté ni lui-même un doublon."
                )
            issue.duplicate_of = duplicate_target

        elif is_reopen:
            if not comment:
                raise ValidationError("Un commentaire est obligatoire pour rouvrir un signalement.")
            if not is_within_reopen_window(issue):
                raise ValidationError(
                    "Le délai de 7 jours pour rouvrir ce signalement est dépassé."
                )
            issue.resolved_at = None

        elif new_status == Issue.Status.RESOLVED:
            issue.resolved_at = timezone.now()

        elif new_status == Issue.Status.CLOSED:
            if not is_close_window_reached(issue):
                raise ValidationError(
                    "Un signalement résolu ne peut être fermé qu'après 7 jours."
                )

        issue.status = new_status
        issue.save()

        history_comment = comment
        if new_status == Issue.Status.REJECTED and is_abusive:
            history_comment = f"[Abusif] {comment}"

        IssueHistory.objects.create(
            issue=issue,
            old_status=old_status,
            new_status=new_status,
            actor=None if is_system else actor,
            comment=history_comment,
        )

        notify(
            issue.author,
            _build_transition_message(issue, new_status, history_comment),
            link=reverse("campus_issues:detail", args=[issue.pk]),
        )

        if points_action:
            award_points(issue.author, points_action, issue)

        return issue
