"""Triage reports that were saved but never triaged.

Reports are normally triaged the moment they are sent. This catches any
that weren't, for example reports from before automatic triage existed.
"""

from typing import Any

from django.core.management.base import BaseCommand

from user_reports.models import UserReport
from user_reports.triage import triage_report


class Command(BaseCommand):
    """Run automatic triage on every report still waiting for it."""

    help = "Triage user reports that haven't been triaged yet."

    def handle(self, *args: Any, **options: Any) -> None:
        """Triage each pending report, oldest first."""
        pending = UserReport.objects.filter(triage=UserReport.Triage.PENDING).order_by(
            "created_at"
        )
        count = 0
        for report in pending:
            triage_report(report)
            count += 1
        self.stdout.write(self.style.SUCCESS(f"Triaged {count} pending reports."))
