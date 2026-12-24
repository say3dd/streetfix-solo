"""Field work: what an officer does on site, from arriving to reporting.

These keep the visit report, its photos and the job's status in
step, so views and other callers do not have to.
"""

from typing import Any

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from . import geo
from .dispatch import PRIORITY_RANK, _rank, _status
from .job_models import Job, JobComment, Priority, VisitPhoto, VisitReport
from .organisation_models import Employee, IssueType
from .photo_storage import store_photo

# Work an officer can still act on. Anything else is paused, finished or
# waiting on a manager.
ACTIVE_STATUSES = ("ASSIGNED", "IN_PROGRESS")
NO_PHOTO_REASON_MIN_LENGTH = 15

# Where each visit outcome leaves the job.
OUTCOME_STATUS = {
    VisitReport.Outcome.FIXED: "RESOLVED",
    VisitReport.Outcome.NO_FAULT_FOUND: "RESOLVED",
    VisitReport.Outcome.TEMPORARY_FIX: "ON_HOLD",
    VisitReport.Outcome.FURTHER_WORK: "ON_HOLD",
    VisitReport.Outcome.NO_ACCESS: "ON_HOLD",
}


def my_work(employee: Employee) -> QuerySet[Job]:
    """Return the active work an employee is on, most pressing first."""
    return (
        Job.objects.filter(
            assignments__employee=employee,
            assignments__unassigned_at__isnull=True,
            status__code__in=ACTIVE_STATUSES,
        )
        .select_related("issue_type", "priority", "status")
        .annotate(
            priority_rank=_rank("priority__code", PRIORITY_RANK),
        )
        .order_by("priority_rank", "created_at")
        .distinct()
    )


def reported_today(employee: Employee) -> QuerySet[VisitReport]:
    """Return the visit reports an employee has submitted today."""
    start = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    return VisitReport.objects.filter(
        employee=employee, submitted_at__gte=start
    ).select_related("job__issue_type", "job__status")


def is_case_officer(job: Job, employee: Employee) -> bool:
    """Return whether the employee is the job's current case officer."""
    return job.assignments.filter(
        employee=employee, is_case_officer=True, unassigned_at__isnull=True
    ).exists()


def draft_report(job: Job, employee: Employee) -> VisitReport | None:
    """Return the employee's unsubmitted report for this visit, if any."""
    return job.visit_reports.filter(
        employee=employee, submitted_at__isnull=True
    ).first()


def with_visit(item: Job, employee: Employee) -> Job:
    """Attach the officer's role, next step and the job's address."""
    report = draft_report(item, employee)
    arrived = report is not None and report.arrived_at is not None
    item.is_case_officer = is_case_officer(item, employee)  # type: ignore[attr-defined]
    item.next_step = (  # type: ignore[attr-defined]
        "in_progress"
        if item.status.code == "IN_PROGRESS"
        else "arrived"
        if arrived
        else "assigned"
    )
    item.address = geo.street_address(item)  # type: ignore[attr-defined]
    return item


def day_of_work(employee: Employee) -> tuple[list[Job], Job | None, geo.DayPlan]:
    """Return the officer's jobs in route order, the current one and ETAs."""
    jobs = [with_visit(item, employee) for item in my_work(employee)]
    current = next((j for j in jobs if j.next_step != "assigned"), None)  # type: ignore[attr-defined]
    if current is not None:
        jobs.remove(current)
        jobs.insert(0, current)
    plan = geo.plan_day(jobs, on_site=current)
    for job in jobs:
        job.leg = plan.legs.get(job.pk)  # type: ignore[attr-defined]
    return jobs, current, plan


def _check_case_officer(job: Job, employee: Employee) -> None:
    if not is_case_officer(job, employee):
        raise ValidationError("Only the case officer can do this.")


def arrive(job: Job, employee: Employee) -> VisitReport:
    """Record that the case officer has arrived on site."""
    _check_case_officer(job, employee)
    if job.status.code != "ASSIGNED":
        raise ValidationError("You can only arrive at assigned work.")
    report = draft_report(job, employee) or VisitReport(job=job, employee=employee)
    if report.arrived_at is None:
        report.arrived_at = timezone.now()
        report.save()
    return report


def _store_photo(job_id: int, image: UploadedFile[Any]) -> str:
    """Save an officer's site photo and return its URL."""
    return store_photo(f"work-photos/{job_id}", image)


def add_photo(
    report: VisitReport, image: UploadedFile[Any], *, tag: str, employee: Employee
) -> VisitPhoto:
    """Store an uploaded photo and attach it to the report."""
    if report.is_submitted:
        raise ValidationError("This report has already been submitted.")
    return VisitPhoto.objects.create(
        visit_report=report,
        uploaded_by=employee,
        tag=tag,
        image_url=_store_photo(report.job_id, image),
    )


@transaction.atomic
def start_work(
    report: VisitReport, employee: Employee, *, no_photo_reason: str = ""
) -> None:
    """Start work once there is a before photo, or a reason there is none."""
    job = report.job
    _check_case_officer(job, employee)
    if job.status.code != "ASSIGNED":
        raise ValidationError("This work has already started.")
    reason = no_photo_reason.strip()
    if not report.has_before_photo():
        if len(reason) < NO_PHOTO_REASON_MIN_LENGTH:
            raise ValidationError(
                "Take a before photo, or explain why you can't "
                f"(at least {NO_PHOTO_REASON_MIN_LENGTH} characters)."
            )
        report.no_before_photo_reason = reason
        report.save(update_fields=("no_before_photo_reason",))
    job.transition_to(
        _status("IN_PROGRESS"), changed_by=employee, notes="Work started on site"
    )


@transaction.atomic
def set_problem_type(job: Job, employee: Employee, issue_type: IssueType) -> None:
    """Say what an inspection found, so it carries on as a job of that type.

    The officer can change their mind until they submit their report.
    """
    _check_case_officer(job, employee)
    if not job.inspection:
        raise ValidationError("Only inspections can have their problem type set.")
    if job.status.code != "IN_PROGRESS":
        raise ValidationError("Start the work before saying what the problem is.")
    if issue_type == job.issue_type:
        return
    job.issue_type = issue_type
    job.priority = issue_type.default_priority or Priority.objects.get(code="NORMAL")
    job.save(update_fields=("issue_type", "priority"))
    add_comment(job, employee, f"Inspected: the problem is {issue_type.name}.")


@transaction.atomic
def submit_report(report: VisitReport, employee: Employee) -> None:
    """Submit the visit report and move the job on from it."""
    job = report.job
    _check_case_officer(job, employee)
    if job.status.code != "IN_PROGRESS":
        raise ValidationError("Start the work before reporting on it.")
    report.submit()
    outcome = VisitReport.Outcome(report.outcome)
    job.transition_to(
        _status(OUTCOME_STATUS[outcome]),
        changed_by=employee,
        notes=f"Visit report: {outcome.label}",
    )


def add_comment(job: Job, employee: Employee, text: str) -> None:
    """Leave a comment on the job for the manager."""
    if not text.strip():
        raise ValidationError("Write your comment first.")
    JobComment.objects.create(job=job, author=employee, content=text.strip())


@transaction.atomic
def submit_report_with_summary(
    report: VisitReport, employee: Employee, text: str
) -> JobComment:
    """Submit the report and leave the officer's approved summary as a comment."""
    text = text.strip()
    if not text:
        raise ValidationError("The summary can't be empty.")
    report.ai_summary = text
    report.save(update_fields=("ai_summary",))
    submit_report(report, employee)
    return JobComment.objects.create(
        job=report.job,
        author=employee,
        content=f"Visit summary, approved by {employee}:\n\n{text}",
    )
