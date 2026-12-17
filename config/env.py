"""Read settings from environment variables."""

import os


def env_bool(name: str, default: bool) -> bool:
    """Read a true/false environment variable such as ``DJANGO_HTTPS``."""
    value = os.environ.get(name)
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str) -> list[str]:
    """Read a required comma-separated environment variable."""
    return [item.strip() for item in os.environ[name].split(",") if item.strip()]


MAILPIT_PORT = 1025


def smtp_mailers() -> dict[str, dict[str, object]]:
    """Return Django's ``MAILERS`` for an SMTP server set by ``EMAIL_HOST``.

    Any email service with SMTP works (Brevo, Mailjet, Resend, Gmail with an
    app password...), as does Mailpit locally. With no ``EMAIL_HOST`` this
    returns ``{}``, and each settings file decides what to do instead.
    """
    host = os.environ.get("EMAIL_HOST", "").strip()
    if not host:
        return {}
    port = int(os.environ.get("EMAIL_PORT") or 587)
    options: dict[str, object] = {
        "host": host,
        "port": port,
        # Real services want TLS; Mailpit, on port 1025, has none.
        "use_tls": env_bool("EMAIL_USE_TLS", default=port != MAILPIT_PORT),
        "timeout": 10,
    }
    user = os.environ.get("EMAIL_HOST_USER", "").strip()
    if user:
        options["username"] = user
        options["password"] = os.environ.get("EMAIL_HOST_PASSWORD", "")
    return {
        "default": {
            "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
            "OPTIONS": options,
        }
    }
