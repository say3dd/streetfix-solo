"""Tests for "Already reported near your pin" on the report form."""

from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from django.urls import reverse

from employees.job_models import Job, JobStatus
from employees.job_reports import how_placed
from user_reports import triage
from user_reports.forms import SAME_PROBLEM
from user_reports.models import UserReport

# About 0.0012 degrees of latitude is 133 m: too far to be joined automatically.
NEAR = Decimal("0.0012")
NEW_URL = reverse("user_reports:new")
NEARBY_URL = reverse("user_reports:nearby")


@pytest.fixture
def job(make_job: Callable[..., Job]) -> Job:
    """Provide an open pothole job."""
    job = make_job("POTHOLE")
    job.transition_to(JobStatus.objects.get(code="TRIAGED"))
    return job


def pin(job: Job, north: Decimal = NEAR) -> dict[str, str]:
    """Return a pin a little north of the job."""
    return {
        "latitude": f"{job.latitude + north:.6f}",
        "longitude": f"{job.longitude:.6f}",
    }


def same_problem(job: Job, **fields: Any) -> dict[str, Any]:
    """Return a form that picks the job and doesn't describe anything."""
    return {**pin(job), "location_source": "PIN", "same_as": job.pk, **fields}


def close(job: Job) -> None:
    """End the job."""
    Job.objects.filter(pk=job.pk).update(status=JobStatus.objects.get(code="CLOSED"))


def test_problems_near_the_pin_are_listed(client: Client, job: Job) -> None:
    """Anyone can see what's been reported nearby, without signing in."""
    response = client.post(NEARBY_URL, {**pin(job), "issue_type": job.issue_type_id})

    [problem] = response.json()["problems"]
    assert problem["id"] == job.pk
    assert problem["type"] == job.issue_type.name
    assert problem["metres"] == 133
    assert problem["booked"] is False


def test_the_list_never_says_what_residents_wrote(client: Client, job: Job) -> None:
    """Only the kind of problem, distance, date and progress are public."""
    UserReport.objects.create(
        job=job,
        description="Outside my house, ask for Sam.",
        latitude=job.latitude,
        longitude=job.longitude,
        name="Sam",
        email="sam@example.com",
    )

    response = client.post(NEARBY_URL, pin(job))

    [problem] = response.json()["problems"]
    assert set(problem) == {"id", "type", "metres", "since", "booked"}
    assert "sam" not in response.content.decode().lower()


def test_other_types_and_ended_jobs_are_left_out(
    client: Client, job: Job, make_job: Callable[..., Job]
) -> None:
    """A chosen type narrows the list; "Not sure" shows every type."""
    light = make_job("STREET_LIGHT")

    def listed(**fields: Any) -> set[int]:
        found = client.post(NEARBY_URL, {**pin(job), **fields}).json()["problems"]
        return {problem["id"] for problem in found}

    assert listed(issue_type=light.issue_type_id) == {light.pk}
    assert listed() == {job.pk, light.pk}
    close(job)
    assert listed() == {light.pk}


@pytest.mark.django_db
@pytest.mark.parametrize("latitude", ["", "north", "91", "NaN"])
def test_the_list_needs_a_real_pin(client: Client, latitude: str) -> None:
    """Without a proper pin there's nothing to look near."""
    response = client.post(NEARBY_URL, {"latitude": latitude, "longitude": "-1.9"})

    assert response.status_code == 400


def test_picking_a_problem_joins_its_job(
    client: Client, job: Job, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No description needed, and the type isn't checked again."""
    monkeypatch.setattr(triage, "classify", lambda *_: pytest.fail("checked the type"))

    response = client.post(NEW_URL, same_problem(job))

    assert response["Location"] == reverse("user_reports:thanks")
    report = UserReport.objects.get()
    assert report.job == job
    assert report.triage == UserReport.Triage.ADDED_TO_JOB
    assert report.issue_type == job.issue_type
    assert report.description == SAME_PROBLEM
    assert how_placed(report) == "Resident said it's the same problem"


def test_what_they_add_is_kept(client: Client, job: Job) -> None:
    """Even a few words are fine when they've picked a problem."""
    client.post(NEW_URL, same_problem(job, description="Deeper"))

    assert UserReport.objects.get().description == "Deeper"


def test_joining_raises_the_priority_like_any_other_report(
    client: Client, job: Job, settings: Any
) -> None:
    """Enough residents picking a problem moves it up."""
    before = job.priority.code

    for _ in range(settings.PRIORITY_BUMP_REPORTS):
        client.post(NEW_URL, same_problem(job))

    job.refresh_from_db()
    assert before == "NORMAL"
    assert job.priority.code == "HIGH"


def test_a_problem_far_from_the_pin_cannot_be_picked(client: Client, job: Job) -> None:
    """Moving the pin away after picking doesn't join a job across town."""
    data = {**same_problem(job), **pin(job, north=Decimal("0.01"))}

    response = client.post(NEW_URL, data)

    assert "too far" in response.content.decode()
    assert not UserReport.objects.exists()


def test_a_problem_that_has_ended_cannot_be_picked(client: Client, job: Job) -> None:
    """The form says so, rather than adding them to finished work."""
    close(job)

    response = client.post(NEW_URL, same_problem(job))

    assert "just been dealt with" in response.content.decode()
    assert not UserReport.objects.exists()


def test_a_job_that_ends_while_sending_starts_a_new_one(job: Job) -> None:
    """If the job ends at the last moment, the report is triaged as new."""
    report = UserReport.objects.create(
        issue_type=job.issue_type,
        description="Deep pothole in the left lane.",
        latitude=job.latitude,
        longitude=job.longitude,
    )
    close(job)

    triage.join_job(report, job)

    assert report.triage == UserReport.Triage.NEW_JOB
    assert report.job != job


def test_carrying_on_without_picking_still_checks_for_duplicates(
    client: Client, job: Job
) -> None:
    """Someone who misses the match is still joined to it within 50 m."""
    data = {
        **pin(job, north=Decimal("0.0002")),
        "location_source": "PIN",
        "issue_type": job.issue_type_id,
        "description": "Deep pothole in the left lane.",
    }

    client.post(NEW_URL, data)

    assert UserReport.objects.get().job == job
