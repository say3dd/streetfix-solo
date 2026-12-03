"""Forms for the employees application."""

from datetime import date
from typing import Any

from django import forms
from django.utils import timezone

from .analytics import PRIORITY_ORDER, Filters
from .job_models import Job, Priority
from .organisation_models import Department, Employee, IssueType


class AssignWorkForm(forms.Form):
    """Choose who to put on a job and in what role."""

    ROLE_CHOICES = (
        ("case_officer", "Case officer (responsible for the job)"),
        ("support", "Support"),
    )

    employee = forms.ModelChoiceField(
        queryset=Employee.objects.none(),
        empty_label="Choose an employee",
    )
    role = forms.ChoiceField(
        choices=ROLE_CHOICES,
        initial="case_officer",
        widget=forms.RadioSelect,
    )
    reason = forms.CharField(
        required=False,
        max_length=500,
        widget=forms.TextInput(attrs={"placeholder": "Optional, e.g. Priya off sick"}),
    )

    def __init__(self, *args: Any, job: Job, **kwargs: Any) -> None:
        """Limit choices to active employees in the responsible department."""
        super().__init__(*args, **kwargs)
        employee_field = self.fields["employee"]
        assert isinstance(employee_field, forms.ModelChoiceField)  # noqa: S101
        employee_field.queryset = Employee.objects.filter(
            department_id=job.issue_type.department_id,
            user__is_active=True,
        )

    @property
    def as_case_officer(self) -> bool:
        """Return whether the chosen role is case officer."""
        return bool(self.cleaned_data["role"] == "case_officer")


class RemoveFromWorkForm(forms.Form):
    """Take someone off a job, with an optional reason."""

    assignment = forms.IntegerField(widget=forms.HiddenInput)
    reason = forms.CharField(required=False, max_length=500)


class PhotoField(forms.FileField):
    """An uploaded photo from the phone's camera or gallery."""

    def __init__(self, **kwargs: Any) -> None:
        """Ask phones to open the camera."""
        kwargs.setdefault("required", False)
        kwargs.setdefault(
            "widget",
            forms.ClearableFileInput(
                attrs={"accept": "image/*", "capture": "environment"}
            ),
        )
        super().__init__(**kwargs)

    def clean(self, data: Any, initial: Any = None) -> Any:
        """Accept image files only."""
        image = super().clean(data, initial)
        content_type = getattr(image, "content_type", "") or ""
        if image and not content_type.startswith("image/"):
            raise forms.ValidationError("Upload a photo (an image file).")
        return image


class BeforePhotoForm(forms.Form):
    """A before photo, or the reason one could not be taken."""

    photo = PhotoField()
    no_photo_reason = forms.CharField(required=False, max_length=1000)


class CommentForm(forms.Form):
    """A comment from the officer to their manager."""

    content = forms.CharField(
        max_length=2000,
        widget=forms.Textarea(
            attrs={
                "aria-label": "Comment",
                "data-dictate": True,
                "placeholder": "Write a comment…",
                "rows": 5,
            }
        ),
    )


class AnalyticsFilterForm(forms.Form):
    """Narrow the analytics page to some dates, a problem type, priority or officer.

    Every field is optional. Dates go together: with both set they replace
    the preset period; with one missing, the preset is used.
    """

    MAX_DAYS = 3 * 366

    start = forms.DateField(
        label="From", required=False, widget=forms.DateInput(attrs={"type": "date"})
    )
    end = forms.DateField(
        label="To", required=False, widget=forms.DateInput(attrs={"type": "date"})
    )
    issue_type = forms.ModelChoiceField(
        label="Problem type",
        queryset=IssueType.objects.none(),
        required=False,
        empty_label="All problem types",
    )
    priority = forms.ModelChoiceField(
        queryset=Priority.objects.none(),
        required=False,
        empty_label="All priorities",
    )
    officer = forms.ModelChoiceField(
        label="Case officer",
        queryset=Employee.objects.none(),
        required=False,
        empty_label="All officers",
    )

    def __init__(self, *args: Any, department: Department, **kwargs: Any) -> None:
        """Offer only the manager's own department's types and staff."""
        super().__init__(*args, **kwargs)
        fields = self.fields
        fields["issue_type"].queryset = IssueType.objects.filter(  # type: ignore[attr-defined]
            department=department
        ).order_by("name")
        priorities = Priority.objects.all()
        order = {code: index for index, code in enumerate(PRIORITY_ORDER)}
        fields["priority"].queryset = priorities  # type: ignore[attr-defined]
        fields["priority"].choices = [("", "All priorities")] + [  # type: ignore[attr-defined]
            (p.pk, p.label)
            for p in sorted(priorities, key=lambda p: order.get(p.code, len(order)))
        ]
        fields["officer"].queryset = Employee.objects.filter(  # type: ignore[attr-defined]
            department=department, user__is_active=True
        ).order_by("name")

    def clean(self) -> dict[str, Any]:
        """Check the dates make a sensible range, and none is in the future."""
        data = super().clean() or {}
        start, end = data.get("start"), data.get("end")
        today = timezone.localdate()
        if start and start > today:
            self.add_error("start", "Pick a date that isn't in the future.")
        if end and end > today:
            data["end"] = today
            end = today
        if start and end and start > end:
            self.add_error("end", "The end date must be on or after the start date.")
        elif start and end and (end - start).days > self.MAX_DAYS:
            self.add_error("end", "Pick a range of three years or less.")
        if bool(start) != bool(end):
            missing = "end" if start else "start"
            self.add_error(missing, "Pick both dates, or neither.")
        return data

    def dates(self) -> tuple[date, date] | None:
        """Return the chosen first and last days, or None to use the preset."""
        if not self.is_valid():
            return None
        start, end = self.cleaned_data.get("start"), self.cleaned_data.get("end")
        return (start, end) if start and end else None

    def filters(self) -> Filters:
        """Return the chosen type, priority and officer; empty if invalid."""
        if not self.is_valid():
            return Filters()
        data = self.cleaned_data
        return Filters(
            data.get("issue_type"), data.get("priority"), data.get("officer")
        )
