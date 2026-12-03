"""App configuration for residents' reports."""

from django.apps import AppConfig


class UserReportsConfig(AppConfig):
    name = "user_reports"
    verbose_name = "User reports"

    def ready(self) -> None:
        """Connect the update emails to job status changes."""
        from . import signals  # noqa: F401
