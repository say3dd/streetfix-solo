"""Admin configuration for employee and work models."""

# mypy: disable-error-code=type-arg

from typing import ClassVar

from django.contrib import admin
from django.db import models, transaction
from django.db.models import QuerySet
from django.forms import ModelForm
from django.http import HttpRequest

from .job_models import (
    CancellationReason,
    Job,
    JobAssignment,
    JobComment,
    JobStatus,
    JobStatusChange,
    Priority,
    Urgency,
    VisitPhoto,
    VisitReport,
)
from .organisation_models import Department, Employee, IssueType


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    """Admin configuration for departments."""

    list_display = ("name",)
    search_fields = ("name",)


@admin.register(IssueType)
class IssueTypeAdmin(admin.ModelAdmin):
    """Admin configuration for department issue types."""

    list_display = (
        "name",
        "code",
        "department",
        "default_priority",
        "default_urgency",
        "keywords",
    )
    list_filter = ("department",)
    search_fields = ("name", "code", "department__name")


@admin.register(Employee)
class EmployeeAdmin(admin.ModelAdmin):
    """Admin configuration for employee profiles."""

    list_display = ("name", "email", "department", "manager", "user")
    list_filter = ("department",)
    search_fields = ("name", "email", "user__username", "user__email")
    actions = ("deactivate_and_anonymize",)

    @admin.action(description="Deactivate and anonymize selected employees")
    def deactivate_and_anonymize(
        self,
        request: HttpRequest,
        queryset: QuerySet[Employee],
    ) -> None:
        """Deactivate selected accounts and clear their contact details."""
        for employee in queryset:
            employee.deactivate_and_anonymize()

    def has_delete_permission(
        self,
        request: HttpRequest,
        obj: Employee | None = None,
    ) -> bool:
        """Keep employee records for attribution."""
        return False


class FixedOptionAdmin(admin.ModelAdmin):
    """Allow label edits while keeping seeded option codes fixed."""

    list_display = ("code", "label")
    list_editable = ("label",)
    ordering = ("code",)
    readonly_fields: ClassVar[tuple[str, ...]] = ("code",)

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Prevent creation of option values outside the seed migration."""
        return False

    def has_delete_permission(
        self,
        request: HttpRequest,
        obj: models.Model | None = None,
    ) -> bool:
        """Prevent deletion of fixed option values."""
        return False


@admin.register(Priority)
class PriorityAdmin(FixedOptionAdmin):
    """Admin configuration for priority labels."""

    readonly_fields: ClassVar[tuple[str, ...]] = ("code", "guidance")


@admin.register(Urgency)
class UrgencyAdmin(FixedOptionAdmin):
    """Admin configuration for urgency labels."""

    readonly_fields: ClassVar[tuple[str, ...]] = ("code", "guidance")


@admin.register(JobStatus)
@admin.register(CancellationReason)
class WorkOptionAdmin(FixedOptionAdmin):
    """Admin configuration for other fixed work options."""


@admin.register(Job)
class JobAdmin(admin.ModelAdmin):
    """Admin configuration that records status changes in history."""

    list_display = ("id", "issue_type", "priority", "urgency", "status", "created_at")
    list_filter = ("status", "priority", "urgency", "issue_type__department")
    search_fields = ("issue_type__name", "issue_type__code")
    readonly_fields = ("created_at", "ended_at")

    @transaction.atomic
    def save_model(
        self,
        request: HttpRequest,
        obj: Job,
        form: ModelForm[Job],
        change: bool,
    ) -> None:
        """Record admin status edits through the transition operation."""
        if not change:
            super().save_model(request, obj, form, change)
            return

        current = Job.objects.select_related("status").get(pk=obj.pk)
        if current.status_id == obj.status_id:
            super().save_model(request, obj, form, change)
            return

        target_status = obj.status
        cancellation_reason = obj.cancellation_reason
        cancellation_notes = obj.cancellation_notes
        employee = None
        if request.user.is_authenticated and request.user.pk is not None:
            employee = Employee.objects.filter(user_id=request.user.pk).first()
        current.transition_to(
            target_status,
            changed_by=employee,
            cancellation_reason=cancellation_reason,
            cancellation_notes=cancellation_notes,
        )

        transition_fields = {
            "status",
            "ended_at",
            "cancellation_reason",
            "cancellation_notes",
            "cancelled_by",
            "created_at",
            "id",
        }
        for field in obj._meta.concrete_fields:
            if field.name not in transition_fields:
                setattr(current, field.name, getattr(obj, field.name))
        current.save()
        obj.refresh_from_db()


@admin.register(JobStatusChange)
class JobStatusChangeAdmin(admin.ModelAdmin):
    """Read-only status history in the admin."""

    list_display = (
        "job",
        "previous_status",
        "new_status",
        "changed_by",
        "changed_at",
    )
    list_filter = ("new_status", "changed_at")
    readonly_fields = (
        "job",
        "changed_by",
        "previous_status",
        "new_status",
        "changed_at",
        "notes",
    )

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Keep history creation tied to status transitions."""
        return False

    def has_change_permission(
        self,
        request: HttpRequest,
        obj: JobStatusChange | None = None,
    ) -> bool:
        """Keep recorded status transitions immutable."""
        return False


@admin.register(JobComment)
class JobCommentAdmin(admin.ModelAdmin):
    """Admin configuration for internal comments."""

    list_display = ("job", "author", "created_at")
    list_filter = ("created_at",)
    search_fields = ("content", "author__name")


@admin.register(JobAssignment)
class JobAssignmentAdmin(admin.ModelAdmin):
    """Assignment history in the admin; changes go through ``assign``."""

    list_display = (
        "job",
        "employee",
        "is_case_officer",
        "assigned_by",
        "assigned_at",
        "unassigned_at",
    )
    list_filter = ("is_case_officer", "employee__department", "assigned_at")
    search_fields = ("employee__name", "reason")
    readonly_fields = (
        "job",
        "employee",
        "is_case_officer",
        "assigned_by",
        "assigned_at",
        "unassigned_at",
        "reason",
    )

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Keep assignment creation tied to the assign operation."""
        return False

    def has_delete_permission(
        self,
        request: HttpRequest,
        obj: JobAssignment | None = None,
    ) -> bool:
        """Keep assignment history for attribution."""
        return False


class VisitPhotoInline(admin.TabularInline):
    """Read-only photos shown on their report."""

    model = VisitPhoto
    extra = 0
    can_delete = False
    readonly_fields = ("tag", "image_url", "uploaded_by", "taken_at")

    def has_add_permission(
        self,
        request: HttpRequest,
        obj: models.Model | None = None,
    ) -> bool:
        """Photos come from the field app, not the admin."""
        return False


@admin.register(VisitReport)
class VisitReportAdmin(admin.ModelAdmin):
    """Read-only visit reports with their photos."""

    list_display = ("job", "employee", "outcome", "arrived_at", "submitted_at")
    list_filter = ("outcome", "further_work_needed", "employee__department")
    search_fields = ("employee__name", "findings", "work_done", "additional_notes")
    inlines = (VisitPhotoInline,)
    readonly_fields = (
        "job",
        "employee",
        "arrived_at",
        "submitted_at",
        "outcome",
        "findings",
        "work_done",
        "materials",
        "further_work_needed",
        "no_before_photo_reason",
        "extra_answers",
        "additional_notes",
        "ai_summary",
    )

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Reports come from the field app, not the admin."""
        return False

    def has_delete_permission(
        self,
        request: HttpRequest,
        obj: VisitReport | None = None,
    ) -> bool:
        """Keep visit reports as evidence."""
        return False
