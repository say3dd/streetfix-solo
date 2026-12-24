"""Automatic triage: decide each new report's problem type and job.

Runs straight after a report is saved, with nobody involved:

1. Check the problem type the resident picked (``classify``).
2. Settle the type: keep the resident's choice, switch to the check's type
   when the check is sure, or leave the report for a manager to look at.
3. Add the report to an open job of the same type close by, or start a new
   job ready for dispatch. A job's priority goes up one level once enough
   residents have reported it.

A resident who says theirs is the same problem as one already reported skips
all that and joins its job (``join_job``).

Managers only see the reports left for them (``needs_review``).
"""

import math
from collections.abc import Sequence
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from employees.job_models import CancellationReason, Job, JobStatus, Priority
from employees.organisation_models import Department, Employee, IssueType

from .classify import Classification, classify
from .models import UserReport
from .updates import notify_after_save

OPEN_JOB_EXCLUDED = ("RESOLVED", "CLOSED", "CANCELLED")
PRIORITY_LADDER = ("LOW", "NORMAL", "HIGH", "CRITICAL")
EARTH_RADIUS_METRES = 6_371_000
# Roughly one metre in degrees of latitude, used for a quick bounding box.
DEGREES_PER_METRE = 1 / 111_000


def triage_report(report: UserReport, photos: Sequence[bytes] = ()) -> UserReport:
    """Check a new report's type and put it on a job, or leave it for review."""
    result = classify(report.description, report.issue_type, photos)
    issue_type = settle_type(report.issue_type, result)
    record_check(report, result)
    if issue_type is None:
        report.triage = UserReport.Triage.NEEDS_REVIEW
        report.triaged_at = timezone.now()
        report.save()
        notify_after_save(report)
        return report
    return place_on_job(report, issue_type, notes=triage_note(report, result))


def settle_type(chosen: IssueType | None, result: Classification) -> IssueType | None:
    """Return the type to use, or ``None`` when a person should decide."""
    if result.issue_type is not None and result.confident:
        return result.issue_type
    if result.source == UserReport.Classifier.NONE:
        return chosen
    if chosen is not None and result.issue_type == chosen:
        return chosen
    return None


def record_check(report: UserReport, result: Classification) -> None:
    """Keep what the check thought next to what the resident said."""
    report.classified_by = result.source
    report.suggested_issue_type = result.issue_type
    report.classification_confident = result.confident
    report.classification_reason = result.reason


def triage_note(report: UserReport, result: Classification) -> str:
    """Say in a line why the job got this type, for the job's history."""
    said = report.issue_type.name if report.issue_type else "not sure"
    if result.source == UserReport.Classifier.NONE:
        return f"Triaged automatically. Resident said {said}."
    thought = result.issue_type.name if result.issue_type else "none of our types"
    sure = "sure" if result.confident else "unsure"
    check = UserReport.Classifier(result.source).label
    return (
        f"Triaged automatically. Resident said {said}; {check} said {thought} ({sure})."
    )


@transaction.atomic
def place_on_job(
    report: UserReport,
    issue_type: IssueType,
    *,
    notes: str,
    reviewed_by: Employee | None = None,
) -> UserReport:
    """Add the report to a nearby open job of this type, or start a new one."""
    job = nearby_open_job(issue_type, report.latitude, report.longitude)
    if job is None:
        job = start_job(report, issue_type, notes=notes, started_by=reviewed_by)
        report.triage = UserReport.Triage.NEW_JOB
    else:
        report.triage = UserReport.Triage.ADDED_TO_JOB
    report.job = job
    report.reviewed_by = reviewed_by
    report.triaged_at = timezone.now()
    report.save()
    if report.triage == UserReport.Triage.ADDED_TO_JOB:
        raise_priority_if_widely_reported(job)
    notify_after_save(report)
    return report


def start_job(
    report: UserReport,
    issue_type: IssueType,
    *,
    notes: str,
    started_by: Employee | None = None,
    inspection: bool = False,
) -> Job:
    """Start a job where the report is, ready for dispatch."""
    job = Job.objects.create(
        issue_type=issue_type,
        latitude=report.latitude,
        longitude=report.longitude,
        priority=issue_type.default_priority or Priority.objects.get(code="NORMAL"),
        status=JobStatus.objects.get(code="SUBMITTED"),
        inspection=inspection,
    )
    job.transition_to(
        JobStatus.objects.get(code="TRIAGED"), changed_by=started_by, notes=notes
    )
    return job


def join_job(report: UserReport, job: Job, photos: Sequence[bytes] = ()) -> UserReport:
    """Add the report to the job the resident picked as the same problem."""
    with transaction.atomic():
        still_open = (
            Job.objects.select_for_update()
            .filter(pk=job.pk)
            .exclude(status__code__in=OPEN_JOB_EXCLUDED)
            .exists()
        )
        if still_open:
            report.classified_by = UserReport.Classifier.RESIDENT
            report.triage = UserReport.Triage.ADDED_TO_JOB
            report.job = job
            report.triaged_at = timezone.now()
            report.save()
            raise_priority_if_widely_reported(job)
            notify_after_save(report)
            return report
    # It ended while they were filling in the form, so treat theirs as new.
    return triage_report(report, photos)


def nearby_open_job(
    issue_type: IssueType, latitude: Decimal, longitude: Decimal
) -> Job | None:
    """Return the closest open job of this type within the duplicate radius."""
    radius = settings.DUPLICATE_RADIUS_METRES
    lat_margin = Decimal(str(radius * DEGREES_PER_METRE))
    # Degrees of longitude shrink towards the poles.
    lng_margin = lat_margin / Decimal(str(max(math.cos(math.radians(latitude)), 0.01)))
    candidates = (
        Job.objects.filter(
            issue_type=issue_type,
            latitude__range=(latitude - lat_margin, latitude + lat_margin),
            longitude__range=(longitude - lng_margin, longitude + lng_margin),
        )
        .exclude(status__code__in=OPEN_JOB_EXCLUDED)
        .select_for_update()
    )
    distances = [
        (metres_between(latitude, longitude, job.latitude, job.longitude), job)
        for job in candidates
    ]
    within = [(metres, job) for metres, job in distances if metres <= radius]
    return min(within, key=lambda pair: pair[0])[1] if within else None


def metres_between(lat1: Decimal, lng1: Decimal, lat2: Decimal, lng2: Decimal) -> float:
    """Distance between two points in metres (haversine)."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = phi2 - phi1
    d_lambda = math.radians(lng2) - math.radians(lng1)
    a = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    )
    return 2 * EARTH_RADIUS_METRES * math.asin(math.sqrt(a))


def raise_priority_if_widely_reported(job: Job) -> None:
    """Raise the job's priority one level when it reaches the report threshold."""
    if job.user_reports.count() != settings.PRIORITY_BUMP_REPORTS:
        return
    current = job.priority.code
    if current not in PRIORITY_LADDER or current == PRIORITY_LADDER[-1]:
        return
    job.priority = Priority.objects.get(
        code=PRIORITY_LADDER[PRIORITY_LADDER.index(current) + 1]
    )
    job.save(update_fields=("priority",))


def needs_review(department: Department) -> QuerySet[UserReport]:
    """Reports waiting for a person: the department's, plus ones with no type yet."""
    return (
        UserReport.objects.filter(triage=UserReport.Triage.NEEDS_REVIEW)
        .filter(
            Q(issue_type__department=department)
            | Q(issue_type__isnull=True, suggested_issue_type__isnull=True)
            | Q(suggested_issue_type__department=department)
        )
        .select_related("issue_type", "suggested_issue_type")
        .order_by("created_at")
    )


def review_as(
    report: UserReport, issue_type: IssueType, reviewer: Employee
) -> UserReport:
    """A manager settles the type; the report then goes to a job as usual."""
    report.classified_by = UserReport.Classifier.STAFF
    return place_on_job(
        report,
        issue_type,
        notes=f"Type set to {issue_type.name} by {reviewer.name}.",
        reviewed_by=reviewer,
    )


@transaction.atomic
def send_to_look(report: UserReport, reviewer: Employee) -> Job:
    """Start an inspection, for a report nobody can work out from here.

    It never joins another job: two unclear reports close together may be
    about different things. Sending the same report twice makes one job.
    """
    current = UserReport.objects.select_for_update().get(pk=report.pk)
    if current.job is not None:
        return current.job
    job = start_job(
        current,
        IssueType.objects.inspection(reviewer.department),
        notes=f"{reviewer.name} sent someone to look.",
        started_by=reviewer,
        inspection=True,
    )
    current.classified_by = UserReport.Classifier.STAFF
    current.triage = UserReport.Triage.NEW_JOB
    current.job = job
    current.reviewed_by = reviewer
    current.triaged_at = timezone.now()
    current.save()
    notify_after_save(current)
    return job


def reject(
    report: UserReport, reason: CancellationReason, reviewer: Employee
) -> UserReport:
    """A manager turns the report away without making a job."""
    report.triage = UserReport.Triage.REJECTED
    report.rejection_reason = reason
    report.reviewed_by = reviewer
    report.triaged_at = timezone.now()
    report.save()
    notify_after_save(report)
    return report
