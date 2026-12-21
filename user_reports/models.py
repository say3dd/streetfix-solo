"""What residents tell the council about problems in the street.

A user report is kept exactly as the resident sent it, including the
problem type they picked. Triage (``user_reports.triage``) then records
what it decided alongside: the job it went to, or why a person needs to
look at it.
"""

import secrets

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

# No 0/O or 1/I/L, so references are easy to read out over the phone.
REFERENCE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
REFERENCE_LENGTH = 6


def new_reference() -> str:
    """Return a random public reference such as ``SF-7K2Q9M``."""
    code = "".join(secrets.choice(REFERENCE_ALPHABET) for _ in range(REFERENCE_LENGTH))
    return f"SF-{code}"


def new_tracking_token() -> str:
    """Return the secret part of a report's tracking link."""
    return secrets.token_urlsafe(24)


class UserReport(models.Model):
    """A resident's report of a problem, as they sent it."""

    class LocationSource(models.TextChoices):
        """How the resident told us where the problem is."""

        PIN = "PIN", "Pin on the map"
        GPS = "GPS", "Device location"

    class Channel(models.TextChoices):
        """Where the report came in."""

        FORM = "FORM", "Web form"
        AI_CHAT = "AI_CHAT", "AI assistant"
        STAFF = "STAFF", "Entered by staff"

    class Triage(models.TextChoices):
        """What triage did with the report."""

        PENDING = "PENDING", "Not triaged yet"
        NEW_JOB = "NEW_JOB", "Started a new job"
        ADDED_TO_JOB = "ADDED_TO_JOB", "Added to an existing job"
        NEEDS_REVIEW = "NEEDS_REVIEW", "Needs a look"
        REJECTED = "REJECTED", "Rejected"

    class Classifier(models.TextChoices):
        """What checked the problem type."""

        NONE = "NONE", "Not checked"
        AI = "AI", "AI model"
        KEYWORDS = "KEYWORDS", "Keyword rules"
        STAFF = "STAFF", "Staff"
        RESIDENT = "RESIDENT", "Resident, who picked the job"

    reference = models.CharField(
        max_length=12, unique=True, default=new_reference, editable=False
    )
    tracking_token = models.CharField(
        max_length=64,
        unique=True,
        default=new_tracking_token,
        editable=False,
        help_text="The secret in the resident's tracking link.",
    )
    submission_id = models.UUIDField(
        null=True,
        blank=True,
        unique=True,
        editable=False,
        help_text="The one-time ID of the form that sent it, so sending the "
        "same form twice makes one report, not two.",
    )
    issue_type = models.ForeignKey(
        "employees.IssueType",
        on_delete=models.PROTECT,
        related_name="user_reports",
        null=True,
        blank=True,
        help_text="What the resident picked; empty when they weren't sure.",
    )
    description = models.TextField()
    latitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        validators=[MinValueValidator(-90), MaxValueValidator(90)],
    )
    longitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        validators=[MinValueValidator(-180), MaxValueValidator(180)],
    )
    location_text = models.CharField(
        "nearest address or landmark", max_length=255, blank=True
    )
    location_source = models.CharField(
        max_length=10, choices=LocationSource.choices, default=LocationSource.PIN
    )
    channel = models.CharField(
        max_length=10, choices=Channel.choices, default=Channel.FORM
    )
    name = models.CharField(max_length=150, blank=True)
    email = models.EmailField(max_length=254, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    wants_updates = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    job = models.ForeignKey(
        "employees.Job",
        on_delete=models.PROTECT,
        related_name="user_reports",
        null=True,
        blank=True,
    )

    triage = models.CharField(
        max_length=20, choices=Triage.choices, default=Triage.PENDING
    )
    triaged_at = models.DateTimeField(null=True, blank=True)
    classified_by = models.CharField(
        max_length=10, choices=Classifier.choices, default=Classifier.NONE
    )
    suggested_issue_type = models.ForeignKey(
        "employees.IssueType",
        on_delete=models.SET_NULL,
        related_name="+",
        null=True,
        blank=True,
        help_text="The type the check thought it was, if any.",
    )
    classification_confident = models.BooleanField(default=False)
    classification_reason = models.CharField(max_length=300, blank=True)
    reviewed_by = models.ForeignKey(
        "employees.Employee",
        on_delete=models.SET_NULL,
        related_name="reviewed_user_reports",
        null=True,
        blank=True,
    )
    rejection_reason = models.ForeignKey(
        "employees.CancellationReason",
        on_delete=models.PROTECT,
        related_name="rejected_user_reports",
        null=True,
        blank=True,
    )

    class Meta:
        ordering = ("-created_at",)
        constraints = (
            models.CheckConstraint(
                condition=models.Q(wants_updates=False)
                | ~models.Q(email="")
                | ~models.Q(phone=""),
                name="user_report_updates_need_contact",
            ),
        )

    def __str__(self) -> str:
        """Return the public reference."""
        return self.reference


class UserReportPhoto(models.Model):
    """A photo a resident attached to their report."""

    user_report = models.ForeignKey(
        UserReport,
        on_delete=models.CASCADE,
        related_name="photos",
    )
    image_url = models.URLField(max_length=2048)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("uploaded_at", "pk")

    def __str__(self) -> str:
        """Identify the report the photo belongs to."""
        return f"Photo for {self.user_report.reference}"


class UpdateEmail(models.Model):
    """An update email sent to a resident, so each step is only sent once."""

    class Stage(models.TextChoices):
        """The steps residents hear about."""

        RECEIVED = "RECEIVED", "Received"
        BOOKED = "BOOKED", "Booked in"
        DONE = "DONE", "Done"
        CLOSED = "CLOSED", "Closed without a fix"

    user_report = models.ForeignKey(
        UserReport,
        on_delete=models.CASCADE,
        related_name="update_emails",
    )
    stage = models.CharField(max_length=10, choices=Stage.choices)
    sent_to = models.EmailField(max_length=254, blank=True)
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("sent_at", "pk")
        constraints = (
            models.UniqueConstraint(
                fields=("user_report", "stage"),
                name="one_update_email_per_stage",
            ),
        )

    def __str__(self) -> str:
        """Say which step was sent for which report."""
        return f"{self.get_stage_display()} email for {self.user_report.reference}"
