from django import forms

from apps.accounts.forms import BootstrapFormMixin
from apps.accounts.validators import validate_photo

from .models import Category, Issue, Location


class IssueCreateForm(BootstrapFormMixin, forms.ModelForm):
    """Form for creating a new campus issue (server sets author & status)."""

    class Meta:
        model = Issue
        fields = ("title", "description", "category", "location", "gravity", "photo")
        labels = {
            "title": "Titre du problème",
            "description": "Description détaillée",
            "category": "Catégorie",
            "location": "Lieu",
            "gravity": "Gravité estimée",
            "photo": "Photo (JPG ou PNG, max. 5 Mo)",
        }
        widgets = {
            "description": forms.Textarea(attrs={"rows": 5}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].required = True
        self.fields["category"].empty_label = "Choisir une catégorie"
        self.fields["location"].required = True
        self.fields["location"].empty_label = "Choisir un lieu"
        self._apply_bootstrap_classes()

    def clean_photo(self):
        photo = self.cleaned_data.get("photo")
        if photo and hasattr(photo, "file") and not getattr(photo, "_committed", False):
            validate_photo(photo)
        return photo


class IssueFilterForm(BootstrapFormMixin, forms.Form):
    """Filter form for the issue list; invalid values are safely ignored."""

    status = forms.ChoiceField(
        label="Statut",
        required=False,
        choices=[("", "Tous les statuts"), *Issue.Status.choices],
    )
    category = forms.ModelChoiceField(
        label="Catégorie",
        required=False,
        queryset=Category.objects.all(),
        empty_label="Toutes les catégories",
    )
    location = forms.ModelChoiceField(
        label="Lieu",
        required=False,
        queryset=Location.objects.all(),
        empty_label="Tous les lieux",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_classes()


class ValidateIssueForm(BootstrapFormMixin, forms.Form):
    gravity = forms.TypedChoiceField(
        label="Gravité confirmée",
        choices=Issue.Gravity.choices,
        coerce=int,
    )
    comment = forms.CharField(
        label="Commentaire (optionnel)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, issue=None, **kwargs):
        super().__init__(*args, **kwargs)
        if issue is not None:
            self.fields["gravity"].initial = issue.gravity
        self._apply_bootstrap_classes()


class RejectIssueForm(BootstrapFormMixin, forms.Form):
    comment = forms.CharField(
        label="Motif du rejet",
        required=True,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    is_abusive = forms.BooleanField(
        label="Signalement abusif (-10 points)",
        required=False,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_classes()


class DuplicateIssueForm(BootstrapFormMixin, forms.Form):
    duplicate_of = forms.ModelChoiceField(
        label="Signalement d'origine",
        required=True,
        queryset=Issue.objects.none(),
        empty_label="Choisir le signalement d'origine",
    )
    comment = forms.CharField(
        label="Commentaire (optionnel)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, issue=None, **kwargs):
        super().__init__(*args, **kwargs)
        qs = Issue.objects.exclude(
            status__in=(Issue.Status.REJECTED, Issue.Status.DUPLICATE)
        ).order_by("-created_at")
        if issue is not None:
            qs = qs.exclude(pk=issue.pk)
        self.fields["duplicate_of"].queryset = qs
        self._apply_bootstrap_classes()


class SimpleTransitionForm(BootstrapFormMixin, forms.Form):
    comment = forms.CharField(
        label="Commentaire (optionnel)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_classes()


class ReopenIssueForm(BootstrapFormMixin, forms.Form):
    comment = forms.CharField(
        label="Motif de la réouverture",
        required=True,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_classes()


class CommentForm(BootstrapFormMixin, forms.Form):
    text = forms.CharField(
        label="Votre commentaire",
        required=True,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Écrire un message…"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_classes()


class FeedbackForm(BootstrapFormMixin, forms.Form):
    RATING_CHOICES = [
        (5, "5 / 5 — Très satisfait"),
        (4, "4 / 5 — Satisfait"),
        (3, "3 / 5 — Moyen"),
        (2, "2 / 5 — Insatisfait"),
        (1, "1 / 5 — Très insatisfait"),
    ]
    rating = forms.TypedChoiceField(
        label="Votre note de satisfaction",
        choices=RATING_CHOICES,
        coerce=int,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_classes()
