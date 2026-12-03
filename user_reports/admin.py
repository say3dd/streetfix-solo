"""Admin for residents' reports, kept read-only as evidence."""

from django.contrib import admin
from django.http import HttpRequest
from django.utils.html import format_html
from django.utils.safestring import SafeString

from .models import UpdateEmail, UserReport, UserReportPhoto


class UserReportPhotoInline(admin.TabularInline):  # type: ignore[type-arg]
    """Show the photos that came with a report."""

    model = UserReportPhoto
    extra = 0
    can_delete = False
    fields = ("preview", "image_url", "uploaded_at")
    readonly_fields = fields

    @admin.display(description="Photo")
    def preview(self, photo: UserReportPhoto) -> SafeString:
        """Show a small thumbnail."""
        return format_html('<img src="{}" style="max-height:80px">', photo.image_url)

    def has_add_permission(self, request: HttpRequest, obj: object = None) -> bool:
        """Photos only come from residents."""
        return False


class UpdateEmailInline(admin.TabularInline):  # type: ignore[type-arg]
    """Show which update emails the resident has been sent."""

    model = UpdateEmail
    extra = 0
    can_delete = False
    fields = ("stage", "sent_to", "sent_at")
    readonly_fields = fields

    def has_add_permission(self, request: HttpRequest, obj: object = None) -> bool:
        """Emails are only recorded when they are sent."""
        return False


@admin.register(UserReport)
class UserReportAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """List and read residents' reports."""

    list_display = ("reference", "issue_type", "triage", "created_at", "job")
    list_filter = ("triage", "classified_by", "issue_type", "channel")
    search_fields = ("reference", "description", "location_text", "email")
    readonly_fields = (
        "reference",
        "issue_type",
        "description",
        "latitude",
        "longitude",
        "location_text",
        "location_source",
        "channel",
        "name",
        "email",
        "phone",
        "wants_updates",
        "created_at",
        "triage",
        "triaged_at",
        "classified_by",
        "suggested_issue_type",
        "classification_confident",
        "classification_reason",
        "reviewed_by",
        "rejection_reason",
    )
    raw_id_fields = ("job",)
    inlines = (UserReportPhotoInline, UpdateEmailInline)

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Reports come in through the public form."""
        return False

    def has_delete_permission(
        self, request: HttpRequest, obj: UserReport | None = None
    ) -> bool:
        """Keep reports as evidence."""
        return False
