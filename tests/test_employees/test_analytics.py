"""Tests for the manager's analytics page and the figures behind it."""

import json
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from employees.analytics import (
    CANCELLED,
    FIXED,
    NO_FAULT,
    OPEN,
    analytics,
    buckets,
    change,
    describe,
    job_facts,
    window,
)
from employees.job_models import (
    CancellationReason,
    Job,
    JobStatus,
    JobStatusChange,
    VisitReport,
)
from employees.organisation_models import Employee
from user_reports.models import UserReport

NOW = timezone.make_aware(datetime(2026, 12, 3, 15, 0))  # a Thursday
DAY = timedelta(days=1)


def move(job: Job, code: str, when: datetime, **details: object) -> None:
    """Move the job to a status, recorded as happening at a given moment."""
    job.transition_to(JobStatus.objects.get(code=code), **details)  # type: ignore[arg-type]
    latest = JobStatusChange.objects.filter(job=job).latest("pk")
    JobStatusChange.objects.filter(pk=latest.pk).update(changed_at=when)
    job.refresh_from_db()


def backdate(job: Job, when: datetime) -> Job:
    """Say the job came in at a given moment, with a report from that moment."""
    Job.objects.filter(pk=job.pk).update(created_at=when)
    report = UserReport.objects.create(
        job=job,
        issue_type=job.issue_type,
        description="Test",
        latitude=Decimal("51.5"),
        longitude=Decimal("-0.12"),
        triage=UserReport.Triage.NEW_JOB,
    )
    UserReport.objects.filter(pk=report.pk).update(created_at=when)
    job.refresh_from_db()
    return job


def finish(
    job: Job,
    officer: Employee,
    *,
    booked: datetime,
    closed: datetime,
    outcome: str = VisitReport.Outcome.FIXED,
) -> None:
    """Book the job in, visit it with an outcome, and close it."""
    move(job, "TRIAGED", job.created_at)
    move(job, "ASSIGNED", booked)
    move(job, "IN_PROGRESS", booked)
    VisitReport.objects.create(
        job=job, employee=officer, submitted_at=closed, outcome=outcome
    )
    move(job, "RESOLVED", closed)
    move(job, "CLOSED", closed)
    Job.objects.filter(pk=job.pk).update(ended_at=closed)
    job.refresh_from_db()


@pytest.fixture
def officer(make_employee: Callable[..., Employee]) -> Employee:
    """Provide a Roads officer."""
    return make_employee("priya")


def test_weeks_end_tonight_and_months_include_this_one() -> None:
    """Thirty days is five weeks to midnight tonight; a year is twelve months."""
    weeks = buckets("30", NOW)
    assert len(weeks) == 5
    assert (
        weeks[-1].end
        == timezone.localtime(NOW).replace(hour=0, minute=0, second=0, microsecond=0)
        + DAY
    )
    assert all(b.end - b.start == 7 * DAY for b in weeks)

    months = buckets("365", NOW)
    assert [m.label for m in (months[0], months[-1])] == ["Jan 2026", "Dec 2026"]
    assert months[-1].holds(NOW)
    assert all(a.end == b.start for a, b in zip(months, months[1:], strict=False))


def test_durations_read_as_hours_or_days() -> None:
    """Short waits are in hours, longer ones in days, missing ones a dash."""
    assert describe(None) == "—"
    assert describe(timedelta(hours=5)) == "5 hours"
    assert describe(timedelta(minutes=10)) == "1 hour"
    assert describe(timedelta(days=2, hours=12)) == "2.5 days"


def test_change_says_whether_it_is_good_news() -> None:
    """More reports fixed is good; a longer wait is bad."""
    assert change(12, 10) == ("↑ 20% on the period before", True)
    assert change(12, 10, lower_is_better=True) == ("↑ 20% on the period before", False)
    assert change(5, 5) == ("Same as the period before", None)
    assert change(5, 0) == ("", None)
    assert change(None, 5) == ("", None)


@pytest.mark.django_db
def test_job_facts_time_booking_in_and_fixing(
    make_job: Callable[..., Job], officer: Employee
) -> None:
    """Times run from the report to booking in, and to closing a fixed job."""
    job = backdate(make_job(), NOW - 10 * DAY)
    finish(job, officer, booked=NOW - 8 * DAY, closed=NOW - 5 * DAY)

    facts = job_facts(job)

    assert facts.outcome == FIXED
    assert facts.to_book_in == 2 * DAY
    assert facts.to_fix == 5 * DAY
    assert facts.visits == 1


@pytest.mark.django_db
def test_job_facts_outcomes(make_job: Callable[..., Job], officer: Employee) -> None:
    """A closed job with no fault, a cancelled job and an open job."""
    no_fault = backdate(make_job(), NOW - 10 * DAY)
    finish(
        no_fault,
        officer,
        booked=NOW - 9 * DAY,
        closed=NOW - 8 * DAY,
        outcome=VisitReport.Outcome.NO_FAULT_FOUND,
    )
    cancelled = backdate(make_job(), NOW - 10 * DAY)
    move(
        cancelled,
        "CANCELLED",
        NOW - 9 * DAY,
        cancellation_reason=CancellationReason.objects.get(code="DUPLICATE"),
    )
    still_open = backdate(make_job(), NOW - 2 * DAY)

    assert job_facts(no_fault).outcome == NO_FAULT
    assert job_facts(no_fault).to_fix is None
    assert job_facts(cancelled).outcome == CANCELLED
    assert job_facts(still_open).outcome == OPEN
    assert job_facts(still_open).to_book_in is None


@pytest.mark.django_db
def test_window_only_holds_the_departments_work(
    make_job: Callable[..., Job],
) -> None:
    """Another department's jobs and reports are left out."""
    ours = backdate(make_job(), NOW - 3 * DAY)
    backdate(make_job("STREETLIGHT", department="Parks"), NOW - 3 * DAY)

    current = window(ours.issue_type.department, NOW - 30 * DAY, NOW)

    assert [facts.job for facts in current.jobs] == [ours]
    assert [r.job for r in current.reports] == [ours]


@pytest.mark.django_db
def test_analytics_compares_with_the_period_before(
    make_job: Callable[..., Job], officer: Employee
) -> None:
    """Two reports this period against one before shows a 100% rise."""
    department = officer.department
    for days_ago in (3, 10):
        job = backdate(make_job(), NOW - days_ago * DAY)
        finish(job, officer, booked=job.created_at + DAY, closed=NOW - DAY)
    backdate(make_job(), NOW - 40 * DAY)
    backdate(make_job(), NOW - 100 * DAY)  # so the period before is all covered

    figures = analytics(department, "30", NOW)

    received = figures["tiles"][0]
    assert (received.value, received.change, received.good) == (
        "2",
        "↑ 100% on the period before",
        True,
    )
    assert figures["tiles"][1].value == "1.0 days"
    assert figures["tiles"][3].value == "2"


@pytest.mark.django_db
def test_no_comparison_without_data_for_the_whole_period_before(
    make_job: Callable[..., Job], officer: Employee
) -> None:
    """With no data from before, there is nothing to compare with."""
    backdate(make_job(), NOW - 3 * DAY)
    backdate(make_job(), NOW - 40 * DAY)

    figures = analytics(officer.department, "30", NOW)

    assert not figures["compared"]
    assert all(tile.change == "" for tile in figures["tiles"])


@pytest.mark.django_db
def test_charts_break_down_each_bar(
    make_job: Callable[..., Job], officer: Employee
) -> None:
    """The weekly bars count reports by type, and outcomes list the reasons."""
    department = officer.department
    job = backdate(make_job(), NOW - 2 * DAY)
    duplicate = UserReport.objects.create(
        job=job,
        issue_type=job.issue_type,
        description="Same pothole",
        latitude=Decimal("51.5"),
        longitude=Decimal("-0.12"),
        triage=UserReport.Triage.ADDED_TO_JOB,
    )
    UserReport.objects.filter(pk=duplicate.pk).update(created_at=NOW - DAY)
    turned_away = UserReport.objects.create(
        issue_type=job.issue_type,
        description="Not ours",
        latitude=Decimal("51.5"),
        longitude=Decimal("-0.12"),
        triage=UserReport.Triage.REJECTED,
        rejection_reason=CancellationReason.objects.get(code="OUT_OF_SCOPE"),
    )
    UserReport.objects.filter(pk=turned_away.pk).update(created_at=NOW - DAY)

    figures = analytics(department, "30", NOW)

    week = figures["charts"]["volume"]["bars"][-1]
    assert week["count"] == 3
    assert week["duplicates"] == 1
    assert week["types"] == [["Pothole", 3]]
    outcomes = {bar["key"]: bar for bar in figures["charts"]["outcomes"]["bars"]}
    assert outcomes["turned_away"]["count"] == 1
    assert outcomes["turned_away"]["reasons"] == [["Outside our responsibility", 1]]
    assert outcomes["open"]["count"] == 1
    triage = {tile.label: tile.value for tile in figures["triage"]}
    assert triage["Added to an existing job"] == "1"


@pytest.mark.django_db
def test_page_shows_the_figures_for_the_chosen_period(
    manager_client: Client,
) -> None:
    """Managers see the page, with the charts' data for Chart.js."""
    response = manager_client.get(reverse("employees:analytics"), {"period": "30"})

    assert response.status_code == 200
    assert response.context["period"] == "30"
    assert b"chart.umd.min.js" in response.content
    script = response.content.split(b'id="analytics-data" type="application/json">')
    data = json.loads(script[1].split(b"</script>")[0])
    assert set(data) == {"volume", "speed", "outcomes"}


@pytest.mark.django_db
def test_unknown_period_falls_back_to_ninety_days(manager_client: Client) -> None:
    """A made-up period shows the default instead of an error."""
    response = manager_client.get(reverse("employees:analytics"), {"period": "7"})

    assert response.context["period"] == "90"


@pytest.mark.django_db
def test_officers_cannot_see_analytics(client: Client, officer: Employee) -> None:
    """Only managers can open the page."""
    client.force_login(officer.user)

    response = client.get(reverse("employees:analytics"))

    assert response.status_code == 403
