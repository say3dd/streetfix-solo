"""The public form residents use to report a problem."""

from typing import Any

from django import forms
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile

from employees.organisation_models import IssueType

from .models import UserReport

MAX_PHOTOS = 3
MAX_PHOTO_BYTES = 10 * 1024 * 1024


class MultiplePhotoInput(forms.ClearableFileInput):
    """A file picker that accepts several photos at once."""

    allow_multiple_selected = True


class MultiplePhotoField(forms.ImageField):
    """Up to ``MAX_PHOTOS`` optional images, each checked on its own."""

    def __init__(self, **kwargs: Any) -> None:
        """Use the multiple-file picker and accept only images."""
        kwargs.setdefault(
            "widget", MultiplePhotoInput(attrs={"accept": "image/*", "multiple": True})
        )
        kwargs.setdefault("required", False)
        super().__init__(**kwargs)

    def clean(self, data: Any, initial: Any = None) -> list[UploadedFile[Any]]:
        """Check every uploaded photo and the number of photos."""
        files = data if isinstance(data, list | tuple) else [data] if data else []
        if len(files) > MAX_PHOTOS:
            raise ValidationError(f"Add up to {MAX_PHOTOS} photos.")
        cleaned = []
        for upload in files:
            if upload.size and upload.size > MAX_PHOTO_BYTES:
                raise ValidationError("Each photo must be 10 MB or smaller.")
            cleaned.append(super().clean(upload, initial))
        return cleaned


class UserReportForm(forms.ModelForm):  # type: ignore[type-arg]
    """What, where, photos, and how to reach the resident."""

    issue_type = forms.ModelChoiceField(
        queryset=IssueType.objects.order_by("name"),
        required=False,
        empty_label="Not sure",
        label="What's the problem?",
        help_text="Not sure? Leave it, and we'll work it out from your description.",
    )
    photos = MultiplePhotoField(label="Photos (optional)")

    class Meta:
        model = UserReport
        fields = (
            "issue_type",
            "description",
            "latitude",
            "longitude",
            "location_source",
            "location_text",
            "photos",
            "name",
            "email",
            "phone",
            "wants_updates",
        )
        labels = {
            "description": "Describe the problem",
            "location_text": "Nearest address or landmark (optional)",
            "name": "Your name (optional)",
            "email": "Email (optional)",
            "phone": "Phone (optional)",
            "wants_updates": "Send me updates about this report",
        }
        widgets = {
            "description": forms.Textarea(
                attrs={
                    "rows": 4,
                    "placeholder": "For example: deep pothole in the left lane "
                    "outside number 14, cyclists swerving round it.",
                }
            ),
            "latitude": forms.HiddenInput(),
            "longitude": forms.HiddenInput(),
            "location_source": forms.HiddenInput(),
        }
        error_messages = {
            "latitude": {"required": "Put a pin on the map where the problem is."},
            "longitude": {"required": "Put a pin on the map where the problem is."},
        }

    def clean_description(self) -> str:
        """Ask for enough detail for an officer to find and judge the problem."""
        text = str(self.cleaned_data["description"]).strip()
        if len(text) < 10:
            raise ValidationError("Tell us a little more (at least 10 characters).")
        return text

    def clean(self) -> dict[str, Any]:
        """Updates need an email address or phone number to go to."""
        cleaned: dict[str, Any] = super().clean() or {}
        wants_updates = cleaned.get("wants_updates")
        if wants_updates and not (cleaned.get("email") or cleaned.get("phone")):
            self.add_error(
                "wants_updates",
                "Add an email address or phone number so we can send updates.",
            )
        return cleaned
