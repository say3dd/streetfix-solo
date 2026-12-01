"""Tests for the AI check of before and after photos."""

import json
from types import SimpleNamespace
from typing import Any
from unittest import mock

import anthropic
import pytest
from django.test import Client
from django.test.utils import override_settings
from django.urls import reverse

from employees import field_work, photo_check
from employees.organisation_models import Employee
from employees.work_models import WorkItem, WorkItemPhoto, WorkItemReport

from .test_field_work import photo, started

pytestmark = pytest.mark.django_db


def reply(verdict: str, reason: str, stop_reason: str = "end_turn") -> Any:
    """Return a fake API response holding the JSON answer."""
    text = SimpleNamespace(
        type="text", text=json.dumps({"verdict": verdict, "reason": reason})
    )
    return SimpleNamespace(stop_reason=stop_reason, content=[text])


def with_after_photo(job: WorkItem, officer: Employee) -> WorkItemReport:
    """Start work and add an after photo."""
    report = started(job, officer)
    field_work.add_photo(
        report, photo("after.jpg"), tag=WorkItemPhoto.Tag.AFTER, employee=officer
    )
    report.outcome = WorkItemReport.Outcome.FIXED
    report.work_done = "Filled with hot asphalt"
    return report


@pytest.fixture
def client_mock() -> Any:
    """Replace the Anthropic client with a mock."""
    with mock.patch("anthropic.Anthropic") as anthropic_class:
        yield anthropic_class.return_value.beta.messages.create


@override_settings(PHOTO_CHECK=True)
def test_verdict_is_saved(client_mock: Any, job: WorkItem, officer: Employee) -> None:
    """The verdict and reason are saved on the report."""
    report = with_after_photo(job, officer)
    client_mock.return_value = reply("done", "The pothole is filled in.")

    assert photo_check.check_photos(report)

    report.refresh_from_db()
    assert report.photo_check == WorkItemReport.PhotoCheck.DONE
    assert report.photo_check_reason == "The pothole is filled in."


@override_settings(PHOTO_CHECK=True)
def test_photos_go_before_then_after(
    client_mock: Any, job: WorkItem, officer: Employee
) -> None:
    """Both photos are sent, before first, with the officer's answers."""
    report = with_after_photo(job, officer)
    client_mock.return_value = reply("not_done", "The hole is still there.")

    photo_check.check_photos(report)

    content = client_mock.call_args.kwargs["messages"][0]["content"]
    assert [block["type"] for block in content] == ["image", "image", "text"]
    assert content[0]["source"]["data"] != ""
    assert "Filled with hot asphalt" in content[2]["text"]


@override_settings(PHOTO_CHECK=True)
def test_needs_an_after_photo(
    client_mock: Any, job: WorkItem, officer: Employee
) -> None:
    """With only a before photo there is nothing to compare."""
    report = started(job, officer)

    assert not photo_check.check_photos(report)

    client_mock.assert_not_called()


def test_off_without_a_key(client_mock: Any, job: WorkItem, officer: Employee) -> None:
    """The check doesn't run when it isn't switched on."""
    report = with_after_photo(job, officer)

    assert not photo_check.check_photos(report)

    client_mock.assert_not_called()


@override_settings(PHOTO_CHECK=True)
def test_api_error_leaves_no_verdict(
    client_mock: Any, job: WorkItem, officer: Employee
) -> None:
    """A failed call is logged and the report keeps no verdict."""
    report = with_after_photo(job, officer)
    client_mock.side_effect = anthropic.APIConnectionError(request=mock.Mock())

    assert not photo_check.check_photos(report)

    report.refresh_from_db()
    assert report.photo_check == ""


@override_settings(PHOTO_CHECK=True)
def test_refusal_leaves_no_verdict(
    client_mock: Any, job: WorkItem, officer: Employee
) -> None:
    """A response that stops early isn't read as a verdict."""
    report = with_after_photo(job, officer)
    client_mock.return_value = reply("done", "", stop_reason="refusal")

    assert not photo_check.check_photos(report)


def test_manager_sees_the_verdict(
    client: Client, manager: Employee, job: WorkItem, officer: Employee
) -> None:
    """The verdict shows on the manager's job page."""
    report = with_after_photo(job, officer)
    field_work.submit_report(report, officer)
    report.photo_check = WorkItemReport.PhotoCheck.NOT_DONE
    report.photo_check_reason = "The hole is still there."
    report.save()
    client.force_login(manager.user)

    page = client.get(reverse("employees:dispatch_detail", args=[job.pk]))

    assert b"AI photo check" in page.content
    assert b"Doesn&#x27;t look done" in page.content
    assert b"The hole is still there." in page.content
