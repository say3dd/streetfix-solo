"""Template tags for the priority and status chips on employee pages."""

from datetime import timedelta

from django import template
from django.utils.html import format_html
from django.utils.safestring import SafeString

from employees.job_models import Job, Priority

register = template.Library()

PRIORITY_COLOURS = {
    "CRITICAL": "#d92d20",
    "HIGH": "#c27c00",
    "NORMAL": "#2563eb",
    "LOW": "#64748b",
}
DEFAULT_COLOUR = "#64748b"

# Status codes mapped onto the stylesheet's status colours.
STATUS_STYLES = {
    "SUBMITTED": "triage",
    "TRIAGED": "ready",
    "ASSIGNED": "assigned",
    "IN_PROGRESS": "in_progress",
    "AWAITING_INFORMATION": "requires_attention",
    "AWAITING_PARTS": "requires_attention",
    "ON_HOLD": "requires_attention",
    "RESOLVED": "completed",
    "CLOSED": "completed",
    "CANCELLED": "cancelled",
}


@register.simple_tag
def priority(option: Priority | None) -> SafeString | str:
    """Render a priority as a coloured chip."""
    if option is None:
        return ""
    return format_html(
        '<span class="priority" style="--c:{}">{}</span>',
        PRIORITY_COLOURS.get(option.code, DEFAULT_COLOUR),
        option.label,
    )


@register.filter
def priority_colour(option: Priority) -> str:
    """Return a priority's colour, for numbers that match the map's pins."""
    return PRIORITY_COLOURS.get(option.code, DEFAULT_COLOUR)


@register.simple_tag
def status(job: Job) -> SafeString:
    """Render a job's status as a coloured chip."""
    return format_html(
        '<span class="status s-{}">{}</span>',
        STATUS_STYLES.get(job.status.code, ""),
        job.status.label,
    )


# Officer steps mapped onto the phone stylesheet's status colours.
OFFICER_STEPS = ("assigned", "arrived", "in_progress")


@register.simple_tag
def officer_status(job: Job) -> SafeString:
    """Render where the officer is with a job as a coloured chip.

    Arrived is the officer's own step rather than a job status, so
    it is named here; the others show the status label from the admin.
    """
    step = getattr(job, "next_step", "")
    style = step if step in OFFICER_STEPS else ""
    label = "Arrived" if step == "arrived" else job.status.label
    return format_html('<span class="st s-{}">{}</span>', style, label)


@register.filter
def minutes(value: float | timedelta | None) -> str:
    """Show a duration, or a number of minutes, as "45 min" or "1h 05m"."""
    if isinstance(value, timedelta):
        value = value / timedelta(minutes=1)
    total = round(value or 0)
    if total < 60:
        return f"{total} min"
    return f"{total // 60}h {total % 60:02d}m"
