"""Tests for reporting a problem by chat."""

import json
from email.message import Message
from typing import Any
from urllib.error import HTTPError

import pytest
from django.core.cache import cache
from django.test import Client
from django.urls import reverse

from employees.organisation_models import Department, IssueType
from user_reports import chat, classify
from user_reports.models import UserReport

MESSAGE_URL = reverse("user_reports:chat_message")


@pytest.fixture
def pothole(db: None) -> IssueType:
    """Provide a problem type."""
    roads = Department.objects.create(name="Roads")
    return IssueType.objects.create(department=roads, code="POTHOLE", name="Pothole")


@pytest.fixture
def chat_on(settings: Any) -> None:
    """Turn the AI model on, as the chat needs one."""
    settings.TRIAGE_AI = "api"
    settings.TRIAGE_API_KEY = "test-key"
    cache.clear()


class FakeModel:
    """Stands in for the AI model, recording what it was sent."""

    def __init__(self, **answer: Any) -> None:
        """Answer with a sensible reply, changed by any fields given."""
        self.answer = {
            "reply": "Is it in the road or on the pavement?",
            "ready": False,
            "description": "Large pothole outside the Co-op on Mill Lane.",
            "issue_type": "POTHOLE",
            "location_text": "Mill Lane",
            **answer,
        }
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self,
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Record the request and answer like the hosted API."""
        self.calls.append(payload)
        return {"choices": [{"message": {"content": json.dumps(self.answer)}}]}


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch, chat_on: None) -> FakeModel:
    """Provide a fake model that answers every message."""
    fake = FakeModel()
    monkeypatch.setattr(classify, "post_json", fake)
    return fake


def start(client: Client) -> None:
    """Open the chat page, which starts a new chat."""
    assert client.get(reverse("user_reports:chat")).status_code == 200


def test_chat_sends_people_to_the_form_without_a_model(
    client: Client, db: None
) -> None:
    """With no AI set up, the chat isn't offered."""
    response = client.get(reverse("user_reports:chat"))

    assert response.status_code == 302
    assert response["Location"] == reverse("user_reports:new")
    assert b"Chat with us" not in client.get(reverse("user_reports:new")).content


def test_form_offers_the_chat_when_a_model_is_set_up(
    client: Client, chat_on: None, db: None
) -> None:
    """The report form links to the chat."""
    response = client.get(reverse("user_reports:new"))

    assert b"Chat with us" in response.content


def test_message_gets_a_reply_and_the_draft(
    client: Client, model: FakeModel, pothole: IssueType
) -> None:
    """The reply and draft come back as JSON; the model sees the chat so far."""
    start(client)

    response = client.post(MESSAGE_URL, {"message": "  big hole   outside the Co-op "})

    data = response.json()
    assert data["reply"] == "Is it in the road or on the pavement?"
    assert data["ready"] is False
    assert data["draft"]["issue_type"] == pothole.pk
    assert data["draft"]["issue_type_name"] == "Pothole"
    sent = model.calls[0]["messages"]
    assert sent[0]["role"] == "system"
    assert "POTHOLE: Pothole" in sent[0]["content"]
    assert sent[1] == {"role": "assistant", "content": chat.GREETING}
    assert sent[2] == {
        "role": "user",
        "content": "<message>big hole outside the Co-op</message>",
    }


def test_the_chat_builds_up_over_messages(
    client: Client, model: FakeModel, pothole: IssueType
) -> None:
    """Each message is sent with everything said before it."""
    start(client)
    client.post(MESSAGE_URL, {"message": "big hole outside the Co-op"})
    model.answer["ready"] = True

    data = client.post(MESSAGE_URL, {"message": "in the road"}).json()

    assert data["ready"] is True
    assert [m["role"] for m in model.calls[1]["messages"]] == [
        "system",
        "assistant",
        "user",
        "assistant",
        "user",
    ]


def test_unknown_problem_types_from_the_model_are_ignored(
    client: Client, monkeypatch: pytest.MonkeyPatch, chat_on: None, pothole: IssueType
) -> None:
    """A type the council doesn't have leaves the draft's type empty."""
    monkeypatch.setattr(classify, "post_json", FakeModel(issue_type="VOLCANO"))
    start(client)

    data = client.post(MESSAGE_URL, {"message": "there's lava"}).json()

    assert data["draft"]["issue_type"] is None


def test_long_chats_move_on_to_the_map(
    client: Client, model: FakeModel, pothole: IssueType
) -> None:
    """After enough messages the chat moves on, even if the model wants more."""
    start(client)
    for _ in range(chat.MAX_MESSAGES - 1):
        assert client.post(MESSAGE_URL, {"message": "hmm"}).json()["ready"] is False

    data = client.post(MESSAGE_URL, {"message": "hmm"}).json()

    assert data["ready"] is True


@pytest.mark.parametrize(
    ("message", "error", "status"),
    [("   ", "empty", 400), ("x" * (chat.MAX_MESSAGE_LENGTH + 1), "too_long", 400)],
)
def test_empty_and_overlong_messages_are_refused(
    client: Client,
    model: FakeModel,
    pothole: IssueType,
    message: str,
    error: str,
    status: int,
) -> None:
    """Nothing is sent to the model."""
    start(client)

    response = client.post(MESSAGE_URL, {"message": message})

    assert (response.status_code, response.json()["error"]) == (status, error)
    assert not model.calls


def test_messages_need_a_chat_started(client: Client, model: FakeModel) -> None:
    """A message with no chat page open is refused."""
    response = client.post(MESSAGE_URL, {"message": "hello"})

    assert response.status_code == 409


def test_messages_are_rate_limited(
    client: Client, model: FakeModel, settings: Any, pothole: IssueType
) -> None:
    """Too many messages from one address in an hour are refused."""
    settings.CHAT_MESSAGES_PER_HOUR = 2
    start(client)
    client.post(MESSAGE_URL, {"message": "one"})
    client.post(MESSAGE_URL, {"message": "two"})

    response = client.post(MESSAGE_URL, {"message": "three"})

    assert response.status_code == 429
    assert len(model.calls) == 2


def test_when_the_model_is_down_the_form_keeps_their_words(
    client: Client, monkeypatch: pytest.MonkeyPatch, chat_on: None, pothole: IssueType
) -> None:
    """The chat hands over to the form with the description filled in."""

    def down(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise OSError("no route to host")

    monkeypatch.setattr(classify, "post_json", down)
    start(client)

    response = client.post(MESSAGE_URL, {"message": "big hole outside the Co-op"})

    assert response.status_code == 503
    form_url = response.json()["form_url"]
    form = client.get(form_url).context["form"]
    assert form.initial["description"] == "big hole outside the Co-op"


def test_summary_saves_a_chat_report_and_clears_the_chat(
    client: Client, model: FakeModel, pothole: IssueType
) -> None:
    """The summary card saves the report through the ordinary form."""
    start(client)
    client.post(MESSAGE_URL, {"message": "big hole outside the Co-op"})

    response = client.post(
        reverse("user_reports:chat_send"),
        {
            "issue_type": pothole.pk,
            "description": "Large pothole outside the Co-op on Mill Lane.",
            "location_text": "Mill Lane",
            "latitude": "52.4800",
            "longitude": "-1.9000",
            "location_source": "PIN",
            "email": "resident@example.com",
            "wants_updates": "on",
        },
    )

    assert response.status_code == 302
    assert response["Location"] == reverse("user_reports:thanks")
    report = UserReport.objects.get()
    assert report.channel == UserReport.Channel.AI_CHAT
    assert report.email == "resident@example.com"
    assert report.triage != UserReport.Triage.PENDING
    assert chat.GREETING not in str(client.session.get("report_chat"))
    # The model never saw the email address.
    assert "resident@example.com" not in json.dumps(model.calls)


def test_sending_the_summary_twice_makes_one_report(
    client: Client, model: FakeModel, pothole: IssueType
) -> None:
    """The chat's summary carries a one-time ID like the form."""
    page = client.get(reverse("user_reports:chat"))
    submission_id = str(page.context["submission_id"])
    assert f'value="{submission_id}"' in page.content.decode()
    data = {
        "issue_type": pothole.pk,
        "description": "Large pothole outside the Co-op on Mill Lane.",
        "latitude": "52.4800",
        "longitude": "-1.9000",
        "location_source": "PIN",
        "submission_id": submission_id,
    }

    for _ in range(2):
        response = client.post(reverse("user_reports:chat_send"), data)
        assert response["Location"] == reverse("user_reports:thanks")

    assert UserReport.objects.count() == 1


def test_summary_with_problems_goes_to_the_form(
    client: Client, model: FakeModel, pothole: IssueType
) -> None:
    """Anything missing is shown on the ordinary form, with what they gave kept."""
    start(client)

    response = client.post(
        reverse("user_reports:chat_send"),
        {"description": "Large pothole outside the Co-op.", "location_source": "PIN"},
    )

    assert response.status_code == 200
    assert response.templates[0].name == "user_reports/new.html"
    assert "latitude" in response.context["form"].errors
    assert not UserReport.objects.exists()


@pytest.mark.parametrize(("busy_times", "status"), [(1, 200), (2, 503)])
def test_a_busy_model_is_tried_once_more(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    chat_on: None,
    pothole: IssueType,
    busy_times: int,
    status: int,
) -> None:
    """A brief 503 from the model gets one retry before giving up."""
    fake = FakeModel()
    calls = 0

    def busy_then_fine(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        if calls <= busy_times:
            raise HTTPError(
                "https://model", 503, "Service Unavailable", Message(), None
            )
        return fake(*args, **kwargs)

    monkeypatch.setattr(classify, "post_json", busy_then_fine)
    start(client)

    response = client.post(MESSAGE_URL, {"message": "big hole"})

    assert response.status_code == status
    assert calls == 2


@pytest.mark.parametrize("backend", ["api", "ollama"])
def test_ask_for_json_uses_the_configured_model(
    settings: Any, monkeypatch: pytest.MonkeyPatch, backend: str
) -> None:
    """Hosted and local models get the conversation and the JSON shape."""
    settings.TRIAGE_AI = backend
    settings.TRIAGE_API_KEY = "test-key"
    seen: dict[str, Any] = {}

    def fake(url: str, payload: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        seen.update(url=url, payload=payload, timeout=kwargs.get("timeout"))
        content = json.dumps({"ok": True})
        if backend == "api":
            return {"choices": [{"message": {"content": content}}]}
        return {"message": {"content": content}}

    monkeypatch.setattr(classify, "post_json", fake)

    answer = classify.ask_for_json(
        "be helpful", [("user", "hi")], {"type": "object"}, name="t", timeout=5
    )

    assert answer == {"ok": True}
    assert seen["timeout"] == 5
    assert seen["payload"]["messages"][-1] == {"role": "user", "content": "hi"}
    if backend == "api":
        assert seen["url"].endswith("/chat/completions")
        assert seen["payload"]["response_format"]["json_schema"]["name"] == "t"
    else:
        assert seen["url"].endswith("/api/chat")
        assert seen["payload"]["format"] == {"type": "object"}


def test_ask_for_json_needs_a_model(settings: Any) -> None:
    """With no model set up it says so, rather than calling anything."""
    settings.TRIAGE_AI = ""

    with pytest.raises(ValueError, match="No AI model"):
        classify.ask_for_json("x", [], {}, name="t")
