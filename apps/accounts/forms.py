from django import forms
from django.contrib.auth.forms import (
    AdminUserCreationForm,
    AuthenticationForm,
    PasswordChangeForm,
    PasswordResetForm,
    SetPasswordForm,
    UserChangeForm,
    UserCreationForm,
)
from django.core.exceptions import ValidationError

from .models import User
from .services import is_allowed_email_domain
from .validators import validate_photo


class BootstrapFormMixin:
    """Apply Bootstrap 5 classes to form widgets."""

    def _apply_bootstrap_classes(self):
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, forms.CheckboxInput):
                widget.attrs.setdefault("class", "form-check-input")
            elif isinstance(widget, forms.Select):
                widget.attrs.setdefault("class", "form-select")
            else:
                widget.attrs.setdefault("class", "form-control")


class RegistrationForm(BootstrapFormMixin, UserCreationForm):
    """Student registration form enforcing university email domains."""

    class Meta:
        model = User
        fields = ("email", "first_name", "last_name", "program", "level")
        labels = {
            "email": "Adresse e-mail universitaire",
            "first_name": "Prénom",
            "last_name": "Nom",
            "program": "Filière",
            "level": "Niveau",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_classes()

    def clean_email(self):
        email = User.objects.normalize_email(self.cleaned_data.get("email", ""))
        if not is_allowed_email_domain(email):
            raise ValidationError(
                "Seules les adresses e-mail universitaires autorisées sont acceptées."
            )
        if User.objects.filter(email=email).exists():
            raise ValidationError(
                "Un compte avec cette adresse e-mail existe déjà."
            )
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = User.objects.normalize_email(user.email)
        user.role = User.Role.STUDENT
        user.is_staff = False
        user.is_superuser = False
        if commit:
            user.save()
        return user


class EmailAuthenticationForm(BootstrapFormMixin, AuthenticationForm):
    """Login form accepting case-insensitive email addresses."""

    username = forms.EmailField(
        label="Adresse e-mail",
        widget=forms.EmailInput(attrs={"autofocus": True, "autocomplete": "email"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_classes()

    def clean_username(self):
        return User.objects.normalize_email(self.cleaned_data.get("username", ""))


class ProfileForm(BootstrapFormMixin, forms.ModelForm):
    """Edit own profile without allowing changes to email or role."""

    class Meta:
        model = User
        fields = ("first_name", "last_name", "program", "level", "photo")
        labels = {
            "first_name": "Prénom",
            "last_name": "Nom",
            "program": "Filière",
            "level": "Niveau",
            "photo": "Photo de profil (JPG ou PNG, max. 5 Mo)",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_classes()

    def clean_photo(self):
        photo = self.cleaned_data.get("photo")
        if photo and hasattr(photo, "file") and not getattr(photo, "_committed", False):
            validate_photo(photo)
        return photo


class StyledPasswordChangeForm(BootstrapFormMixin, PasswordChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_classes()


class StyledPasswordResetForm(BootstrapFormMixin, PasswordResetForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_classes()

    def clean_email(self):
        return User.objects.normalize_email(self.cleaned_data.get("email", ""))


class StyledSetPasswordForm(BootstrapFormMixin, SetPasswordForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_classes()


class UserAdminCreationForm(AdminUserCreationForm):
    class Meta(AdminUserCreationForm.Meta):
        model = User
        fields = (
            "email",
            "first_name",
            "last_name",
            "role",
            "program",
            "level",
            "photo",
            "is_staff",
            "is_superuser",
        )

    def clean_email(self):
        email = self.cleaned_data.get("email", "")
        return User.objects.normalize_email(email)

    def clean_photo(self):
        photo = self.cleaned_data.get("photo")
        if photo and hasattr(photo, "file") and not getattr(photo, "_committed", False):
            validate_photo(photo)
        return photo


class UserAdminChangeForm(UserChangeForm):
    class Meta(UserChangeForm.Meta):
        model = User
        fields = (
            "email",
            "first_name",
            "last_name",
            "role",
            "program",
            "level",
            "photo",
            "is_active",
            "is_staff",
            "is_superuser",
            "groups",
            "user_permissions",
        )

    def clean_email(self):
        email = self.cleaned_data.get("email", "")
        return User.objects.normalize_email(email)

    def clean_photo(self):
        photo = self.cleaned_data.get("photo")
        if photo and hasattr(photo, "file") and not getattr(photo, "_committed", False):
            validate_photo(photo)
        return photo
