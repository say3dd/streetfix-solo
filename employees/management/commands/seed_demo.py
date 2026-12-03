"""Fill an empty database with a small demo: a manager, two officers and jobs.

Run ``python manage.py seed_demo`` after ``migrate``. Every account signs in
with its email address and the demo password below, and every account's
email address is marked verified so allauth lets it sign in.
"""

from decimal import Decimal
from typing import Any

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction

from employees import demo_history, field_work
from employees.dispatch import assign_work
from employees.job_models import (
    Job,
    JobStatus,
    Priority,
    Urgency,
    VisitReport,
)
from employees.organisation_models import Department, Employee, IssueType
from user_reports.models import UserReport

User = get_user_model()

DEMO_PASSWORD = "testing"  # noqa: S105 - local demo accounts only
EMAIL_DOMAIN = "streetfix.test"

ISSUE_TYPES = (
    ("POTHOLE", "Pothole"),
    ("STREETLIGHT", "Street light fault"),
    ("FLY_TIPPING", "Fly-tipping"),
    ("BLOCKED_DRAIN", "Blocked drain"),
    ("DAMAGED_SIGN", "Damaged sign"),
)

# Automatic triage rules for each type: starting priority, urgency, keywords.
TRIAGE_RULES = {
    "POTHOLE": ("NORMAL", "SOON", "pothole, crater, hole in the road"),
    "STREETLIGHT": (
        "NORMAL",
        "SOON",
        "street light, streetlight, lamp post, light out, flickering",
    ),
    "FLY_TIPPING": (
        "NORMAL",
        "ROUTINE",
        "fly-tipping, fly tipping, dumped, mattress, rubbish, sofa, fridge",
    ),
    "BLOCKED_DRAIN": ("HIGH", "URGENT", "drain, gully, flooding, water pooling"),
    "DAMAGED_SIGN": ("NORMAL", "SOON", "sign, signpost, road sign"),
}


def apply_triage_rules() -> int:
    """Give the demo issue types their triage rules, where none are set yet."""
    count = 0
    for issue_type in IssueType.objects.filter(code__in=TRIAGE_RULES, keywords=""):
        priority, urgency, keywords = TRIAGE_RULES[issue_type.code]
        issue_type.default_priority = Priority.objects.get(code=priority)
        issue_type.default_urgency = Urgency.objects.get(code=urgency)
        issue_type.keywords = keywords
        issue_type.save(
            update_fields=("default_priority", "default_urgency", "keywords")
        )
        count += 1
    return count


def verify_all_emails() -> int:
    """Mark every user's email address verified, adding allauth rows if needed."""
    count = 0
    for user in User.objects.exclude(email=""):
        address, _ = EmailAddress.objects.get_or_create(
            user=user,
            email__iexact=user.email,
            defaults={"email": user.email, "primary": True},
        )
        if not address.verified:
            address.verified = True
            address.save(update_fields=("verified",))
        count += 1
    return count


class Command(BaseCommand):
    """Create demo staff and jobs at different stages of the workflow."""

    help = "Seed demo staff and jobs, and mark every account's email verified."

    def add_arguments(self, parser: CommandParser) -> None:
        """Allow a different password for the demo accounts."""
        parser.add_argument(
            "--password",
            default=DEMO_PASSWORD,
            help="Password for the demo accounts (default: the demo password).",
        )

    @transaction.atomic
    def handle(self, *args: Any, **options: Any) -> None:
        """Create the demo data, or only re-verify emails if it already exists."""
        if Employee.objects.exists():
            self.stdout.write("Employees already exist, so no demo data was added.")
        else:
            self._seed(options["password"])
        apply_triage_rules()
        self._history()
        call_command("triage_pending", stdout=self.stdout)
        verified = verify_all_emails()
        self.stdout.write(self.style.SUCCESS(f"Verified {verified} email addresses."))

    def _seed(self, password: str) -> None:
        roads = Department.objects.create(name="Highways")
        issue_types = {
            code: IssueType.objects.create(department=roads, code=code, name=name)
            for code, name in ISSUE_TYPES
        }

        manager = self._employee("maya", "Maya Patel", roads, password)
        manager.user.user_permissions.add(
            Permission.objects.get(codename="add_jobassignment")
        )
        priya = self._employee("priya", "Priya Shah", roads, password, manager)
        tom = self._employee("tom", "Tom Okafor", roads, password, manager)

        def job(
            code: str,
            lat: str,
            lng: str,
            description: str,
            *,
            priority: str = "NORMAL",
            urgency: str = "ROUTINE",
            triage: bool = True,
        ) -> Job:
            item = Job.objects.create(
                issue_type=issue_types[code],
                latitude=Decimal(lat),
                longitude=Decimal(lng),
                priority=Priority.objects.get(code=priority),
                urgency=Urgency.objects.get(code=urgency),
                status=JobStatus.objects.get(code="SUBMITTED"),
            )
            UserReport.objects.create(
                job=item,
                issue_type=item.issue_type,
                description=description,
                latitude=item.latitude,
                longitude=item.longitude,
                triage=UserReport.Triage.NEW_JOB,
                classified_by=UserReport.Classifier.STAFF,
                triaged_at=item.created_at,
            )
            if triage:
                item.transition_to(
                    JobStatus.objects.get(code="TRIAGED"),
                    changed_by=manager,
                    notes="Triaged for the demo",
                )
            return item

        # Not triaged yet: shows in the overview's job flow only.
        job(
            "POTHOLE",
            "52.4751",
            "-1.8980",
            "Deep pothole by the bus stop, cyclists swerving round it.",
            triage=False,
        )
        # Triaged but nobody on it yet: shows in Dispatch as needing an officer.
        job(
            "STREETLIGHT",
            "52.4836",
            "-1.8932",
            "Street light flickering on and off all night outside number 14.",
            priority="HIGH",
            urgency="URGENT",
        )
        # Priya's jobs for today, one with Tom as support.
        pothole = job(
            "POTHOLE",
            "52.4785",
            "-1.9110",
            "Large pothole in the left lane, about a foot across.",
            priority="HIGH",
            urgency="SOON",
        )
        assign_work(pothole, priya, case_officer=True, dispatcher=manager)
        assign_work(pothole, tom, case_officer=False, dispatcher=manager)
        tipping = job(
            "FLY_TIPPING",
            "52.4702",
            "-1.9065",
            "Mattress and bin bags dumped in the alley behind the shops.",
        )
        assign_work(tipping, priya, case_officer=True, dispatcher=manager)

        # Tom is on site at a blocked drain.
        drain = job(
            "BLOCKED_DRAIN",
            "52.4868",
            "-1.9001",
            "Drain blocked with leaves, water pooling across the pavement.",
            urgency="SOON",
        )
        assign_work(drain, tom, case_officer=True, dispatcher=manager)
        report = field_work.arrive(drain, tom)
        field_work.start_work(
            report, tom, no_photo_reason="Camera not working on my phone today."
        )

        # Tom finished a sign repair; it waits for the manager's approval.
        sign = job(
            "DAMAGED_SIGN",
            "52.4810",
            "-1.8885",
            "Road sign bent over after a lorry clipped it.",
        )
        assign_work(sign, tom, case_officer=True, dispatcher=manager)
        report = field_work.arrive(sign, tom)
        field_work.start_work(
            report, tom, no_photo_reason="Sign was already removed by the police."
        )
        report.outcome = VisitReport.Outcome.FIXED
        report.findings = "Sign post bent at the base, sign face intact."
        report.work_done = "Replaced the post and refitted the sign."
        report.materials = "1 x 3m sign post, fixings"
        report.save()
        field_work.submit_report(report, tom)

        # New reports from residents, triaged automatically after seeding
        # (``triage_pending``): the sofa starts a new job, the street light
        # joins the street light job 25 m away, and the leak has no clear
        # type, so it waits in a manager's "Needs a look" list.
        UserReport.objects.create(
            issue_type=issue_types["FLY_TIPPING"],
            description="Sofa and broken fridge left on the corner by the park gate.",
            latitude=Decimal("52.4763"),
            longitude=Decimal("-1.8921"),
            location_text="Corner of Park Road and Mill Lane",
            name="Sam Reid",
            email="sam.reid@example.com",
            wants_updates=True,
        )
        UserReport.objects.create(
            issue_type=issue_types["STREETLIGHT"],
            description="Street light out completely, the whole stretch is dark.",
            latitude=Decimal("52.4838"),
            longitude=Decimal("-1.8934"),
            location_source=UserReport.LocationSource.GPS,
        )
        UserReport.objects.create(
            issue_type=None,
            description="Something is leaking all over the pavement by the bus "
            "shelter and it smells bad.",
            latitude=Decimal("52.4771"),
            longitude=Decimal("-1.9002"),
        )

        self.stdout.write(
            self.style.SUCCESS(
                "Created a manager (maya), two officers (priya, tom), 6 jobs "
                "and 9 user reports. "
                f"Sign in with <name>@{EMAIL_DOMAIN}."
            )
        )

    def _history(self) -> None:
        """Add a year of finished work for the analytics page, once."""
        manager = (
            Employee.objects.filter(
                user__user_permissions__codename="add_jobassignment",
                department__issue_types__code__in=demo_history.TYPE_WEIGHTS,
            )
            .select_related("department")
            .first()
        )
        if manager is None or demo_history.has_history():
            return
        jobs = demo_history.add_history(manager.department, manager)
        self.stdout.write(f"Added {jobs} past jobs for the analytics page.")

    def _employee(
        self,
        username: str,
        name: str,
        department: Department,
        password: str,
        manager: Employee | None = None,
    ) -> Employee:
        email = f"{username}@{EMAIL_DOMAIN}"
        if User.objects.filter(username=username).exists():
            raise CommandError(f"A user called {username} already exists.")
        first, last = name.split(" ", 1)
        user = User.objects.create_user(
            username=username,
            email=email,
            password=password,
            first_name=first,
            last_name=last,
        )
        return Employee.objects.create(
            user=user,
            department=department,
            manager=manager,
            email=email,
            name=name,
        )
