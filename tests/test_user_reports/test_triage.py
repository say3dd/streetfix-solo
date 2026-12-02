"""Tests for automatic triage and the manager's "Needs a look" pages."""

import base64
import io
import json
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from django.urls import reverse
from PIL import Image

from employees.job_models import CancellationReason, Job, Priority, Urgency
from employees.organisation_models import Department, Employee, IssueType
from user_reports import classify
from user_reports.models import UserReport
from user_reports.triage import metres_between, triage_report

LAT, LNG = Decimal("52.478500"), Decimal("-1.911000")


@pytest.fixture
def roads(db: None) -> Department:
    """The department the manager fixture works in."""
    return Department.objects.get_or_create(name="Roads")[0]


@pytest.fixture
def pothole(roads: Department) -> IssueType:
    """A type with keywords and triage defaults."""
    return IssueType.objects.create(
        department=roads,
        name="Pothole",
        code="POTHOLE",
        keywords="pothole, crater",
        default_priority=Priority.objects.get(code="HIGH"),
        default_urgency=Urgency.objects.get(code="SOON"),
    )


@pytest.fixture
def drain(roads: Department) -> IssueType:
    """A second type in the same department."""
    return IssueType.objects.create(
        department=roads, name="Blocked drain", code="BLOCKED_DRAIN", keywords="drain"
    )


@pytest.fixture
def make_report(db: None) -> Callable[..., UserReport]:
    """Save a report as the form would, before triage."""

    def make(
        issue_type: IssueType | None,
        description: str = "Deep pothole in the left lane.",
        lat: Decimal = LAT,
        lng: Decimal = LNG,
    ) -> UserReport:
        return UserReport.objects.create(
            issue_type=issue_type,
            description=description,
            latitude=lat,
            longitude=lng,
        )

    return make


@pytest.fixture(params=["ollama", "api"])
def ollama(
    request: pytest.FixtureRequest, settings: Any, monkeypatch: pytest.MonkeyPatch
) -> list[dict[str, Any]]:
    """Turn the AI check on, with each provider, and answer with queued replies."""
    settings.TRIAGE_AI = request.param
    settings.TRIAGE_API_KEY = "test-key"
    replies: list[dict[str, Any]] = []

    def fake_post(
        url: str, payload: dict[str, Any], headers: dict[str, str] | None = None
    ) -> dict[str, Any]:
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        message = {"content": json.dumps(reply)}
        if request.param == "api":
            return {"choices": [{"message": message}]}
        return {"message": message}

    monkeypatch.setattr(classify, "post_json", fake_post)
    return replies


# --- Without the AI check -------------------------------------------------


def test_report_with_a_type_starts_a_triaged_job(
    make_report: Callable[..., UserReport], pothole: IssueType
) -> None:
    """The resident's type is used and the job is ready for dispatch."""
    report = triage_report(make_report(pothole))

    assert report.triage == UserReport.Triage.NEW_JOB
    assert report.triaged_at is not None
    job = report.job
    assert job is not None
    assert job.issue_type == pothole
    assert job.status.code == "TRIAGED"
    assert (job.priority.code, job.urgency.code) == ("HIGH", "SOON")
    assert "Triaged automatically" in job.status_history.get().notes


def test_type_without_defaults_starts_normal_and_routine(
    make_report: Callable[..., UserReport], drain: IssueType
) -> None:
    """Types with no rules use the everyday priority and urgency."""
    job = triage_report(make_report(drain)).job

    assert job is not None
    assert (job.priority.code, job.urgency.code) == ("NORMAL", "ROUTINE")


def test_nearby_report_of_the_same_type_joins_the_open_job(
    make_report: Callable[..., UserReport], pothole: IssueType
) -> None:
    """A second report 20 m away goes on the same job."""
    first = triage_report(make_report(pothole))
    second = triage_report(make_report(pothole, lat=LAT + Decimal("0.00018")))

    assert second.triage == UserReport.Triage.ADDED_TO_JOB
    assert second.job == first.job
    assert Job.objects.count() == 1


def test_distant_or_different_reports_start_their_own_jobs(
    make_report: Callable[..., UserReport], pothole: IssueType, drain: IssueType
) -> None:
    """Over 50 m away, or a different type, means a separate job."""
    triage_report(make_report(pothole))
    far = triage_report(make_report(pothole, lat=LAT + Decimal("0.001")))
    other = triage_report(make_report(drain, description="Drain blocked."))

    assert far.triage == other.triage == UserReport.Triage.NEW_JOB
    assert Job.objects.count() == 3


def test_closed_jobs_are_not_joined(
    make_report: Callable[..., UserReport], pothole: IssueType
) -> None:
    """A report of a fixed problem starts a new job."""
    first = triage_report(make_report(pothole))
    assert first.job is not None
    Job.objects.filter(pk=first.job.pk).update(
        status=first.job.status.__class__.objects.get(code="RESOLVED")
    )

    second = triage_report(make_report(pothole))

    assert second.job != first.job


def test_third_report_raises_the_priority_one_level(
    make_report: Callable[..., UserReport], pothole: IssueType
) -> None:
    """Widely reported problems move up the list, once."""
    job = triage_report(make_report(pothole)).job
    assert job is not None
    triage_report(make_report(pothole))
    job.refresh_from_db()
    assert job.priority.code == "HIGH"

    triage_report(make_report(pothole))
    job.refresh_from_db()
    assert job.priority.code == "CRITICAL"

    triage_report(make_report(pothole))
    job.refresh_from_db()
    assert job.priority.code == "CRITICAL"


def test_not_sure_is_placed_by_a_single_keyword_match(
    make_report: Callable[..., UserReport], pothole: IssueType, drain: IssueType
) -> None:
    """Keywords settle the type when only one type matches."""
    report = triage_report(make_report(None, "Huge crater by the bus stop."))

    assert report.triage == UserReport.Triage.NEW_JOB
    assert report.classified_by == UserReport.Classifier.KEYWORDS
    assert report.job is not None
    assert report.job.issue_type == pothole


@pytest.mark.parametrize(
    "description",
    ["Something smells awful on the pavement.", "Pothole next to a blocked drain."],
)
def test_not_sure_without_one_clear_match_needs_a_look(
    make_report: Callable[..., UserReport],
    pothole: IssueType,
    drain: IssueType,
    description: str,
) -> None:
    """No match, or several, waits for a person."""
    report = triage_report(make_report(None, description))

    assert report.triage == UserReport.Triage.NEEDS_REVIEW
    assert report.job is None


def test_keywords_never_override_the_residents_choice(
    make_report: Callable[..., UserReport], pothole: IssueType, drain: IssueType
) -> None:
    """Without the AI, a chosen type is kept even if keywords disagree."""
    report = triage_report(make_report(pothole, "Drain overflowing into a pothole."))

    assert report.job is not None
    assert report.job.issue_type == pothole


def test_distance_is_measured_in_metres() -> None:
    """One thousandth of a degree of latitude is about 111 m."""
    metres = metres_between(LAT, LNG, LAT + Decimal("0.001"), LNG)

    assert 110 < metres < 112


# --- With the AI check ------------------------------------------------------


def ai(code: str, confident: bool, reason: str = "Looks like it.") -> dict[str, Any]:
    """A model reply."""
    return {"issue_type": code, "confident": confident, "reason": reason}


def test_ai_agreeing_keeps_the_type(
    ollama: list[Any], make_report: Callable[..., UserReport], pothole: IssueType
) -> None:
    """Agreement goes straight to a job and is recorded."""
    ollama.append(ai("POTHOLE", True))

    report = triage_report(make_report(pothole))

    assert report.classified_by == UserReport.Classifier.AI
    assert report.suggested_issue_type == pothole
    assert report.classification_confident
    assert report.job is not None


def test_sure_ai_switches_the_type_and_department(
    ollama: list[Any],
    make_report: Callable[..., UserReport],
    pothole: IssueType,
) -> None:
    """A confident different answer sends it to the right department."""
    parks = Department.objects.create(name="Parks")
    tipping = IssueType.objects.create(
        department=parks, name="Fly-tipping", code="FLY_TIPPING"
    )
    ollama.append(ai("FLY_TIPPING", True, "A sofa dumped in the road."))

    report = triage_report(make_report(pothole, "Old sofa dumped in the road."))

    assert report.issue_type == pothole  # what the resident said is kept
    assert report.job is not None
    assert report.job.issue_type == tipping
    assert "said Fly-tipping (sure)" in report.job.status_history.get().notes


@pytest.mark.parametrize("reply", [ai("BLOCKED_DRAIN", False), ai("NONE", True)])
def test_unsure_or_no_match_needs_a_look(
    ollama: list[Any],
    make_report: Callable[..., UserReport],
    pothole: IssueType,
    drain: IssueType,
    reply: dict[str, Any],
) -> None:
    """Doubt is left for a person rather than guessed."""
    ollama.append(reply)

    report = triage_report(make_report(pothole))

    assert report.triage == UserReport.Triage.NEEDS_REVIEW
    assert report.job is None


def test_ai_placing_a_not_sure_report(
    ollama: list[Any], make_report: Callable[..., UserReport], drain: IssueType
) -> None:
    """A sure answer settles a report the resident wasn't sure about."""
    ollama.append(ai("BLOCKED_DRAIN", True))

    report = triage_report(make_report(None, "Water won't go away after rain."))

    assert report.job is not None
    assert report.job.issue_type == drain


@pytest.mark.parametrize(
    "reply", [OSError("connection refused"), ai("MADE_UP", True), {"wrong": 1}]
)
def test_unavailable_or_bad_ai_falls_back(
    ollama: list[Any],
    make_report: Callable[..., UserReport],
    pothole: IssueType,
    reply: Any,
) -> None:
    """A broken model never loses a report: the resident's choice is kept."""
    ollama.append(reply)

    report = triage_report(make_report(pothole))

    assert report.classified_by == UserReport.Classifier.NONE
    assert report.job is not None
    assert report.job.issue_type == pothole


def test_ai_sees_the_description_and_photos_but_not_contact_details(
    ollama: list[Any],
    make_report: Callable[..., UserReport],
    pothole: IssueType,
    monkeypatch: pytest.MonkeyPatch,
    settings: Any,
) -> None:
    """Only what describes the problem is sent, and answers are schema-limited."""
    sent: list[tuple[str, dict[str, Any], dict[str, str] | None]] = []
    fake = classify.post_json

    def record(
        url: str, payload: dict[str, Any], headers: dict[str, str] | None = None
    ) -> dict[str, Any]:
        sent.append((url, payload, headers))
        return fake(url, payload, headers)

    monkeypatch.setattr(classify, "post_json", record)
    ollama.append(ai("POTHOLE", True))
    report = make_report(pothole)
    report.name, report.email = "Sam Reid", "sam@example.com"
    report.save()
    jpeg = base64.b64decode(classify.shrink_photo(_tiny_png()))

    triage_report(report, [_tiny_png()])

    url, payload, headers = sent[0]
    text = json.dumps(payload)
    assert "Deep pothole" in text
    assert "Sam Reid" not in text
    assert "sam@example.com" not in text
    assert jpeg[:2] == b"\xff\xd8"
    if settings.TRIAGE_AI == "api":
        assert url.endswith("/chat/completions")
        assert headers == {"Authorization": "Bearer test-key"}
        parts = payload["messages"][1]["content"]
        assert parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        schema = payload["response_format"]["json_schema"]["schema"]
    else:
        assert url.endswith("/api/chat")
        assert payload["messages"][1]["images"]
        schema = payload["format"]
    assert schema["properties"]["issue_type"]["enum"] == ["POTHOLE", "NONE"]


def test_hosted_api_without_a_key_falls_back(
    settings: Any, make_report: Callable[..., UserReport], pothole: IssueType
) -> None:
    """A missing key is treated like an unreachable model, not an error page."""
    settings.TRIAGE_AI = "api"
    settings.TRIAGE_API_KEY = ""

    report = triage_report(make_report(pothole))

    assert report.classified_by == UserReport.Classifier.NONE
    assert report.job is not None


def _tiny_png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "grey").save(buffer, "PNG")
    return buffer.getvalue()


# --- The resident's form ----------------------------------------------------


def test_form_accepts_not_sure_and_triages_on_submit(
    client: Client, make_report: Callable[..., UserReport], pothole: IssueType
) -> None:
    """Leaving the type empty is allowed; triage runs when the report is sent."""
    response = client.post(
        reverse("user_reports:new"),
        {
            "issue_type": "",
            "description": "There is a big crater in the road here.",
            "latitude": "52.478500",
            "longitude": "-1.911000",
            "location_source": "PIN",
        },
    )

    assert response.status_code == 302
    report = UserReport.objects.get()
    assert report.issue_type is None
    assert report.job is not None
    assert report.job.issue_type == pothole
    thanks = client.get(response["Location"]).content.decode()
    assert "Problem type to be confirmed" in thanks
    assert "None" not in thanks


# --- Manager pages ------------------------------------------------------------


@pytest.fixture
def waiting(make_report: Callable[..., UserReport], pothole: IssueType) -> UserReport:
    """A Roads report left for a manager."""
    return triage_report(make_report(None, "Something smells awful here."))


def test_needs_a_look_lists_waiting_reports(
    manager_client: Client, waiting: UserReport
) -> None:
    """Managers see the reports triage couldn't place, with a count in the nav."""
    response = manager_client.get(reverse("employees:triage"))
    content = response.content.decode()

    assert response.status_code == 200
    assert waiting.reference in content
    assert "Needs a look" in content


def test_officers_cannot_open_needs_a_look(
    client: Client, make_employee: Callable[..., Employee], waiting: UserReport
) -> None:
    """Only managers triage."""
    client.force_login(make_employee("priya").user)

    response = client.get(reverse("employees:triage_detail", args=[waiting.pk]))

    assert response.status_code in (302, 403)


def test_manager_setting_the_type_sends_it_to_a_job(
    manager_client: Client, manager: Employee, waiting: UserReport, drain: IssueType
) -> None:
    """Picking the type places the report as automatic triage would."""
    response = manager_client.post(
        reverse("employees:triage_detail", args=[waiting.pk]),
        {"issue_type": drain.pk, "set_type": ""},
    )

    waiting.refresh_from_db()
    assert waiting.triage == UserReport.Triage.NEW_JOB
    assert waiting.reviewed_by == manager
    assert waiting.classified_by == UserReport.Classifier.STAFF
    assert waiting.job is not None
    assert waiting.job.issue_type == drain
    assert response["Location"] == reverse(
        "employees:dispatch_detail", args=[waiting.job.pk]
    )


def test_manager_can_reject_a_report(
    manager_client: Client, manager: Employee, waiting: UserReport
) -> None:
    """Rejecting records the reason and makes no job."""
    reason = CancellationReason.objects.get(code="OUT_OF_SCOPE")

    manager_client.post(
        reverse("employees:triage_detail", args=[waiting.pk]),
        {"reason": reason.pk, "reject": ""},
    )

    waiting.refresh_from_db()
    assert waiting.triage == UserReport.Triage.REJECTED
    assert waiting.rejection_reason == reason
    assert waiting.job is None
    assert not Job.objects.exists()


def test_other_departments_reports_are_hidden(
    manager_client: Client, make_report: Callable[..., UserReport]
) -> None:
    """A report for another department's type isn't shown to this manager."""
    parks = Department.objects.create(name="Parks")
    bench = IssueType.objects.create(department=parks, name="Bench", code="BENCH")
    report = make_report(bench)
    report.triage = UserReport.Triage.NEEDS_REVIEW
    report.save()

    response = manager_client.get(reverse("employees:triage_detail", args=[report.pk]))

    assert response.status_code == 404
