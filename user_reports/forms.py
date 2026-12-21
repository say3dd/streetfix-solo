"""The public form residents use to report a problem."""

import uuid
from datetime import timedelta
from typing import Any

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.utils import timezone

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

    # A new ID each time the form is shown, so sending it twice (a double
    # click, a slow connection, the back button) is spotted and makes one
    # report. Optional, so an old page without it still sends.
    submission_id = forms.UUIDField(
        required=False, initial=uuid.uuid4, widget=forms.HiddenInput()
    )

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

    def clean_email(self) -> str:
        """Limit how many reports one address can send a day."""
        email = str(self.cleaned_data.get("email") or "").strip()
        if email:
            since = timezone.now() - timedelta(days=1)
            sent_today = UserReport.objects.filter(
                email__iexact=email, created_at__gte=since
            ).count()
            if sent_today >= settings.REPORTS_PER_EMAIL_PER_DAY:
                raise ValidationError(
                    "We've had a lot of reports from this email today. "
                    "Try again tomorrow, or leave the email out."
                )
        return email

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


class ChangeEmailForm(forms.Form):
    """Correct the email address updates go to."""

    email = forms.EmailField(label="Email", max_length=254)


class TrackLookupForm(forms.Form):
    """Find a report by its reference and the contact details given with it."""

    reference = forms.CharField(
        label="Reference",
        max_length=12,
        help_text="It starts with SF-, for example SF-7K2Q9M.",
    )
    contact = forms.CharField(
        label="The email or phone number you gave us",
        max_length=254,
    )

    def clean_reference(self) -> str:
        """Accept the reference however it was typed."""
        text = str(self.cleaned_data["reference"]).strip().upper().replace(" ", "")
        if not text.startswith("SF-"):
            text = f"SF-{text.removeprefix('SF')}"
        return text
