"""Tests for filtering and sorting the dispatch list."""

from collections.abc import Callable
from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from employees.job_models import Job, JobStatus, Priority
from employees.organisation_models import Employee


@pytest.fixture
def jobs(make_job: Callable[..., Job]) -> dict[str, Job]:
    """Provide triaged Roads jobs of different types, priorities and ages."""
    triaged = JobStatus.objects.get(code="TRIAGED")
    now = timezone.now()

    def make(name: str, code: str, priority: str, days: int) -> Job:
        job = make_job(code)
        job.priority = Priority.objects.get(code=priority)
        job.save()
        job.transition_to(triaged)
        Job.objects.filter(pk=job.pk).update(created_at=now - timedelta(days=days))
        return job

    return {
        "old_pothole": make("old_pothole", "POTHOLE", "NORMAL", 9),
        "high_light": make("high_light", "STREET_LIGHT", "HIGH", 2),
        "new_pothole": make("new_pothole", "POTHOLE", "LOW", 1),
    }


def listed(client: Client, **query: str) -> list[int]:
    """Return the job numbers on the dispatch list, in order."""
    response = client.get(reverse("employees:dispatch"), query)
    return [job.pk for job in response.context["stage_items"]]


def test_most_pressing_first_by_default(
    manager_client: Client, jobs: dict[str, Job]
) -> None:
    """With nothing chosen, the list is as before."""
    assert listed(manager_client) == [
        jobs["high_light"].pk,
        jobs["old_pothole"].pk,
        jobs["new_pothole"].pk,
    ]


@pytest.mark.parametrize(
    ("sort", "expected"),
    [
        ("oldest", ["old_pothole", "high_light", "new_pothole"]),
        ("newest", ["new_pothole", "high_light", "old_pothole"]),
        ("type", ["old_pothole", "new_pothole", "high_light"]),
    ],
)
def test_sorting(
    manager_client: Client, jobs: dict[str, Job], sort: str, expected: list[str]
) -> None:
    """Each sort orders the jobs as its name says."""
    assert listed(manager_client, sort=sort) == [jobs[name].pk for name in expected]


def test_filter_by_problem_type(manager_client: Client, jobs: dict[str, Job]) -> None:
    """Only jobs of the chosen type are listed."""
    pothole = jobs["old_pothole"].issue_type

    assert set(listed(manager_client, issue_type=str(pothole.pk))) == {
        jobs["old_pothole"].pk,
        jobs["new_pothole"].pk,
    }


def test_filters_combine(manager_client: Client, jobs: dict[str, Job]) -> None:
    """Problem type, priority and status narrow the list together."""
    pothole = jobs["old_pothole"].issue_type
    query = {
        "issue_type": str(pothole.pk),
        "priority": str(Priority.objects.get(code="LOW").pk),
        "status": str(JobStatus.objects.get(code="TRIAGED").pk),
    }

    assert listed(manager_client, **query) == [jobs["new_pothole"].pk]


def test_status_filter(
    manager_client: Client, jobs: dict[str, Job], manager: Employee
) -> None:
    """Filtering by status leaves out work at other stages."""
    assigned = JobStatus.objects.get(code="ASSIGNED")
    jobs["old_pothole"].transition_to(assigned)

    assert listed(manager_client, status=str(assigned.pk)) == [jobs["old_pothole"].pk]


def test_only_the_departments_types_are_offered(
    manager_client: Client, jobs: dict[str, Job], make_job: Callable[..., Job]
) -> None:
    """Other departments' problem types aren't in the list, and are ignored."""
    other = make_job("BIN", department="Waste").issue_type

    response = manager_client.get(
        reverse("employees:dispatch"), {"issue_type": str(other.pk)}
    )

    choices = [
        label
        for _, label in response.context["filter_form"]["issue_type"].field.choices
    ]
    assert "Bin" not in choices
    assert len(response.context["stage_items"]) == 3


def test_clear_link_only_when_filtered(
    manager_client: Client, jobs: dict[str, Job]
) -> None:
    """Clear appears once something is chosen, and no match says so."""
    plain = manager_client.get(reverse("employees:dispatch")).content.decode()
    critical = Priority.objects.get(code="CRITICAL")
    filtered = manager_client.get(
        reverse("employees:dispatch"), {"priority": str(critical.pk)}
    ).content.decode()

    assert ">Clear<" not in plain
    assert ">Clear<" in filtered
    assert "No jobs match" in filtered
