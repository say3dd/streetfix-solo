"""Tests for the health check and environment helpers."""

from unittest.mock import patch

import pytest
from django.db.utils import OperationalError
from django.test import Client
from django.urls import reverse

from config.env import env_bool, env_list


@pytest.mark.django_db
def test_health_check_is_public_and_reports_ok(client: Client) -> None:
    """Monitors get a 200 without signing in when the database answers."""
    response = client.get(reverse("healthz"))

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}
    assert "no-cache" in response.headers["Cache-Control"]


@pytest.mark.django_db
def test_health_check_reports_a_broken_database(client: Client) -> None:
    """A database failure gives a 503 so the platform can restart or alert."""
    with patch("config.health.connection.cursor", side_effect=OperationalError):
        response = client.get(reverse("healthz"))

    assert response.status_code == 503
    assert response.json()["database"] == "unreachable"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("true", True), ("1", True), ("YES", True), ("false", False), ("0", False)],
)
def test_env_bool_reads_common_spellings(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: bool
) -> None:
    """True/false values can be written the usual ways."""
    monkeypatch.setenv("SOME_FLAG", raw)

    assert env_bool("SOME_FLAG", default=not expected) is expected


def test_env_bool_uses_the_default_when_unset_or_blank(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing or empty values fall back to the default."""
    monkeypatch.delenv("SOME_FLAG", raising=False)
    assert env_bool("SOME_FLAG", default=True) is True
    monkeypatch.setenv("SOME_FLAG", "  ")
    assert env_bool("SOME_FLAG", default=False) is False


def test_env_list_splits_and_trims(monkeypatch: pytest.MonkeyPatch) -> None:
    """Comma-separated hosts are split, trimmed and blanks dropped."""
    monkeypatch.setenv("HOSTS", " localhost, 127.0.0.1 ,,")

    assert env_list("HOSTS") == ["localhost", "127.0.0.1"]
