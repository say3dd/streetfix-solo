"""Tests for the page showing one employee's open jobs and statistics."""

from collections.abc import Callable
from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from employees import approval
from employees.dispatch import assign_work
from employees.individual import (
    open_jobs,
    route_points,
    statistics,
    visit_outcomes,
    visits,
)
from employees.job_models import (
    Job,
    JobAssignment,
    JobStatus,
    JobStatusChange,
    Priority,
    VisitReport,
)
from employees.organisation_models import Employee

DAY = timedelta(days=1)


def page_url(employee: Employee) -> str:
    """Return the address of an employee's page."""
    return reverse("employees:employee", args=[employee.pk])


def set_job(job: Job, status: str, priority: str = "NORMAL") -> None:
    """Put a job straight to a status and priority."""
    Job.objects.filter(pk=job.pk).update(
        status=JobStatus.objects.get(code=status),
        priority=Priority.objects.get(code=priority),
    )
    job.refresh_from_db()


@pytest.fixture
def given_job(make_job: Callable[..., Job], officer: Employee) -> Callable[..., Job]:
    """Provide a factory for jobs the officer is on."""

    def make(
        status: str = "ASSIGNED", priority: str = "NORMAL", case_officer: bool = True
    ) -> Job:
        job = make_job()
        set_job(job, status, priority)
        JobAssignment.assign(job, officer, case_officer=case_officer)
        return job

    return make


@pytest.fixture
def closed_job(given_job: Callable[..., Job], officer: Employee) -> Callable[..., Job]:
    """Provide a factory for jobs the officer visited and a manager closed.

    The visit is ``took`` after they were given the job, and the job was
    closed a day after that, ``ago`` before now.
    """

    def make(
        ago: timedelta = DAY, took: timedelta = 2 * DAY, outcome: str = "FIXED"
    ) -> Job:
        job = given_job("CLOSED")
        ended = timezone.now() - ago
        visited = ended - DAY
        Job.objects.filter(pk=job.pk).update(ended_at=ended)
        job.assignments.update(assigned_at=visited - took)
        VisitReport.objects.create(
            job=job,
            employee=officer,
            arrived_at=visited - timedelta(minutes=75),
            submitted_at=visited,
            outcome=outcome,
        )
        return job

    return make


def values(employee: Employee, period: str = "30") -> dict[str, str]:
    """Return each headline figure by its label."""
    return {tile.label: tile.value for tile in statistics(employee, period)}


def test_open_jobs_are_in_the_order_on_the_officers_phone(
    given_job: Callable[..., Job], officer: Employee
) -> None:
    """The job they're on comes first, then the most pressing."""
    normal = given_job()
    critical = given_job(priority="CRITICAL")
    current = given_job("IN_PROGRESS", priority="LOW")

    jobs = open_jobs(officer)

    assert jobs.route == [current, critical, normal]
    assert jobs.current == current


def test_paused_and_resolved_jobs_are_open_but_not_stops(
    given_job: Callable[..., Job], officer: Employee
) -> None:
    """Resolved work waits for the manager, so it isn't on the map either."""
    paused = given_job("ON_HOLD")
    resolved = given_job("RESOLVED")
    given_job("CLOSED")

    jobs = open_jobs(officer)
    points = route_points(jobs)

    assert jobs.route == []
    assert jobs.waiting == [paused, resolved]
    assert jobs.total == 2
    assert points["stops"] == []
    assert [p["name"] for p in points["waiting"]] == [f"#{paused.pk} Pothole"]


def test_a_job_they_were_taken_off_is_not_theirs(
    given_job: Callable[..., Job], officer: Employee
) -> None:
    """Only current assignments count."""
    given_job().assignments.get().release()

    assert open_jobs(officer).total == 0


def test_the_route_starts_where_they_are(
    given_job: Callable[..., Job], officer: Employee
) -> None:
    """Someone on a job isn't at the depot."""
    job = given_job()
    assert route_points(open_jobs(officer))["on_site"] is False

    set_job(job, "IN_PROGRESS")

    assert route_points(open_jobs(officer))["on_site"] is True


def test_statistics_count_work_finished_in_the_period(
    closed_job: Callable[..., Job], officer: Employee
) -> None:
    """Older work only counts in a longer period."""
    closed_job(ago=2 * DAY, took=2 * DAY)
    closed_job(ago=3 * DAY, took=4 * DAY)
    closed_job(ago=60 * DAY, took=9 * DAY)

    assert values(officer)["Jobs closed"] == "2"
    assert values(officer, "90")["Jobs closed"] == "3"


def test_no_period_counts_all_their_work(
    closed_job: Callable[..., Job], officer: Employee
) -> None:
    """There's nothing before it to compare with."""
    closed_job(ago=2 * DAY)
    closed_job(ago=900 * DAY, outcome="NO_ACCESS")

    assert values(officer, "")["Jobs closed"] == "2"
    assert statistics(officer, "")[0].change == ""
    assert sum(outcome.count for outcome in visit_outcomes(officer, "")) == 2


def test_picking_the_period_again_clears_it(
    officer: Employee, manager_client: Client
) -> None:
    """No period is picked at first, and the picked one links back to none."""
    url = page_url(officer)
    first = manager_client.get(url).content.decode()
    picked = manager_client.get(url, {"period": "30"}).content.decode()

    assert first.count("?period=") == 3
    assert picked.count("?period=") == 2
    assert f'href="{url}#statistics"' in picked


def test_time_to_finish_leaves_out_the_wait_for_approval(
    closed_job: Callable[..., Job], officer: Employee
) -> None:
    """It runs from being given the job to the last visit."""
    closed_job(took=2 * DAY)
    closed_job(took=4 * DAY)

    assert values(officer)["Median time to finish a job"] == "3.0 days"


def test_only_the_case_officer_gets_the_closed_job(
    closed_job: Callable[..., Job],
    officer: Employee,
    make_employee: Callable[..., Employee],
) -> None:
    """Support, and anyone replaced before the end, don't count it."""
    support, replaced = make_employee("tom"), make_employee("sam")
    job = closed_job()
    JobAssignment.objects.create(job=job, employee=support)
    long_ago = timezone.now() - 9 * DAY
    JobAssignment.objects.create(
        job=job,
        employee=replaced,
        is_case_officer=True,
        assigned_at=long_ago,
        unassigned_at=long_ago + DAY,
    )

    assert values(officer)["Jobs closed"] == "1"
    assert values(support)["Jobs closed"] == "0"
    assert values(replaced)["Jobs closed"] == "0"


def test_visits_that_fixed_the_problem(
    closed_job: Callable[..., Job], officer: Employee
) -> None:
    """The share of visits that ended fixed, and how the rest ended."""
    for outcome in ("FIXED", "FIXED", "FIXED", "NO_ACCESS"):
        closed_job(outcome=outcome)

    assert values(officer)["Visits that fixed the problem"] == "75%"
    assert [(o.label, o.count, o.percent) for o in visit_outcomes(officer, "30")] == [
        ("Fixed", 3, 75),
        ("Could not access site", 1, 25),
    ]


def test_work_sent_back_counts_for_whoever_did_it(
    given_job: Callable[..., Job],
    officer: Employee,
    manager: Employee,
) -> None:
    """A later case officer doesn't inherit it."""
    job = given_job("RESOLVED")
    VisitReport.objects.create(
        job=job, employee=officer, submitted_at=timezone.now(), outcome="FIXED"
    )
    approval.send_back(job, manager, note="The edges are still loose.")
    assign_work(job, manager, case_officer=True, dispatcher=manager)

    assert values(officer)["Work sent back"] == "1"
    assert values(manager)["Work sent back"] == "0"

    JobStatusChange.objects.update(changed_at=timezone.now() - 40 * DAY)
    assert values(officer)["Work sent back"] == "0"


def test_no_comparison_without_a_full_period_before(
    closed_job: Callable[..., Job], officer: Employee
) -> None:
    """A new starter's first weeks shouldn't look like a big rise."""
    closed_job(ago=2 * DAY)
    closed_job(ago=3 * DAY)
    closed_job(ago=40 * DAY)
    assert statistics(officer, "30")[0].change == ""

    closed_job(ago=80 * DAY)

    tile = statistics(officer, "30")[0]
    assert (tile.change, tile.good) == ("↑ 100% on the period before", True)


def test_statistics_with_no_work(officer: Employee) -> None:
    """Nothing to divide by, so dashes rather than errors."""
    assert list(values(officer).values()) == ["0", "—", "—", "0"]
    assert visit_outcomes(officer, "30") == []


def test_draft_reports_are_not_visits_yet(
    given_job: Callable[..., Job], officer: Employee
) -> None:
    """A visit counts once it has been reported on."""
    VisitReport.objects.create(
        job=given_job(), employee=officer, arrived_at=timezone.now()
    )

    assert not visits(officer).exists()


def test_the_page_shows_jobs_statistics_and_visits(
    given_job: Callable[..., Job],
    closed_job: Callable[..., Job],
    officer: Employee,
    manager_client: Client,
) -> None:
    """Everything links to the job it is about."""
    support = given_job(case_officer=False)
    closed = closed_job()

    response = manager_client.get(page_url(officer), {"period": "30"})
    page = response.content.decode()

    assert response.context["period"] == "30"
    assert 'id="route-map"' in page
    assert "Support" in page
    assert "1h 15m" in page
    for job in (support, closed):
        assert reverse("employees:dispatch_detail", args=[job.pk]) in page


def test_the_page_works_for_someone_with_no_work(
    officer: Employee, manager_client: Client
) -> None:
    """Empty messages, no map, and an unknown period counts as none."""
    response = manager_client.get(page_url(officer), {"period": "nonsense"})
    page = response.content.decode()

    assert response.context["period"] == ""
    assert "Priya has no open jobs." in page
    assert "No visits reported yet." in page
    assert "leaflet" not in page


def test_the_overview_links_to_each_employee(
    officer: Employee, manager_client: Client
) -> None:
    """Names under Workforce today open the page."""
    page = manager_client.get(reverse("employees:dashboard")).content.decode()

    assert f'href="{page_url(officer)}"' in page


def test_only_managers_can_see_it(officer: Employee, officer_client: Client) -> None:
    """Officers can't open it, even for themselves."""
    assert officer_client.get(page_url(officer)).status_code == 403


def test_another_departments_employee_is_not_found(
    make_employee: Callable[..., Employee], manager_client: Client
) -> None:
    """Managers only see their own people."""
    other = make_employee("lee", "Parks")

    assert manager_client.get(page_url(other)).status_code == 404
