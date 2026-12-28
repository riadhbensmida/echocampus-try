"""Business logic services for the campus_issues app."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.urls import reverse
from django.utils import timezone

from apps.accounts.permissions import is_staff_role
from apps.accounts.services import notify
from apps.community.services import award_points

from .models import Feedback, Issue, IssueComment, IssueHistory, IssueSupport
from .permissions import (
    FEEDBACK_STATUSES,
    SUPPORTABLE_STATUSES,
    can_change_status,
    can_comment_issue,
    can_create_issue,
    can_reopen_issue,
    can_submit_feedback,
    can_support_issue,
    is_close_window_reached,
    is_within_reopen_window,
)

FREQUENCY_WINDOW = timedelta(days=30)
OPEN_STATUSES = (
    Issue.Status.NEW,
    Issue.Status.VALIDATED,
    Issue.Status.IN_PROGRESS,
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


@dataclass(frozen=True)
class PriorityInfo:
    """Computed priority score breakdown for an issue (never stored in DB)."""

    gravity_points: int
    support_points: int
    frequency_points: int
    age_points: int
    score: int
    support_count: int
    similar_count: int
    full_days: int
    level_code: str
    level_label: str
    delay_label: str
    target_date: datetime
    badge_class: str
    forced_critical: bool


def compute_issue_priority(
    issue: Issue,
    *,
    support_count: int | None = None,
    similar_count: int | None = None,
    now: datetime | None = None,
) -> PriorityInfo:
    """Compute the explicit 0-100 priority score, level, and target date.

    Formula:
      - Gravity:   10 * gravity (10..40)
      - Supports:  min(support_count, 30)
      - Frequency: min(4 * R, 20), where R = other issues with same category
                   AND location in the last 30 days, excluding REJECTED and
                   including DUPLICATE.
      - Age:       min(full days since creation, 10), stopped at resolved_at.
    Gravity 4 is always Critique (48 h), regardless of score.
    """
    current_time = now or timezone.now()

    if support_count is None:
        support_count = issue.supports.count()

    if similar_count is None:
        cutoff_30d = current_time - FREQUENCY_WINDOW
        similar_count = (
            Issue.objects.filter(
                category_id=issue.category_id,
                location_id=issue.location_id,
                created_at__gte=cutoff_30d,
            )
            .exclude(pk=issue.pk)
            .exclude(status=Issue.Status.REJECTED)
            .count()
        )

    end_time = issue.resolved_at or current_time
    full_days = max(0, (end_time - issue.created_at).days)

    gravity_points = 10 * issue.gravity
    support_points = min(support_count, 30)
    frequency_points = min(4 * similar_count, 20)
    age_points = min(full_days, 10)
    score = gravity_points + support_points + frequency_points + age_points

    forced_critical = False
    if issue.gravity == 4 or score >= 70:
        level_code = "CRITICAL"
        level_label = "Critique"
        delay_label = "48 h"
        delay = timedelta(hours=48)
        badge_class = "bg-danger"
        if issue.gravity == 4 and score < 70:
            forced_critical = True
    elif score >= 45:
        level_code = "HIGH"
        level_label = "Élevé"
        delay_label = "5 jours"
        delay = timedelta(days=5)
        badge_class = "bg-warning text-dark"
    elif score >= 25:
        level_code = "MEDIUM"
        level_label = "Moyen"
        delay_label = "10 jours"
        delay = timedelta(days=10)
        badge_class = "bg-info text-dark"
    else:
        level_code = "LOW"
        level_label = "Faible"
        delay_label = "20 jours"
        delay = timedelta(days=20)
        badge_class = "bg-secondary"

    return PriorityInfo(
        gravity_points=gravity_points,
        support_points=support_points,
        frequency_points=frequency_points,
        age_points=age_points,
        score=score,
        support_count=support_count,
        similar_count=similar_count,
        full_days=full_days,
        level_code=level_code,
        level_label=level_label,
        delay_label=delay_label,
        target_date=issue.created_at + delay,
        badge_class=badge_class,
        forced_critical=forced_critical,
    )


def attach_priorities(issues, *, now: datetime | None = None) -> list[Issue]:
    """Attach .priority to each issue in constant SQL queries (no N+1).

    Expects issues to optionally carry an annotated .support_count attribute.
    Fetches all frequency counts R in a single aggregated query.
    """
    issue_list = list(issues)
    if not issue_list:
        return issue_list

    current_time = now or timezone.now()
    cutoff_30d = current_time - FREQUENCY_WINDOW

    category_ids = {item.category_id for item in issue_list}
    location_ids = {item.location_id for item in issue_list}

    pair_totals = {
        (row["category_id"], row["location_id"]): row["total"]
        for row in (
            Issue.objects.filter(
                Q(category_id__in=category_ids) & Q(location_id__in=location_ids),
                created_at__gte=cutoff_30d,
            )
            .exclude(status=Issue.Status.REJECTED)
            .values("category_id", "location_id")
            .annotate(total=Count("id"))
        )
    }

    for item in issue_list:
        total = pair_totals.get((item.category_id, item.location_id), 0)
        # Subtract 1 if this issue itself was counted in pair_totals
        if item.created_at >= cutoff_30d and item.status != Issue.Status.REJECTED:
            similar_count = max(0, total - 1)
        else:
            similar_count = total

        item.priority = compute_issue_priority(
            item,
            support_count=getattr(item, "support_count", 0),
            similar_count=similar_count,
            now=current_time,
        )

    return issue_list


def sort_issues_by_priority(issues: list[Issue]) -> list[Issue]:
    """Sort issues: open first, then gravity 4, score descending, oldest first."""
    return sorted(
        issues,
        key=lambda item: (
            item.status not in OPEN_STATUSES,
            item.gravity != 4,
            -item.priority.score,
            item.created_at,
            item.pk,
        ),
    )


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

        # Permission checks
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


def support_issue(*, issue_id: int, user) -> bool:
    """Record a 'Moi aussi' support click idempotently.

    Returns True if a new support was created, False if already supported.
    """
    with transaction.atomic():
        issue = Issue.objects.select_for_update().filter(pk=issue_id).first()
        if issue is None:
            raise Issue.DoesNotExist(f"Issue {issue_id} does not exist.")

        if not can_support_issue(user, issue):
            raise PermissionDenied(
                "Vous ne pouvez pas soutenir ce signalement."
            )

        if issue.status not in SUPPORTABLE_STATUSES:
            raise ValidationError(
                "Le soutien « Moi aussi » n'est pas disponible pour ce statut."
            )

        try:
            with transaction.atomic():
                _, created = IssueSupport.objects.get_or_create(
                    issue=issue,
                    student=user,
                )
        except IntegrityError:
            created = False

        return created


def add_comment(*, issue_id: int, author, text: str) -> IssueComment:
    """Add a comment on an issue (author or staff only). Staff comments notify author."""
    text = (text or "").strip()

    with transaction.atomic():
        issue = (
            Issue.objects.select_for_update()
            .select_related("author")
            .filter(pk=issue_id)
            .first()
        )
        if issue is None:
            raise Issue.DoesNotExist(f"Issue {issue_id} does not exist.")

        if not can_comment_issue(author, issue):
            raise PermissionDenied(
                "Seuls l'auteur et l'administration peuvent commenter ce signalement."
            )

        if not text:
            raise ValidationError("Le commentaire ne peut pas être vide.")

        comment = IssueComment.objects.create(
            issue=issue,
            author=author,
            text=text,
        )

        if is_staff_role(author):
            notify(
                issue.author,
                f"Nouveau commentaire de l'administration sur « {issue.title} ».",
                link=reverse("campus_issues:detail", args=[issue.pk]),
            )

        return comment


def submit_feedback(*, issue_id: int, user, rating) -> tuple[Feedback, bool]:
    """Create or update the author's single 1-5 satisfaction rating."""
    with transaction.atomic():
        issue = Issue.objects.select_for_update().filter(pk=issue_id).first()
        if issue is None:
            raise Issue.DoesNotExist(f"Issue {issue_id} does not exist.")

        if not can_submit_feedback(user, issue):
            raise PermissionDenied(
                "Seul l'auteur du signalement peut laisser une note de satisfaction."
            )

        if issue.status not in FEEDBACK_STATUSES:
            raise ValidationError(
                "Vous ne pouvez évaluer un signalement qu'une fois résolu ou fermé."
            )

        try:
            rating_value = int(rating)
        except (TypeError, ValueError) as exc:
            raise ValidationError("La note doit être un entier entre 1 et 5.") from exc

        if rating_value < 1 or rating_value > 5:
            raise ValidationError("La note doit être comprise entre 1 et 5.")

        return Feedback.objects.update_or_create(
            issue=issue,
            defaults={"author": user, "rating": rating_value},
        )
