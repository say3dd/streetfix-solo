"""Tests for the overview's map of open jobs."""

from collections.abc import Callable

import pytest
from django.test import Client
from django.urls import reverse

from employees.dispatch import assign_work
from employees.job_models import Job, JobStatus, Priority
from employees.organisation_models import Department, Employee
from employees.overview import job_pins, priority_key
from user_reports.models import UserReport

DASHBOARD = reverse("employees:dashboard")


@pytest.fixture
def open_job(make_job: Callable[..., Job]) -> Callable[..., Job]:
    """Provide a factory for jobs at a given status and priority."""

    def make(status: str = "TRIAGED", priority: str = "NORMAL") -> Job:
        job = make_job("POTHOLE")
        Job.objects.filter(pk=job.pk).update(
            status=JobStatus.objects.get(code=status),
            priority=Priority.objects.get(code=priority),
        )
        job.refresh_from_db()
        return job

    return make


def test_a_pin_says_what_and_where_the_job_is(
    open_job: Callable[..., Job], manager: Employee
) -> None:
    """Everything the popup shows comes with the pin."""
    job = open_job(priority="HIGH")
    UserReport.objects.create(
        job=job,
        description="Deep pothole in the left lane.",
        latitude=job.latitude,
        longitude=job.longitude,
    )

    [pin] = job_pins(manager.department)

    assert (pin["lat"], pin["lng"]) == (float(job.latitude), float(job.longitude))
    assert pin["name"] == f"#{job.pk} {job.issue_type.name}"
    assert pin["url"] == reverse("employees:dispatch_detail", args=[job.pk])
    assert pin["priority"] == "High"
    assert pin["reports"] == 1
    assert pin["unassigned"] is True


def test_a_job_with_a_case_officer_is_marked(
    open_job: Callable[..., Job], manager: Employee
) -> None:
    """Assigning someone changes how the pin looks."""
    assign_work(open_job(), manager, case_officer=True, dispatcher=manager)

    [pin] = job_pins(manager.department)

    assert pin["unassigned"] is False


def test_only_unfinished_work_is_on_the_map(
    open_job: Callable[..., Job], manager: Employee
) -> None:
    """Untriaged, finished and ended jobs have no pin."""
    shown = [open_job("TRIAGED"), open_job("ON_HOLD")]
    for status in ("SUBMITTED", "RESOLVED", "CLOSED", "CANCELLED"):
        open_job(status)

    urls = {pin["url"] for pin in job_pins(manager.department)}

    assert urls == {reverse("employees:dispatch_detail", args=[j.pk]) for j in shown}


def test_other_departments_jobs_are_left_out(open_job: Callable[..., Job]) -> None:
    """Managers see their own department's work, as on dispatch."""
    open_job()

    assert job_pins(Department.objects.create(name="Parks")) == []


def test_the_most_pressing_jobs_are_drawn_last(
    open_job: Callable[..., Job], manager: Employee
) -> None:
    """So they're on top where pins overlap; the key reads the other way."""
    for priority in ("NORMAL", "CRITICAL", "LOW"):
        open_job(priority=priority)

    pins = job_pins(manager.department)

    assert [pin["priority"] for pin in pins] == ["Low", "Normal", "Critical"]
    assert list(priority_key(pins)) == ["Critical", "Normal", "Low"]


def test_the_overview_shows_the_map(
    open_job: Callable[..., Job], manager_client: Client
) -> None:
    """The card counts the open jobs and those needing a case officer."""
    open_job()

    page = manager_client.get(DASHBOARD).content.decode()

    assert 'id="job-map"' in page
    assert "1 open job · 1 without a case officer" in page


def test_the_map_can_be_filtered_by_the_types_on_it(
    open_job: Callable[..., Job], manager_client: Client
) -> None:
    """Each problem type with an open job is offered once."""
    open_job()
    open_job()

    response = manager_client.get(DASHBOARD)

    assert response.context["pin_types"] == ["Pothole"]
    assert {pin["type"] for pin in response.context["pins"]} == {"Pothole"}
    assert '<option value="Pothole">Pothole</option>' in response.content.decode()


def test_the_overview_has_no_map_without_jobs(manager_client: Client) -> None:
    """An empty department gets a message instead of an empty map."""
    page = manager_client.get(DASHBOARD).content.decode()

    assert "No open jobs to show." in page
    assert "leaflet" not in page
