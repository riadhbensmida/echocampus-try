"""Reusable validators for accounts (and shared with other apps)."""

from pathlib import Path

from django.core.exceptions import ValidationError
from django.utils.http import url_has_allowed_host_and_scheme
from PIL import Image, UnidentifiedImageError

MAX_PHOTO_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB
ALLOWED_IMAGE_FORMATS = {"JPEG", "PNG"}
ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}


def is_safe_internal_link(link: str) -> bool:
    """Return True only if link is empty or a safe internal relative path."""
    if not link:
        return True
    if not isinstance(link, str):
        return False
    if any(ch in link for ch in ("\\", "\r", "\n", "\t")):
        return False
    if not link.startswith("/") or link.startswith("//"):
        return False
    return url_has_allowed_host_and_scheme(link, allowed_hosts=set())


def validate_internal_link(link: str) -> None:
    """Raise ValidationError if link is not an empty string or safe internal path."""
    if not is_safe_internal_link(link):
        raise ValidationError(
            "Le lien de notification doit être un chemin interne valide (commençant par /)."
        )


def validate_photo(uploaded_file) -> None:
    """Validate that an uploaded image is a real JPG or PNG file under 5 MB."""
    if not uploaded_file:
        return

    if uploaded_file.size > MAX_PHOTO_SIZE_BYTES:
        raise ValidationError("La photo ne doit pas dépasser 5 Mo.")

    extension = Path(uploaded_file.name or "").suffix.lower()
    if extension not in ALLOWED_IMAGE_EXTENSIONS:
        raise ValidationError("Formats autorisés : JPG ou PNG uniquement.")

    uploaded_file.seek(0)
    try:
        with Image.open(uploaded_file) as img:
            image_format = (img.format or "").upper()
            img.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise ValidationError(
            "Le fichier téléversé n'est pas une image JPG ou PNG valide."
        ) from exc
    finally:
        uploaded_file.seek(0)

    if image_format not in ALLOWED_IMAGE_FORMATS:
        raise ValidationError("Formats autorisés : JPG ou PNG uniquement.")
