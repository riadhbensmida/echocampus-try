from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class Category(models.Model):
    """Issue category managed in Django admin."""

    name = models.CharField("nom", max_length=100, unique=True)

    class Meta:
        verbose_name = "catégorie"
        verbose_name_plural = "catégories"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Location(models.Model):
    """Campus location (building + room or zone) managed in Django admin."""

    building = models.CharField("bâtiment", max_length=100)
    room_or_zone = models.CharField("salle ou zone", max_length=100)

    class Meta:
        verbose_name = "lieu"
        verbose_name_plural = "lieux"
        ordering = ["building", "room_or_zone"]
        constraints = [
            models.UniqueConstraint(
                fields=["building", "room_or_zone"],
                name="unique_location_building_room",
            ),
        ]

    def __str__(self):
        return f"{self.building} — {self.room_or_zone}"


class Issue(models.Model):
    """Campus problem reported by a student or club manager."""

    class Status(models.TextChoices):
        NEW = "NEW", "Nouveau"
        VALIDATED = "VALIDATED", "Validé"
        IN_PROGRESS = "IN_PROGRESS", "En cours"
        RESOLVED = "RESOLVED", "Résolu"
        CLOSED = "CLOSED", "Fermé"
        REJECTED = "REJECTED", "Rejeté"
        DUPLICATE = "DUPLICATE", "Doublon"

    class Gravity(models.IntegerChoices):
        LOW = 1, "1 — Faible"
        MODERATE = 2, "2 — Modérée"
        HIGH = 3, "3 — Élevée"
        CRITICAL = 4, "4 — Critique"

    title = models.CharField("titre", max_length=200)
    description = models.TextField("description")
    photo = models.ImageField("photo", upload_to="issues/", blank=True, null=True)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="reported_issues",
        verbose_name="auteur",
    )
    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        related_name="issues",
        verbose_name="catégorie",
    )
    location = models.ForeignKey(
        Location,
        on_delete=models.PROTECT,
        related_name="issues",
        verbose_name="lieu",
    )
    gravity = models.PositiveSmallIntegerField(
        "gravité",
        choices=Gravity.choices,
        default=Gravity.MODERATE,
        validators=[MinValueValidator(1), MaxValueValidator(4)],
    )
    gravity_confirmed = models.BooleanField("gravité confirmée", default=False)
    status = models.CharField(
        "statut",
        max_length=20,
        choices=Status.choices,
        default=Status.NEW,
    )
    duplicate_of = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="duplicates",
        verbose_name="doublon de",
    )
    created_at = models.DateTimeField("créé le", auto_now_add=True)
    updated_at = models.DateTimeField("mis à jour le", auto_now=True)
    resolved_at = models.DateTimeField("résolu le", null=True, blank=True)

    class Meta:
        verbose_name = "signalement"
        verbose_name_plural = "signalements"
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(gravity__gte=1, gravity__lte=4),
                name="issue_gravity_range_1_4",
            ),
        ]
        indexes = [
            models.Index(
                fields=["status", "-created_at"],
                name="issue_status_created_idx",
            ),
            models.Index(
                fields=["category", "location", "created_at"],
                name="issue_cat_loc_created_idx",
            ),
        ]

    def __str__(self):
        return f"#{self.pk} — {self.title}"


class IssueSupport(models.Model):
    """Represents a 'Moi aussi' support click from a student."""

    issue = models.ForeignKey(
        Issue,
        on_delete=models.CASCADE,
        related_name="supports",
        verbose_name="signalement",
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="issue_supports",
        verbose_name="étudiant",
    )
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        verbose_name = "soutien"
        verbose_name_plural = "soutiens"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["issue", "student"],
                name="unique_issue_support_student",
            ),
        ]

    def __str__(self):
        return f"{self.student} soutient #{self.issue_id}"


class IssueHistory(models.Model):
    """Audit trail entry recorded on creation and every status transition."""

    issue = models.ForeignKey(
        Issue,
        on_delete=models.CASCADE,
        related_name="history",
        verbose_name="signalement",
    )
    old_status = models.CharField(
        "ancien statut",
        max_length=20,
        choices=Issue.Status.choices,
        blank=True,
    )
    new_status = models.CharField(
        "nouveau statut",
        max_length=20,
        choices=Issue.Status.choices,
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="issue_history_actions",
        verbose_name="acteur",
    )
    comment = models.TextField("commentaire", blank=True)
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        verbose_name = "historique de signalement"
        verbose_name_plural = "historiques de signalement"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"#{self.issue_id}: {self.old_status or '—'} → {self.new_status}"


class IssueComment(models.Model):
    """Comment posted on an issue by its author or university staff."""

    issue = models.ForeignKey(
        Issue,
        on_delete=models.CASCADE,
        related_name="comments",
        verbose_name="signalement",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="issue_comments",
        verbose_name="auteur",
    )
    text = models.TextField("commentaire")
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        verbose_name = "commentaire"
        verbose_name_plural = "commentaires"
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"Commentaire sur #{self.issue_id} par {self.author}"


class Feedback(models.Model):
    """Satisfaction rating left by the issue author after resolution."""

    issue = models.OneToOneField(
        Issue,
        on_delete=models.CASCADE,
        related_name="feedback",
        verbose_name="signalement",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="issue_feedbacks",
        verbose_name="auteur",
    )
    rating = models.PositiveSmallIntegerField(
        "note",
        validators=[MinValueValidator(1), MaxValueValidator(5)],
    )
    created_at = models.DateTimeField("créé le", auto_now_add=True)
    updated_at = models.DateTimeField("mis à jour le", auto_now=True)

    class Meta:
        verbose_name = "évaluation"
        verbose_name_plural = "évaluations"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(rating__gte=1, rating__lte=5),
                name="feedback_rating_range_1_5",
            ),
        ]

    def __str__(self):
        return f"Note {self.rating}/5 pour #{self.issue_id}"
