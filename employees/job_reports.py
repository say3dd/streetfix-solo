"""What residents said about a job, and other jobs like it close by.

Shown on the manager's job page, so they can see how many people reported
the problem, how triage placed each report, and spot near-duplicates that
were too far apart to be joined automatically.
"""

import math
from dataclasses import dataclass
from decimal import Decimal

from django.conf import settings

from user_reports.models import UserReport
from user_reports.triage import DEGREES_PER_METRE, OPEN_JOB_EXCLUDED, metres_between

from .job_models import Job
from .organisation_models import IssueType


@dataclass(frozen=True)
class ResidentReport:
    """One resident's report on a job, with how it got there."""

    report: UserReport
    placed: str
    joined: str


@dataclass(frozen=True)
class NearbyJob:
    """An open job of the same type a short distance away."""

    job: Job
    metres: int


def how_placed(report: UserReport) -> str:
    """Say in a line who decided the report's problem type."""
    said = report.issue_type.name if report.issue_type else None
    thought = report.suggested_issue_type
    source = report.classified_by
    if source == UserReport.Classifier.STAFF:
        reviewer = report.reviewed_by.name if report.reviewed_by else "a manager"
        return f"Placed by {reviewer} from Needs a look"
    if source == UserReport.Classifier.RESIDENT:
        return "Resident said it's the same problem"
    if source == UserReport.Classifier.AI and thought is not None:
        if said == thought.name:
            sure = "" if report.classification_confident else " (unsure)"
            return f"Resident chose {said}; the AI agreed{sure}"
        resident = f"resident said {said}" if said else "resident wasn't sure"
        return f"The AI chose {thought.name} (sure); {resident}"
    if source == UserReport.Classifier.KEYWORDS and thought is not None:
        return f"Keyword match: {thought.name}; resident wasn't sure"
    return f"Resident chose {said}" if said else "Placed automatically"


def how_joined(report: UserReport, job: Job) -> str:
    """Say whether the report started the job or joined it, and how far away."""
    if report.triage == UserReport.Triage.NEW_JOB:
        return "Started this job"
    metres = metres_between(
        report.latitude, report.longitude, job.latitude, job.longitude
    )
    return f"Joined, {round(metres)} m away"


def residents_reports(job: Job) -> list[ResidentReport]:
    """Return the job's reports in the order they were placed, with how."""
    reports = (
        job.user_reports.select_related(
            "issue_type", "suggested_issue_type", "reviewed_by"
        )
        .prefetch_related("photos")
        # In the order triage placed them, so the one that started the job is first.
        .order_by("triaged_at", "created_at", "pk")
    )
    return [
        ResidentReport(
            report=report, placed=how_placed(report), joined=how_joined(report, job)
        )
        for report in reports
    ]


def nearby_jobs(job: Job) -> list[NearbyJob]:
    """Return open jobs of the same type nearby, closest first.

    These were too far apart to be joined automatically, but may still be
    the same problem reported from a slightly different spot.
    """
    found = open_jobs_near(job.latitude, job.longitude, job.issue_type)
    return [item for item in found if item.job != job][: settings.NEARBY_JOBS_SHOWN]


def open_jobs_near(
    latitude: Decimal, longitude: Decimal, issue_type: IssueType | None
) -> list[NearbyJob]:
    """Return open jobs around a point, closest first.

    With no type given, any known problem counts, but not inspections.
    """
    radius = settings.NEARBY_JOBS_RADIUS_METRES
    lat_margin = Decimal(str(radius * DEGREES_PER_METRE))
    lng_margin = lat_margin / Decimal(str(max(math.cos(math.radians(latitude)), 0.01)))
    candidates = (
        Job.objects.filter(
            latitude__range=(latitude - lat_margin, latitude + lat_margin),
            longitude__range=(longitude - lng_margin, longitude + lng_margin),
        )
        .exclude(status__code__in=OPEN_JOB_EXCLUDED)
        .select_related("status", "priority", "issue_type")
    )
    if issue_type is not None:
        candidates = candidates.filter(issue_type=issue_type)
    else:
        candidates = candidates.exclude(issue_type__code=IssueType.INSPECTION)
    found = [
        NearbyJob(
            job=job,
            metres=round(
                metres_between(latitude, longitude, job.latitude, job.longitude)
            ),
        )
        for job in candidates
    ]
    return sorted(
        (item for item in found if item.metres <= radius), key=lambda i: i.metres
    )
