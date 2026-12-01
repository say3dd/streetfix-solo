"""Admin for residents' reports, kept read-only as evidence."""

from django.contrib import admin
from django.http import HttpRequest
from django.utils.html import format_html
from django.utils.safestring import SafeString

from .models import UserReport, UserReportPhoto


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


@admin.register(UserReport)
class UserReportAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """List and read residents' reports."""

    list_display = ("reference", "issue_type", "created_at", "channel", "job")
    list_filter = ("issue_type", "channel", "wants_updates")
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
    )
    raw_id_fields = ("job",)
    inlines = (UserReportPhotoInline,)

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Reports come in through the public form."""
        return False

    def has_delete_permission(
        self, request: HttpRequest, obj: UserReport | None = None
    ) -> bool:
        """Keep reports as evidence."""
        return False
