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
