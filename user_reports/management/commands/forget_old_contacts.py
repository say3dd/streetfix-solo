"""Delete residents' contact details once their report is long closed."""

from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db.models import Q

from user_reports.models import UserReport
from user_reports.updates import is_expired


class Command(BaseCommand):
    """Clear names, emails and phone numbers on reports closed long ago."""

    help = (
        "Remove contact details from reports closed more than "
        "REPORT_RETENTION_DAYS ago. Their tracking links stop working too."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        """Forget contact details on expired reports."""
        with_contact = UserReport.objects.filter(
            ~Q(name="") | ~Q(email="") | ~Q(phone="")
        ).select_related("job__status")
        forgotten = 0
        for report in with_contact.iterator():
            if not is_expired(report):
                continue
            report.name = report.email = report.phone = ""
            report.wants_updates = False
            report.save(update_fields=("name", "email", "phone", "wants_updates"))
            report.update_emails.update(sent_to="")
            forgotten += 1
        days = settings.REPORT_RETENTION_DAYS
        self.stdout.write(
            f"Removed contact details from {forgotten} reports closed over "
            f"{days} days ago."
        )
