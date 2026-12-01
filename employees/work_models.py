"""Work item, lifecycle, and work-option models."""

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.utils import timezone

from .organisation_models import Employee, IssueType


class WorkOption(models.Model):
    """A fixed-code option with an administrator-editable label."""

    code = models.CharField(max_length=40, unique=True, editable=False)
    label = models.CharField(max_length=100)

    class Meta:
        """Share option ordering across work lookup tables."""

        abstract = True
        ordering = ("code",)

    def __str__(self) -> str:
        """Return the configurable label."""
        return self.label


class Priority(WorkOption):
    """Operational impact of an issue."""

    guidance = models.TextField()


class Urgency(WorkOption):
    """Time sensitivity of an issue."""

    guidance = models.TextField()


class WorkItemStatus(WorkOption):
    """A stage in the work item's operational lifecycle."""


class CancellationReason(WorkOption):
    """A structured reason for cancelling a work item."""


class WorkItem(models.Model):
    """An internal work item that may have one or more public submissions."""

    issue_type = models.ForeignKey(
        IssueType,
        on_delete=models.PROTECT,
        related_name="work_items",
    )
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
    priority = models.ForeignKey(
        Priority,
        on_delete=models.PROTECT,
        related_name="work_items",
    )
    urgency = models.ForeignKey(
        Urgency,
        on_delete=models.PROTECT,
        related_name="work_items",
    )
    status = models.ForeignKey(
        WorkItemStatus,
        on_delete=models.PROTECT,
        related_name="work_items",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.ForeignKey(
        CancellationReason,
        on_delete=models.PROTECT,
        related_name="cancelled_work_items",
        null=True,
        blank=True,
    )
    cancellation_notes = models.TextField(blank=True)
    cancelled_by = models.ForeignKey(
        Employee,
        on_delete=models.SET_NULL,
        related_name="cancelled_work_items",
        null=True,
        blank=True,
    )

    class Meta:
        """Sort work items by most recent creation time."""

        ordering = ("-created_at",)

    def __str__(self) -> str:
        """Return a concise work item identifier."""
        return f"Work item {self.pk}"

    def clean(self) -> None:
        """Validate end-state and cancellation fields."""
        super().clean()
        if not self.status_id:
            return

        status_code = self.status.code
        is_ended = status_code in {"CLOSED", "CANCELLED"}
        errors: dict[str, str] = {}

        if not is_ended and self.ended_at is not None:
            errors["ended_at"] = "Only closed or cancelled work can have an end time."

        if status_code == "CANCELLED":
            reason = self.cancellation_reason
            if not self.cancellation_reason_id or reason is None:
                errors["cancellation_reason"] = (
                    "A cancellation reason is required for cancelled work."
                )
            elif reason.code == "OTHER" and not self.cancellation_notes.strip():
                errors["cancellation_notes"] = (
                    "Add notes when the cancellation reason is Other."
                )
        elif (
            self.cancellation_reason_id
            or self.cancellation_notes
            or self.cancelled_by_id
        ):
            errors["cancellation_reason"] = (
                "Cancellation details are only valid for cancelled work."
            )

        if errors:
            raise ValidationError(errors)

    @transaction.atomic
    def transition_to(
        self,
        new_status: WorkItemStatus,
        *,
        changed_by: Employee | None = None,
        notes: str = "",
        cancellation_reason: CancellationReason | None = None,
        cancellation_notes: str = "",
    ) -> None:
        """Change status and record the transition atomically."""
        if self.pk is None:
            raise ValueError("A work item must be saved before changing its status.")

        current = (
            WorkItem.objects.select_for_update()
            .select_related("status")
            .get(pk=self.pk)
        )
        if current.status_id == new_status.pk:
            return
        if current.status.code in {"CLOSED", "CANCELLED"}:
            raise ValidationError("Closed or cancelled work cannot be reopened.")

        previous_status = current.status
        current.status = new_status
        current.ended_at = (
            timezone.now() if new_status.code in {"CLOSED", "CANCELLED"} else None
        )
        if new_status.code == "CANCELLED":
            current.cancellation_reason = cancellation_reason
            current.cancellation_notes = cancellation_notes
            current.cancelled_by = changed_by
        else:
            current.cancellation_reason = None
            current.cancellation_notes = ""
            current.cancelled_by = None

        current.full_clean()
        current.save(
            update_fields=(
                "status",
                "ended_at",
                "cancellation_reason",
                "cancellation_notes",
                "cancelled_by",
            )
        )
        WorkItemStatusHistory.objects.create(
            work_item=current,
            changed_by=changed_by,
            previous_status=previous_status,
            new_status=new_status,
            notes=notes,
        )
        self.refresh_from_db()


class WorkItemStatusHistory(models.Model):
    """A recorded transition between work item statuses."""

    work_item = models.ForeignKey(
        WorkItem,
        on_delete=models.PROTECT,
        related_name="status_history",
    )
    changed_by = models.ForeignKey(
        Employee,
        on_delete=models.SET_NULL,
        related_name="status_changes",
        null=True,
        blank=True,
    )
    previous_status = models.ForeignKey(
        WorkItemStatus,
        on_delete=models.PROTECT,
        related_name="previous_status_changes",
    )
    new_status = models.ForeignKey(
        WorkItemStatus,
        on_delete=models.PROTECT,
        related_name="new_status_changes",
    )
    changed_at = models.DateTimeField(auto_now_add=True)
    notes = models.TextField(blank=True)

    class Meta:
        """List status transitions in chronological order."""

        ordering = ("changed_at", "pk")

    def __str__(self) -> str:
        """Describe the recorded transition."""
        return f"{self.previous_status} -> {self.new_status}"


class WorkItemComment(models.Model):
    """An internal comment on a work item."""

    work_item = models.ForeignKey(
        WorkItem,
        on_delete=models.PROTECT,
        related_name="comments",
    )
    author = models.ForeignKey(
        Employee,
        on_delete=models.PROTECT,
        related_name="work_item_comments",
    )
    content = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """List comments in chronological order."""

        ordering = ("created_at", "pk")

    def __str__(self) -> str:
        """Identify the commented work item."""
        return f"Comment on work item {self.work_item_id}"


class WorkAssignment(models.Model):
    """A period during which an employee works on a work item.

    Each row is one person on one job, so a work item can have as many
    people as it needs. At most one open row per work item is the case
    officer, who is responsible for the work; everyone else is support.
    Rows are closed (``unassigned_at``) rather than deleted, so the table
    keeps the full history of who worked on what.
    """

    work_item = models.ForeignKey(
        WorkItem,
        on_delete=models.PROTECT,
        related_name="assignments",
    )
    employee = models.ForeignKey(
        Employee,
        on_delete=models.PROTECT,
        related_name="work_assignments",
    )
    is_case_officer = models.BooleanField(default=False)
    assigned_by = models.ForeignKey(
        Employee,
        on_delete=models.SET_NULL,
        related_name="assignments_made",
        null=True,
        blank=True,
    )
    assigned_at = models.DateTimeField(default=timezone.now)
    unassigned_at = models.DateTimeField(null=True, blank=True)
    reason = models.TextField(blank=True)

    class Meta:
        """Order assignments chronologically and keep one open case officer."""

        ordering = ("assigned_at", "pk")
        constraints = (
            models.UniqueConstraint(
                fields=("work_item",),
                condition=models.Q(unassigned_at__isnull=True, is_case_officer=True),
                name="one_open_case_officer_per_work_item",
            ),
            models.UniqueConstraint(
                fields=("work_item", "employee"),
                condition=models.Q(unassigned_at__isnull=True),
                name="one_open_assignment_per_employee_per_work_item",
            ),
            models.CheckConstraint(
                condition=models.Q(unassigned_at__isnull=True)
                | models.Q(unassigned_at__gte=models.F("assigned_at")),
                name="assignment_ends_after_it_starts",
            ),
        )

    def __str__(self) -> str:
        """Describe who works on which work item."""
        role = "case officer" if self.is_case_officer else "support"
        return f"{self.employee} ({role}) on work item {self.work_item_id}"

    @property
    def is_open(self) -> bool:
        """Return whether the employee is still on the work item."""
        return self.unassigned_at is None

    @classmethod
    @transaction.atomic
    def assign(
        cls,
        work_item: WorkItem,
        employee: Employee,
        *,
        case_officer: bool = True,
        assigned_by: Employee | None = None,
        reason: str = "",
    ) -> WorkAssignment:
        """Put an employee on a work item as case officer or support.

        Making someone case officer closes the previous case officer's row.
        Adding support leaves everyone else on the job. Changing an
        employee's role closes their old row and opens a new one, so the
        history shows when it changed.
        """
        WorkItem.objects.select_for_update().get(pk=work_item.pk)
        open_rows = cls.objects.filter(work_item=work_item, unassigned_at__isnull=True)
        existing = open_rows.filter(employee=employee).first()
        if existing is not None and existing.is_case_officer == case_officer:
            return existing

        to_close = [existing] if existing is not None else []
        if case_officer:
            to_close += list(
                open_rows.filter(is_case_officer=True).exclude(employee=employee)
            )
        for row in to_close:
            row.release(reason=reason)

        return cls.objects.create(
            work_item=work_item,
            employee=employee,
            is_case_officer=case_officer,
            assigned_by=assigned_by,
            reason=reason,
        )

    def release(self, *, reason: str = "") -> None:
        """Take the employee off the work item."""
        if not self.is_open:
            return
        self.unassigned_at = timezone.now()
        if reason:
            self.reason = reason
        self.save(update_fields=("unassigned_at", "reason"))


class WorkItemReport(models.Model):
    """An employee's record of one site visit to a work item.

    A report is a draft until ``submit`` sets ``submitted_at``. It can only be
    submitted with a before photo or a reason why one could not be taken.
    """

    class Outcome(models.TextChoices):
        """How the visit ended."""

        FIXED = "FIXED", "Fixed"
        TEMPORARY_FIX = "TEMPORARY_FIX", "Made safe / temporary fix"
        FURTHER_WORK = "FURTHER_WORK", "Further work needed"
        NO_ACCESS = "NO_ACCESS", "Could not access site"
        NO_FAULT_FOUND = "NO_FAULT_FOUND", "No fault found"

    class PhotoCheck(models.TextChoices):
        """What the AI photo check made of the before and after photos."""

        DONE = "DONE", "Looks done"
        NOT_DONE = "NOT_DONE", "Doesn't look done"
        UNSURE = "UNSURE", "Can't tell"

    work_item = models.ForeignKey(
        WorkItem,
        on_delete=models.PROTECT,
        related_name="reports",
    )
    employee = models.ForeignKey(
        Employee,
        on_delete=models.PROTECT,
        related_name="work_item_reports",
    )
    arrived_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    outcome = models.CharField(max_length=20, choices=Outcome.choices, blank=True)
    findings = models.TextField(blank=True)
    work_done = models.TextField(blank=True)
    materials = models.TextField(blank=True)
    further_work_needed = models.BooleanField(default=False)
    no_before_photo_reason = models.TextField(blank=True)
    extra_answers = models.JSONField(default=dict, blank=True)
    additional_notes = models.TextField(blank=True)
    ai_summary = models.TextField(blank=True)
    photo_check = models.CharField(
        max_length=10, choices=PhotoCheck.choices, blank=True
    )
    photo_check_reason = models.TextField(blank=True)

    class Meta:
        """List reports in the order visits happened."""

        ordering = ("arrived_at", "pk")

    def __str__(self) -> str:
        """Identify the reported work item."""
        return f"Report on work item {self.work_item_id}"

    @property
    def photo_check_tone(self) -> str:
        """Return the chip colour for the photo check verdict."""
        if not self.photo_check:
            return ""
        tones = {self.PhotoCheck.DONE: "ok", self.PhotoCheck.NOT_DONE: "danger"}
        return tones.get(self.PhotoCheck(self.photo_check), "warn")

    @property
    def is_submitted(self) -> bool:
        """Return whether the report has been submitted."""
        return self.submitted_at is not None

    def has_before_photo(self) -> bool:
        """Return whether a before photo is attached."""
        if self.pk is None:
            return False
        return self.photos.filter(tag=WorkItemPhoto.Tag.BEFORE).exists()

    def submission_errors(self) -> dict[str, str]:
        """Return the reasons the report cannot be submitted yet."""
        errors: dict[str, str] = {}
        if not self.outcome:
            errors["outcome"] = "Choose an outcome for the visit."
        if not self.work_done.strip() and self.outcome == self.Outcome.FIXED:
            errors["work_done"] = "Describe the work done."
        if not self.has_before_photo() and not self.no_before_photo_reason.strip():
            errors["no_before_photo_reason"] = (
                "Add a before photo or explain why one could not be taken."
            )
        if self.outcome == self.Outcome.FURTHER_WORK and not self.further_work_needed:
            errors["further_work_needed"] = (
                "Mark further work as needed for this outcome."
            )
        return errors

    def submit(self) -> None:
        """Validate and submit the report."""
        if self.is_submitted:
            raise ValidationError("This report has already been submitted.")
        errors = self.submission_errors()
        if errors:
            raise ValidationError(errors)
        self.submitted_at = timezone.now()
        self.save(update_fields=("submitted_at",))


class WorkItemPhoto(models.Model):
    """A before or after photo taken by an employee during a visit."""

    class Tag(models.TextChoices):
        """When the photo was taken relative to the work."""

        BEFORE = "BEFORE", "Before"
        AFTER = "AFTER", "After"

    work_item_report = models.ForeignKey(
        WorkItemReport,
        on_delete=models.PROTECT,
        related_name="photos",
    )
    uploaded_by = models.ForeignKey(
        Employee,
        on_delete=models.PROTECT,
        related_name="work_item_photos",
    )
    tag = models.CharField(max_length=10, choices=Tag.choices)
    image_url = models.URLField(max_length=2048)
    taken_at = models.DateTimeField(default=timezone.now)

    class Meta:
        """List photos in the order they were taken."""

        ordering = ("taken_at", "pk")
        constraints = (
            models.CheckConstraint(
                condition=models.Q(tag__in=("BEFORE", "AFTER")),
                name="work_item_photo_tag_is_before_or_after",
            ),
        )

    def __str__(self) -> str:
        """Describe the photo and its report."""
        return f"{self.get_tag_display()} photo for report {self.work_item_report_id}"
