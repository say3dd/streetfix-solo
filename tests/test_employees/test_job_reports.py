"""Tests for residents' reports and similar jobs nearby on the job page."""

from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from django.urls import reverse

from employees.dispatch import dispatchable_work
from employees.job_models import Job, JobStatus
from employees.job_reports import how_joined, how_placed, nearby_jobs
from employees.organisation_models import Employee, IssueType
from user_reports.models import UserReport
from user_reports.triage import place_on_job

# About 0.0024 degrees of latitude is 265 m.
NEAR = Decimal("0.0024")


@pytest.fixture
def triaged_job(make_job: Callable[..., Job]) -> Callable[..., Job]:
    """Provide a factory for triaged jobs, optionally moved north."""

    def make(issue_code: str = "POTHOLE", north: Decimal = Decimal(0)) -> Job:
        job = make_job(issue_code)
        job.latitude += north
        job.save()
        job.transition_to(JobStatus.objects.get(code="TRIAGED"))
        return job

    return make


def report_for(job: Job, **fields: object) -> UserReport:
    """Save a resident's report and put it on the job's issue type, as triage does."""
    values: dict[str, object] = {
        "issue_type": job.issue_type,
        "description": "Deep pothole in the left lane.",
        "latitude": job.latitude,
        "longitude": job.longitude,
        **fields,
    }
    report = UserReport.objects.create(**values)
    return place_on_job(report, job.issue_type, notes="test")


def test_dispatch_counts_residents_reports(
    manager_client: Client, manager: Employee, triaged_job: Callable[..., Job]
) -> None:
    """Each job shows how many residents reported it."""
    job = triaged_job()
    report_for(job)
    report_for(job, latitude=job.latitude + Decimal("0.0001"))
    staff_job = triaged_job("STREET_LIGHT")

    counts = {
        item.pk: item.report_count  # type: ignore[attr-defined]
        for item in dispatchable_work(manager.department)
    }
    response = manager_client.get(reverse("employees:dispatch"))

    assert counts == {job.pk: 2, staff_job.pk: 0}
    assert "2 reports" in response.content.decode()


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"classified_by": "NONE"}, "Resident chose Pothole"),
        (
            {
                "classified_by": "AI",
                "suggested": True,
                "classification_confident": True,
            },
            "Resident chose Pothole; the AI agreed",
        ),
        (
            {"classified_by": "AI", "suggested": True},
            "Resident chose Pothole; the AI agreed (unsure)",
        ),
        (
            {
                "classified_by": "AI",
                "suggested": True,
                "classification_confident": True,
                "chosen": None,
            },
            "The AI chose Pothole (sure); resident wasn't sure",
        ),
        (
            {"classified_by": "KEYWORDS", "suggested": True, "chosen": None},
            "Keyword match: Pothole; resident wasn't sure",
        ),
        ({"classified_by": "STAFF"}, "Placed by Manager from Needs a look"),
    ],
)
def test_how_each_report_was_placed(
    triaged_job: Callable[..., Job],
    manager: Employee,
    fields: dict[str, Any],
    expected: str,
) -> None:
    """The job page says who decided the problem type."""
    pothole = triaged_job().issue_type
    report = UserReport(
        issue_type=fields.pop("chosen", pothole),
        suggested_issue_type=pothole if fields.pop("suggested", False) else None,
        reviewed_by=manager,
        **fields,
    )

    assert how_placed(report) == expected


def test_the_ai_choosing_a_different_type_says_what_the_resident_said(
    triaged_job: Callable[..., Job], make_job: Callable[..., Job]
) -> None:
    """When the AI overrules the resident, both are shown."""
    pothole = triaged_job().issue_type
    drain: IssueType = make_job("BLOCKED_DRAIN").issue_type
    report = UserReport(
        issue_type=drain,
        suggested_issue_type=pothole,
        classified_by="AI",
        classification_confident=True,
    )

    assert (
        how_placed(report) == "The AI chose Pothole (sure); resident said Blocked Drain"
    )


def test_reports_say_whether_they_started_or_joined_the_job(
    triaged_job: Callable[..., Job],
) -> None:
    """A joining report says how far it was from the job."""
    job = triaged_job()
    first = UserReport(
        triage=UserReport.Triage.NEW_JOB, latitude=job.latitude, longitude=job.longitude
    )
    second = UserReport(
        triage=UserReport.Triage.ADDED_TO_JOB,
        latitude=job.latitude + Decimal("0.0003"),
        longitude=job.longitude,
    )

    assert how_joined(first, job) == "Started this job"
    assert how_joined(second, job) == "Joined, 33 m away"


def test_job_page_lists_residents_reports(
    manager_client: Client, triaged_job: Callable[..., Job]
) -> None:
    """Managers see each report, where it came from and how it was placed."""
    job = triaged_job()
    report = report_for(job, channel=UserReport.Channel.AI_CHAT)

    page = manager_client.get(
        reverse("employees:dispatch_detail", args=[job.pk])
    ).content.decode()

    assert report.reference in page
    assert "AI assistant" in page
    assert "Deep pothole in the left lane." in page
    assert "Resident chose Pothole" in page


def test_job_page_says_when_staff_added_the_job(
    manager_client: Client, triaged_job: Callable[..., Job]
) -> None:
    """A job with no resident reports says so."""
    job = triaged_job()

    page = manager_client.get(reverse("employees:dispatch_detail", args=[job.pk]))

    assert "This job was added by staff." in page.content.decode()


def test_nearby_jobs_are_open_jobs_of_the_same_type(
    triaged_job: Callable[..., Job],
) -> None:
    """Close open jobs of the same type are listed, closest first."""
    job = triaged_job()
    near = triaged_job(north=NEAR)
    nearer = triaged_job(north=NEAR / 2)
    triaged_job("STREET_LIGHT", north=NEAR)  # another type
    triaged_job(north=NEAR * 2)  # too far
    closed = triaged_job(north=NEAR)
    Job.objects.filter(pk=closed.pk).update(status=JobStatus.objects.get(code="CLOSED"))

    found = nearby_jobs(job)

    assert [(item.job, item.metres) for item in found] == [(nearer, 133), (near, 267)]


def test_job_page_shows_similar_jobs_nearby(
    manager_client: Client, triaged_job: Callable[..., Job]
) -> None:
    """Near-duplicates link to each other."""
    job = triaged_job()
    near = triaged_job(north=NEAR)

    page = manager_client.get(
        reverse("employees:dispatch_detail", args=[job.pk])
    ).content.decode()

    assert "Similar jobs nearby" in page
    assert reverse("employees:dispatch_detail", args=[near.pk]) in page
    assert "267 m away" in page
