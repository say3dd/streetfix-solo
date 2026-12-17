"""Tests for the manager's analytics page and the figures behind it."""

import json
from collections.abc import Callable
from datetime import date, datetime, timedelta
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
    Filters,
    analytics,
    buckets,
    change,
    custom_buckets,
    describe,
    job_facts,
    preset_days,
    window,
)
from employees.dispatch import assign_work
from employees.forms import AnalyticsFilterForm
from employees.job_models import (
    CancellationReason,
    Job,
    JobStatus,
    JobStatusChange,
    Priority,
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
        None,  # more reports is neither good nor bad news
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


def test_custom_ranges_use_days_weeks_or_months() -> None:
    """A fortnight is days, two months is weeks, a year is months."""
    days, name = custom_buckets(date(2026, 11, 1), date(2026, 11, 14))
    assert (len(days), name, days[0].label) == (14, "day", "1 Nov")

    weeks, name = custom_buckets(date(2026, 9, 1), date(2026, 10, 31))
    assert name == "week"
    assert weeks[-1].end - weeks[-1].start < 7 * DAY  # the last week is cut short
    assert all(a.end == b.start for a, b in zip(weeks, weeks[1:], strict=False))

    months, name = custom_buckets(date(2025, 12, 15), date(2026, 11, 30))
    assert name == "month"
    assert [months[0].label, months[-1].label] == ["Dec 2025", "Nov 2026"]
    assert months[0].start.day == 15  # the first month starts on the first day


@pytest.mark.django_db
def test_filters_narrow_jobs_and_reports(
    make_job: Callable[..., Job], officer: Employee, manager: Employee
) -> None:
    """Type, priority and case officer each narrow the figures."""
    pothole = backdate(make_job(), NOW - 3 * DAY)
    drain = backdate(make_job("BLOCKED_DRAIN"), NOW - 3 * DAY)
    drain.priority = Priority.objects.get(code="HIGH")
    drain.save(update_fields=("priority",))
    move(drain, "TRIAGED", NOW - 3 * DAY)
    assign_work(drain, officer, case_officer=True, dispatcher=manager)
    department = officer.department

    def jobs(filters: Filters) -> list[Job]:
        return [f.job for f in window(department, NOW - 30 * DAY, NOW, filters).jobs]

    assert jobs(Filters(issue_type=pothole.issue_type)) == [pothole]
    assert jobs(Filters(priority=drain.priority)) == [drain]
    assert jobs(Filters(officer=officer)) == [drain]
    reports = window(department, NOW - 30 * DAY, NOW, Filters(officer=officer)).reports
    assert [r.job for r in reports] == [drain]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("start", "end", "field", "message"),
    [
        ("2026-10-10", "2026-10-01", "end", "on or after the start date"),
        ("2026-10-01", "", "end", "Pick both dates, or neither."),
        ("2020-01-01", "2026-10-01", "end", "three years or less"),
        ("2099-01-01", "2099-02-01", "start", "isn't in the future"),
    ],
)
def test_filter_form_checks_the_dates(
    officer: Employee, start: str, end: str, field: str, message: str
) -> None:
    """Back-to-front, half-filled, very long and future ranges are refused."""
    form = AnalyticsFilterForm(
        {"start": start, "end": end}, department=officer.department
    )

    assert not form.is_valid()
    assert message in " ".join(str(error) for error in form.errors[field])
    assert form.dates() is None


@pytest.mark.django_db
def test_page_uses_the_chosen_dates_and_keeps_filters_on_presets(
    manager_client: Client, make_job: Callable[..., Job]
) -> None:
    """Custom dates replace the preset; preset links keep the other filters."""
    job = make_job()
    url = reverse("employees:analytics")

    response = manager_client.get(
        url,
        {
            "start": "2026-11-01",
            "end": "2026-11-14",
            "issue_type": str(job.issue_type.pk),
        },
    )

    assert response.context["period_label"] == "1 Nov 2026 to 14 Nov 2026"
    assert response.context["bucket_name"] == "day"
    assert response.context["period"] == ""
    preset = f"?issue_type={job.issue_type.pk}&amp;period=30".encode()
    assert preset in response.content
    assert b">Clear</a>" in response.content


def test_preset_days_match_the_bars_and_stop_today() -> None:
    """Weeks run back from today; the 12 months start on the 1st."""
    assert preset_days("30", NOW) == (date(2026, 10, 30), date(2026, 12, 3))
    assert preset_days("90", NOW) == (date(2026, 9, 4), date(2026, 12, 3))
    assert preset_days("365", NOW) == (date(2026, 1, 1), date(2026, 12, 3))
    assert preset_days("7", NOW) == preset_days("90", NOW)


@pytest.mark.django_db
def test_presets_fill_the_date_boxes(manager_client: Client) -> None:
    """Picking a preset shows its dates, without counting as a filter."""
    response = manager_client.get(reverse("employees:analytics"), {"period": "30"})

    first, last = preset_days("30")
    form = response.context["form"]
    assert (form["start"].value(), form["end"].value()) == (
        first.isoformat(),
        last.isoformat(),
    )
    assert response.context["period"] == "30"
    assert b">Clear</a>" not in response.content


@pytest.mark.django_db
def test_unchanged_preset_dates_keep_the_preset(
    manager_client: Client, make_job: Callable[..., Job]
) -> None:
    """Applying a filter with the preset's dates still in the boxes keeps it."""
    job = make_job()
    first, last = preset_days("30")

    response = manager_client.get(
        reverse("employees:analytics"),
        {
            "period": "30",
            "start": first.isoformat(),
            "end": last.isoformat(),
            "issue_type": str(job.issue_type.pk),
        },
    )

    assert response.context["period"] == "30"
    assert response.context["period_label"] == "Last 30 days"
