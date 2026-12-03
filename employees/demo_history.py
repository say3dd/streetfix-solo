"""A year of finished demo work, so the analytics page has something to show.

``seed_demo`` calls ``add_history`` once: jobs reported over the past
twelve months, booked in, fixed or cancelled at realistic speeds, with the
reports and triage that led to them. It uses a fixed random seed, so every
demo database gets the same history.

The history stops two days ago and every job in it is finished, so it
adds nothing to officers' lists, Dispatch or "Needs a look". It sits in
its own patch of the map, away from the live demo, so new reports never
join a past job.
"""

import random
from datetime import datetime, timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from user_reports.models import UserReport

from .job_models import (
    CancellationReason,
    Job,
    JobAssignment,
    JobStatus,
    JobStatusChange,
    Priority,
    Urgency,
    VisitReport,
)
from .organisation_models import Department, Employee, IssueType

DAYS = 365
STOP = timedelta(days=2)
# Days work usually waits to be booked in, by priority: (at least, typical).
BOOK_IN_DAYS = {
    "CRITICAL": (0.05, 0.4),
    "HIGH": (0.2, 1.5),
    "NORMAL": (0.5, 3.0),
    "LOW": (1.0, 6.0),
}
PRIORITY_WEIGHTS = {"CRITICAL": 1, "HIGH": 3, "NORMAL": 8, "LOW": 3}
URGENCY_FOR = {
    "CRITICAL": "EMERGENCY",
    "HIGH": "URGENT",
    "NORMAL": "SOON",
    "LOW": "ROUTINE",
}
TYPE_WEIGHTS = {
    "POTHOLE": 5,
    "STREETLIGHT": 3,
    "FLY_TIPPING": 4,
    "BLOCKED_DRAIN": 2,
    "DAMAGED_SIGN": 1,
}
DESCRIPTIONS = {
    "POTHOLE": "Pothole in the road, getting bigger.",
    "STREETLIGHT": "Street light not working at night.",
    "FLY_TIPPING": "Rubbish dumped on the pavement.",
    "BLOCKED_DRAIN": "Drain blocked, water pooling after rain.",
    "DAMAGED_SIGN": "Road sign damaged and hard to read.",
}


def has_history() -> bool:
    """Return whether there is already work older than a month."""
    month_ago = timezone.now() - timedelta(days=31)
    return Job.objects.filter(created_at__lt=month_ago).exists()


class _History:
    """Builds the history; one instance per run."""

    def __init__(self, department: Department, manager: Employee) -> None:
        self.rng = random.Random(2026)  # noqa: S311 - demo data, not security
        self.limit = timezone.now() - timedelta(days=1)
        self.manager = manager
        self.officers = list(
            Employee.objects.filter(department=department).exclude(pk=manager.pk)
        ) or [manager]
        self.types = {
            t.code: t
            for t in IssueType.objects.filter(
                department=department, code__in=TYPE_WEIGHTS
            )
        }
        self.status = {s.code: s for s in JobStatus.objects.all()}
        self.priority = {p.code: p for p in Priority.objects.all()}
        self.urgency = {u.code: u for u in Urgency.objects.all()}
        self.reasons = list(CancellationReason.objects.all())
        self.jobs = 0

    def later(self, moment: datetime, at_least: float, typical: float) -> datetime:
        """Return a moment after this one: usually soon, now and then much later.

        Never after yesterday, so all the history is finished.
        """
        wait = at_least + self.rng.expovariate(1 / typical)
        if self.rng.random() < 0.06:
            wait += self.rng.uniform(5, 14)
        return min(moment + timedelta(days=wait), self.limit)

    def pick(self, weights: dict[str, int]) -> str:
        return self.rng.choices(list(weights), weights=list(weights.values()))[0]

    def place(self) -> tuple[Decimal, Decimal]:
        """Return a spot south-west of the live demo's jobs."""
        lat = Decimal("52.430") + Decimal(self.rng.randint(0, 2000)) / 100000
        lng = Decimal("-1.980") + Decimal(self.rng.randint(0, 3000)) / 100000
        return lat, lng

    def change(self, job: Job, old: str, new: str, when: datetime) -> None:
        record = JobStatusChange.objects.create(
            job=job,
            changed_by=self.manager,
            previous_status=self.status[old],
            new_status=self.status[new],
            notes="Demo history",
        )
        JobStatusChange.objects.filter(pk=record.pk).update(changed_at=when)

    def report(
        self,
        job: Job | None,
        issue_type: IssueType,
        when: datetime,
        **fields: object,
    ) -> None:
        lat, lng = (job.latitude, job.longitude) if job else self.place()
        report = UserReport.objects.create(
            job=job,
            issue_type=issue_type,
            description=DESCRIPTIONS[issue_type.code],
            latitude=lat,
            longitude=lng,
            triaged_at=when,
            **fields,
        )
        UserReport.objects.filter(pk=report.pk).update(created_at=when)

    def job(self, reported: datetime) -> None:
        priority = self.pick(PRIORITY_WEIGHTS)
        issue_type = self.types[self.pick(TYPE_WEIGHTS)]
        lat, lng = self.place()
        job = Job.objects.create(
            issue_type=issue_type,
            latitude=lat,
            longitude=lng,
            priority=self.priority[priority],
            urgency=self.urgency[URGENCY_FOR[priority]],
            status=self.status["SUBMITTED"],
        )
        self.jobs += 1
        reviewed = self.rng.random() < 0.15
        self.report(
            job,
            issue_type,
            reported,
            triage=UserReport.Triage.NEW_JOB,
            classified_by=(
                UserReport.Classifier.STAFF
                if reviewed
                else UserReport.Classifier.KEYWORDS
            ),
            classification_confident=not reviewed,
            reviewed_by=self.manager if reviewed else None,
        )
        if self.rng.random() < 0.2:
            self.report(
                job,
                issue_type,
                min(reported + timedelta(hours=self.rng.uniform(2, 60)), self.limit),
                triage=UserReport.Triage.ADDED_TO_JOB,
                classified_by=UserReport.Classifier.KEYWORDS,
                classification_confident=True,
            )
        triaged = reported + timedelta(minutes=1)
        self.change(job, "SUBMITTED", "TRIAGED", triaged)

        if self.rng.random() < 0.07:
            ended = self.later(triaged, 0.5, 3)
            reason = self.rng.choice(self.reasons)
            self.change(job, "TRIAGED", "CANCELLED", ended)
            Job.objects.filter(pk=job.pk).update(
                created_at=reported,
                status=self.status["CANCELLED"],
                ended_at=ended,
                cancellation_reason=reason,
                cancelled_by=self.manager,
            )
            return

        booked = self.later(triaged, *BOOK_IN_DAYS[priority])
        officer = self.rng.choice(self.officers)
        assignment = JobAssignment.objects.create(
            job=job,
            employee=officer,
            is_case_officer=True,
            assigned_by=self.manager,
            assigned_at=booked,
        )
        self.change(job, "TRIAGED", "ASSIGNED", booked)
        closed = self.work(job, officer, booked)
        JobAssignment.objects.filter(pk=assignment.pk).update(unassigned_at=closed)
        Job.objects.filter(pk=job.pk).update(
            created_at=reported, status=self.status["CLOSED"], ended_at=closed
        )

    def work(self, job: Job, officer: Employee, booked: datetime) -> datetime:
        """Visit and fix the job, then close it; return when it was closed."""
        arrived = self.later(booked, 0.2, 1.5)
        self.change(job, "ASSIGNED", "IN_PROGRESS", arrived)
        outcomes = []
        if self.rng.random() < 0.15:
            outcomes.append(VisitReport.Outcome.FURTHER_WORK)
        outcomes.append(
            VisitReport.Outcome.NO_FAULT_FOUND
            if self.rng.random() < 0.07
            else VisitReport.Outcome.FIXED
        )
        start = done = arrived
        for outcome in outcomes:
            done = min(start + timedelta(hours=self.rng.uniform(1, 4)), self.limit)
            VisitReport.objects.create(
                job=job,
                employee=officer,
                arrived_at=start,
                submitted_at=done,
                outcome=outcome,
                findings="Demo history",
                work_done="Demo history",
                no_before_photo_reason="Demo history",
            )
            start = self.later(done, 1, 4)
        self.change(job, "IN_PROGRESS", "RESOLVED", done)
        closed = self.later(done, 0.1, 1.0)
        self.change(job, "RESOLVED", "CLOSED", closed)
        return closed

    def rejected(self, when: datetime) -> None:
        self.report(
            None,
            self.types[self.pick(TYPE_WEIGHTS)],
            when,
            triage=UserReport.Triage.REJECTED,
            classified_by=UserReport.Classifier.STAFF,
            reviewed_by=self.manager,
            rejection_reason=self.rng.choice(self.reasons),
        )

    def poisson(self, mean: float) -> int:
        """Return how many reports came in on a day with this average."""
        count, total = 0, self.rng.expovariate(1)
        while total < mean:
            count += 1
            total += self.rng.expovariate(1)
        return count

    def run(self) -> int:
        start = timezone.localtime() - timedelta(days=DAYS)
        for day in range(DAYS - STOP.days):
            date = start + timedelta(days=day)
            # Busier in winter (potholes, drains) and on weekdays.
            winter = 1.4 if date.month in (11, 12, 1, 2) else 1.0
            weekday = 1.0 if date.weekday() < 5 else 0.5
            for _ in range(self.poisson(0.9 * winter * weekday)):
                moment = date.replace(
                    hour=self.rng.randint(7, 20), minute=self.rng.randint(0, 59)
                )
                if self.rng.random() < 0.05:
                    self.rejected(moment)
                else:
                    self.job(moment)
        return self.jobs


@transaction.atomic
def add_history(department: Department, manager: Employee) -> int:
    """Add a year of finished demo work for the department; return the job count."""
    return _History(department, manager).run()
