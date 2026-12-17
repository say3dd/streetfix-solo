"""Tests for choosing how emails are sent, from environment variables."""

import pytest

from config.env import smtp_mailers

EMAIL_VARIABLES = (
    "EMAIL_HOST",
    "EMAIL_PORT",
    "EMAIL_USE_TLS",
    "EMAIL_HOST_USER",
    "EMAIL_HOST_PASSWORD",
)


@pytest.fixture(autouse=True)
def no_email_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start each test with none of the email variables set."""
    for name in EMAIL_VARIABLES:
        monkeypatch.delenv(name, raising=False)


def test_no_host_means_no_mailer() -> None:
    """Without EMAIL_HOST each settings file picks its own fallback."""
    assert smtp_mailers() == {}


def test_a_hosted_service_uses_tls_and_its_login(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A real service: port 587 with TLS by default, and the SMTP login."""
    monkeypatch.setenv("EMAIL_HOST", "smtp.example.com")
    monkeypatch.setenv("EMAIL_HOST_USER", "apikey")
    monkeypatch.setenv("EMAIL_HOST_PASSWORD", "secret")

    mailer = smtp_mailers()["default"]

    assert mailer["BACKEND"] == "django.core.mail.backends.smtp.EmailBackend"
    assert mailer["OPTIONS"] == {
        "host": "smtp.example.com",
        "port": 587,
        "use_tls": True,
        "timeout": 10,
        "username": "apikey",
        "password": "secret",
    }


def test_mailpit_needs_no_login_or_tls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Locally, Mailpit takes plain SMTP on port 1025 with no login."""
    monkeypatch.setenv("EMAIL_HOST", "mailpit")
    monkeypatch.setenv("EMAIL_PORT", "1025")

    options = smtp_mailers()["default"]["OPTIONS"]

    assert options == {
        "host": "mailpit",
        "port": 1025,
        "use_tls": False,
        "timeout": 10,
    }
