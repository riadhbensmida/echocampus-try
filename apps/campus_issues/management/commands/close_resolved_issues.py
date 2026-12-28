from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.campus_issues.models import Issue
from apps.campus_issues.permissions import REOPEN_WINDOW
from apps.campus_issues.services import transition_issue


class Command(BaseCommand):
    help = "Close issues that have been RESOLVED for more than 7 days."

    def handle(self, *args, **options):
        cutoff = timezone.now() - REOPEN_WINDOW
        issue_ids = list(
            Issue.objects.filter(
                status=Issue.Status.RESOLVED,
                resolved_at__lt=cutoff,
            ).values_list("id", flat=True)
        )

        closed_count = 0
        for issue_id in issue_ids:
            try:
                transition_issue(
                    issue_id=issue_id,
                    new_status=Issue.Status.CLOSED,
                    actor=None,
                    comment="Fermeture automatique après 7 jours sans réouverture.",
                    is_system=True,
                )
                closed_count += 1
            except (Issue.DoesNotExist, ValidationError):
                continue

        self.stdout.write(
            self.style.SUCCESS(f"{closed_count} signalement(s) fermé(s).")
        )
