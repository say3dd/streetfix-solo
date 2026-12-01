"""Admin for the intake stand-in."""

from django.contrib import admin

from .models import ReportSubmission


@admin.register(ReportSubmission)
class ReportSubmissionAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Let staff add a resident's description to a work item by hand."""

    list_display = ("work_item", "submitted_at")
    raw_id_fields = ("work_item",)
