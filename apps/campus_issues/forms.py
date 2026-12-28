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
