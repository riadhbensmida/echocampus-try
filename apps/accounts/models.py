from django.conf import settings
from django.contrib.auth.base_user import BaseUserManager
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models

from .validators import validate_internal_link


class UserManager(BaseUserManager):
    """Custom manager for User using lowercase email as the unique identifier."""

    use_in_migrations = True

    @classmethod
    def normalize_email(cls, email):
        """Strip and lowercase the entire email address."""
        if not email:
            return ""
        return email.strip().lower()

    def get_by_natural_key(self, username):
        if isinstance(username, str):
            username = self.normalize_email(username)
        return self.get(**{self.model.USERNAME_FIELD: username})

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("The email address must be set.")
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        extra_fields.setdefault("role", self.model.Role.STUDENT)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("role", self.model.Role.SUPERADMIN)

        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True.")
        if extra_fields.get("role") != self.model.Role.SUPERADMIN:
            raise ValueError("Superuser must have role=SUPERADMIN.")

        return self._create_user(email, password, **extra_fields)


class User(AbstractUser):
    """Custom user model authenticated by email instead of username."""

    class Role(models.TextChoices):
        STUDENT = "STUDENT", "Étudiant"
        CLUB_MANAGER = "CLUB_MANAGER", "Responsable de club"
        STAFF = "STAFF", "Personnel administratif"
        SUPERADMIN = "SUPERADMIN", "Super administrateur"

    class Level(models.TextChoices):
        L1 = "L1", "L1"
        L2 = "L2", "L2"
        L3 = "L3", "L3"
        M1 = "M1", "M1"
        M2 = "M2", "M2"
        ING1 = "ING1", "ING1"
        ING2 = "ING2", "ING2"
        ING3 = "ING3", "ING3"

    username = None
    email = models.EmailField("adresse e-mail", unique=True)
    first_name = models.CharField("prénom", max_length=150, blank=False)
    last_name = models.CharField("nom", max_length=150, blank=False)
    role = models.CharField(
        "rôle",
        max_length=20,
        choices=Role.choices,
        default=Role.STUDENT,
    )
    program = models.CharField("filière", max_length=150, blank=True)
    level = models.CharField(
        "niveau",
        max_length=10,
        choices=Level.choices,
        blank=True,
    )
    photo = models.ImageField(
        "photo de profil",
        upload_to="profiles/",
        blank=True,
        null=True,
    )

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["first_name", "last_name"]

    objects = UserManager()

    class Meta:
        verbose_name = "utilisateur"
        verbose_name_plural = "utilisateurs"
        ordering = ["email"]

    def __str__(self):
        return self.get_full_name() or self.email

    def _validate_role_superuser_consistency(self):
        """Ensure is_superuser=True iff role=SUPERADMIN."""
        if self.is_superuser and self.role != self.Role.SUPERADMIN:
            raise ValidationError(
                {"role": "Un superutilisateur doit avoir le rôle Super administrateur."}
            )
        if self.role == self.Role.SUPERADMIN and not self.is_superuser:
            raise ValidationError(
                {"role": "Le rôle Super administrateur est réservé aux superutilisateurs."}
            )

    def clean(self):
        super().clean()
        if self.email:
            self.email = self.__class__.objects.normalize_email(self.email)
        self._validate_role_superuser_consistency()

    def save(self, *args, **kwargs):
        if self.email:
            self.email = self.__class__.objects.normalize_email(self.email)
        update_fields = kwargs.get("update_fields")
        if (
            update_fields is None
            or "role" in update_fields
            or "is_superuser" in update_fields
        ):
            self._validate_role_superuser_consistency()
        super().save(*args, **kwargs)


class Notification(models.Model):
    """In-app notification sent to a user."""

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
        verbose_name="destinataire",
    )
    message = models.TextField("message")
    link = models.CharField(
        "lien",
        max_length=255,
        blank=True,
        validators=[validate_internal_link],
    )
    is_read = models.BooleanField("lue", default=False)
    created_at = models.DateTimeField("créée le", auto_now_add=True)

    class Meta:
        verbose_name = "notification"
        verbose_name_plural = "notifications"
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["recipient", "is_read", "-created_at"],
                name="notif_recipient_read_idx",
            ),
        ]

    def __str__(self):
        return f"{self.recipient} — {self.message[:50]}"

    def clean(self):
        super().clean()
        validate_internal_link(self.link)
