"""Tests for residents' update emails, tracking page and reference lookup."""

from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from employees.job_models import CancellationReason, Job, JobStatus
from employees.organisation_models import Department, Employee, IssueType
from user_reports import updates
from user_reports.models import UpdateEmail, UserReport
from user_reports.triage import reject, triage_report

LAT, LNG = Decimal("52.478500"), Decimal("-1.911000")
Stage = UpdateEmail.Stage


@pytest.fixture(autouse=True)
def fresh_cache() -> None:
    """Start each test with no rate-limit counts."""
    cache.clear()


@pytest.fixture
def pothole(db: None) -> IssueType:
    """A problem type to report."""
    roads = Department.objects.get_or_create(name="Roads")[0]
    return IssueType.objects.create(department=roads, name="Pothole", code="POTHOLE")


@pytest.fixture
def send_now(
    django_capture_on_commit_callbacks: Callable[..., Any],
) -> Callable[[Callable[[], Any]], Any]:
    """Run some work and send the emails it queues for after saving."""

    def run(work: Callable[[], Any]) -> Any:
        with django_capture_on_commit_callbacks(execute=True):
            return work()

    return run


@pytest.fixture
def report_in(
    pothole: IssueType, send_now: Callable[..., Any]
) -> Callable[..., UserReport]:
    """Save and triage a report, sending its first email."""

    def make(email: str = "sam@example.com", wants_updates: bool = True) -> UserReport:
        report = UserReport.objects.create(
            issue_type=pothole,
            description="Deep pothole in the left lane.",
            latitude=LAT,
            longitude=LNG,
            location_text="Outside 14 High Street",
            name="Sam Resident",
            email=email,
            phone="07700 900123",
            wants_updates=wants_updates,
        )
        result: UserReport = send_now(lambda: triage_report(report))
        return result

    return make


def move(job: Job, code: str, **kwargs: Any) -> None:
    """Change the job's status."""
    job.transition_to(JobStatus.objects.get(code=code), **kwargs)


# --- Emails -----------------------------------------------------------------


def test_new_report_gets_a_received_email_with_its_links(
    report_in: Callable[..., UserReport],
) -> None:
    """The first email confirms the report and links to tracking and stopping."""
    report = report_in()

    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert message.to == ["sam@example.com"]
    assert report.reference in message.subject
    assert updates.track_url(report) in message.body
    assert updates.stop_url(report) in message.body
    assert "Not you" in message.body
    html = message.alternatives[0]  # type: ignore[attr-defined]
    assert html[1] == "text/html"
    assert updates.track_url(report) in html[0]
    assert list(report.update_emails.values_list("stage", flat=True)) == [
        Stage.RECEIVED
    ]


def test_no_email_without_asking_for_updates(
    report_in: Callable[..., UserReport],
) -> None:
    """Leaving the box unticked means no emails."""
    report_in(wants_updates=False)
    assert mail.outbox == []


def test_each_step_is_emailed_once_and_only_forwards(
    report_in: Callable[..., UserReport], send_now: Callable[..., Any]
) -> None:
    """Booked in is sent once, moving back sends nothing, and done follows."""
    report = report_in()
    job = report.job
    assert job is not None

    send_now(lambda: move(job, "ASSIGNED"))
    send_now(lambda: move(job, "TRIAGED"))
    send_now(lambda: move(job, "ASSIGNED"))
    send_now(lambda: move(job, "IN_PROGRESS"))
    send_now(lambda: move(job, "CLOSED"))

    subjects = [message.subject for message in mail.outbox]
    assert subjects == [
        f"We've got your report {report.reference}",
        f"Your report {report.reference} is booked in",
        f"Your report {report.reference} has been fixed",
    ]
    assert "Not you" not in mail.outbox[-1].body


def test_everyone_on_a_job_hears_when_it_is_fixed(
    report_in: Callable[..., UserReport], send_now: Callable[..., Any]
) -> None:
    """A report merged into a job gets the same updates as the first one."""
    first = report_in("first@example.com")
    second = report_in("second@example.com")
    assert second.job == first.job
    assert first.job is not None
    job = first.job
    mail.outbox.clear()

    send_now(lambda: move(job, "CLOSED"))

    assert sorted(m.to[0] for m in mail.outbox) == [
        "first@example.com",
        "second@example.com",
    ]


def test_report_joining_a_booked_job_says_it_is_already_booked(
    report_in: Callable[..., UserReport], send_now: Callable[..., Any]
) -> None:
    """The first email skips straight to booked in, saying we already knew."""
    job = report_in("first@example.com").job
    assert job is not None
    send_now(lambda: move(job, "ASSIGNED"))
    mail.outbox.clear()

    report_in("late@example.com")

    assert len(mail.outbox) == 1
    assert "booked in" in mail.outbox[0].subject
    assert "We already knew about this problem" in mail.outbox[0].body


def test_rejected_report_is_told_why(
    report_in: Callable[..., UserReport],
    send_now: Callable[..., Any],
    make_employee: Callable[..., Employee],
    pothole: IssueType,
) -> None:
    """Turning a report away emails the reason."""
    report = UserReport.objects.create(
        issue_type=None,
        description="Something odd going on here.",
        latitude=LAT,
        longitude=LNG,
        email="sam@example.com",
        wants_updates=True,
    )
    send_now(lambda: triage_report(report))
    reason = CancellationReason.objects.get(code="OUT_OF_SCOPE")
    send_now(lambda: reject(report, reason, make_employee("maya")))

    assert [m.subject.split(" ")[-1] for m in mail.outbox] == [
        report.reference,
        "closed",
    ]
    assert "Outside our responsibility" in mail.outbox[-1].body


def test_cancelled_job_is_closed_without_a_fix(
    report_in: Callable[..., UserReport], send_now: Callable[..., Any]
) -> None:
    """A cancelled job emails the cancellation reason."""
    job = report_in().job
    assert job is not None
    reason = CancellationReason.objects.get(code="NO_LONGER_REQUIRED")
    send_now(lambda: move(job, "CANCELLED", cancellation_reason=reason))

    assert "has been closed" in mail.outbox[-1].subject
    assert "No longer required" in mail.outbox[-1].body


def test_email_failure_never_stops_the_status_change(
    report_in: Callable[..., UserReport],
    send_now: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The job still moves on, and the step can be sent next time."""
    report = report_in()
    job = report.job
    assert job is not None

    def broken(*args: Any, **kwargs: Any) -> int:
        raise OSError("mail server down")

    monkeypatch.setattr("django.core.mail.EmailMultiAlternatives.send", broken)
    send_now(lambda: move(job, "ASSIGNED"))

    job.refresh_from_db()
    assert job.status.code == "ASSIGNED"
    assert not report.update_emails.filter(stage=Stage.BOOKED).exists()


# --- Tracking page ------------------------------------------------------------


def test_tracking_page_shows_steps_but_no_personal_details(
    client: Client, report_in: Callable[..., UserReport], send_now: Callable[..., Any]
) -> None:
    """The link shows progress, never the resident's contact details."""
    report = report_in()
    assert report.job is not None
    job = report.job
    send_now(lambda: move(job, "ASSIGNED"))

    response = client.get(reverse("user_reports:track", args=[report.tracking_token]))

    assert response.status_code == 200
    page = response.content.decode()
    assert report.reference in page
    assert "Outside 14 High Street" in page
    assert "Booked in" in page
    for private in ("Sam Resident", "sam@example.com", "07700"):
        assert private not in page
    labels = [(step.label, step.done) for step in response.context["steps"]]
    assert labels == [("Received", True), ("Booked in", True), ("Fixed", False)]


def test_unknown_tracking_link_is_not_found(client: Client, db: None) -> None:
    """Guessing a link gets nothing."""
    response = client.get(reverse("user_reports:track", args=["not-a-real-token"]))
    assert response.status_code == 404


def test_tracking_link_stops_long_after_closing(
    client: Client,
    report_in: Callable[..., UserReport],
    send_now: Callable[..., Any],
    settings: Any,
) -> None:
    """Once the retention period has passed, the details are hidden."""
    report = report_in()
    job = report.job
    assert job is not None
    send_now(lambda: move(job, "CLOSED"))
    Job.objects.filter(pk=job.pk).update(
        ended_at=timezone.now() - timedelta(days=settings.REPORT_RETENTION_DAYS + 1)
    )

    response = client.get(reverse("user_reports:track", args=[report.tracking_token]))

    assert "no longer available" in response.content.decode()
    assert "Outside 14 High Street" not in response.content.decode()


# --- Reference lookup ---------------------------------------------------------


@pytest.mark.parametrize("contact", ["SAM@example.com", "07700900123", "07700 900 123"])
def test_lookup_by_reference_and_email_or_phone(
    client: Client, report_in: Callable[..., UserReport], contact: str
) -> None:
    """The reference plus the email or phone given opens the report."""
    report = report_in()
    response = client.post(
        reverse("user_reports:track_lookup"),
        {"reference": report.reference.lower(), "contact": contact},
    )
    assert response.status_code == 302
    assert response["Location"] == reverse(
        "user_reports:track", args=[report.tracking_token]
    )


def test_lookup_with_the_wrong_details_finds_nothing(
    client: Client, report_in: Callable[..., UserReport]
) -> None:
    """A reference alone, or someone else's email, isn't enough."""
    report = report_in()
    response = client.post(
        reverse("user_reports:track_lookup"),
        {"reference": report.reference, "contact": "someone@example.com"},
    )
    assert response.status_code == 200
    assert "find a report with those details" in response.content.decode()


def test_lookups_are_rate_limited(
    client: Client, report_in: Callable[..., UserReport], settings: Any
) -> None:
    """Too many tries in an hour are refused, so references can't be guessed."""
    report = report_in()
    data = {"reference": report.reference, "contact": "wrong@example.com"}
    for _ in range(settings.TRACK_LOOKUPS_PER_HOUR):
        client.post(reverse("user_reports:track_lookup"), data)

    data["contact"] = "sam@example.com"
    response = client.post(reverse("user_reports:track_lookup"), data)
    assert response.status_code == 429


# --- Stopping and correcting emails -------------------------------------------


def test_stop_link_needs_a_button_press_then_stops_emails(
    client: Client, report_in: Callable[..., UserReport], send_now: Callable[..., Any]
) -> None:
    """Opening the link changes nothing; pressing the button forgets the email."""
    report = report_in()
    url = reverse("user_reports:stop_updates", args=[report.tracking_token])

    client.get(url)
    report.refresh_from_db()
    assert report.email == "sam@example.com"

    client.post(url)
    report.refresh_from_db()
    assert report.email == ""
    assert report.update_emails.get().sent_to == ""

    mail.outbox.clear()
    job = report.job
    assert job is not None
    send_now(lambda: move(job, "ASSIGNED"))
    assert mail.outbox == []


def test_thanks_page_shows_the_email_and_tracking_link(
    client: Client, report_in: Callable[..., UserReport]
) -> None:
    """The resident can spot a typo and bookmark the link."""
    report = report_in()
    session = client.session
    session["last_user_report"] = report.reference
    session.save()

    page = client.get(reverse("user_reports:thanks")).content.decode()

    assert "sam@example.com" in page
    assert "Change it" in page
    assert reverse("user_reports:track", args=[report.tracking_token]) in page


def test_correcting_the_email_resends_to_the_new_address(
    client: Client, report_in: Callable[..., UserReport]
) -> None:
    """A fixed typo gets the latest update, a few times at most."""
    report = report_in("sam@exmaple.com")
    session = client.session
    session["last_user_report"] = report.reference
    session.save()
    mail.outbox.clear()

    client.post(reverse("user_reports:thanks"), {"email": "sam@example.com"})

    report.refresh_from_db()
    assert report.email == "sam@example.com"
    assert [m.to for m in mail.outbox] == [["sam@example.com"]]

    for n in range(5):
        client.post(reverse("user_reports:thanks"), {"email": f"x{n}@example.com"})
    report.refresh_from_db()
    assert report.email == "x1@example.com"


def test_one_email_can_only_send_a_few_reports_a_day(
    client: Client, report_in: Callable[..., UserReport], settings: Any
) -> None:
    """Stops someone flooding another person's inbox."""
    for _ in range(settings.REPORTS_PER_EMAIL_PER_DAY):
        report_in("target@example.com")

    response = client.post(
        reverse("user_reports:new"),
        {
            "description": "Another pothole here.",
            "latitude": "52.4785",
            "longitude": "-1.911",
            "location_source": "PIN",
            "email": "Target@example.com",
        },
    )

    assert response.status_code == 200
    assert "a lot of reports from this email" in response.content.decode()


# --- Forgetting contact details -----------------------------------------------


def test_contact_details_are_forgotten_long_after_closing(
    report_in: Callable[..., UserReport],
    send_now: Callable[..., Any],
    settings: Any,
) -> None:
    """Old closed reports lose their contact details; open ones keep them."""
    old = report_in("old@example.com")
    job = old.job
    assert job is not None
    send_now(lambda: move(job, "CLOSED"))
    Job.objects.filter(pk=job.pk).update(
        ended_at=timezone.now() - timedelta(days=settings.REPORT_RETENTION_DAYS + 1)
    )
    still_open = report_in("open@example.com")

    call_command("forget_old_contacts", stdout=None)

    old.refresh_from_db()
    still_open.refresh_from_db()
    assert (old.name, old.email, old.phone) == ("", "", "")
    assert set(old.update_emails.values_list("sent_to", flat=True)) == {""}
    assert still_open.email == "open@example.com"
