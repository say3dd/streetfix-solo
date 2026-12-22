"""One employee's work, for the page a manager opens from the overview.

It shows the jobs they have open now, in the same order as on their phone,
and how their work went, over a period or since they started. The statistics
count work that was finished in the period, unlike the analytics page, which
follows the work that came in during it.
"""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from django.conf import settings
from django.db.models import F, Q, QuerySet
from django.urls import reverse
from django.utils import timezone

from . import field_work, geo
from .analytics import PERIODS, Tile, change, describe, median
from .dispatch import ENDED_STATUSES
from .job_models import Job, JobAssignment, JobStatusChange, VisitReport
from .organisation_models import Employee
from .templatetags.fieldops import DEFAULT_COLOUR, PRIORITY_COLOURS

# Before any work was recorded: where the figures start with no period picked.
BEGINNING = datetime(2000, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class OpenJobs:
    """The jobs an employee has open: those to visit, and the rest."""

    route: list[Job]
    # Paused, waiting for approval, or not ready to start.
    waiting: list[Job]
    current: Job | None
    plan: geo.DayPlan

    @property
    def total(self) -> int:
        """Return how many jobs the employee has open."""
        return len(self.route) + len(self.waiting)


@dataclass(frozen=True)
class OutcomeShare:
    """How many visits ended one way, and their share of all visits."""

    label: str
    count: int
    percent: int


def open_jobs(employee: Employee) -> OpenJobs:
    """Return the employee's unfinished jobs, those to visit in route order."""
    route, current, plan = field_work.day_of_work(employee)
    waiting = (
        Job.objects.filter(
            assignments__employee=employee, assignments__unassigned_at__isnull=True
        )
        .exclude(status__code__in=ENDED_STATUSES + field_work.ACTIVE_STATUSES)
        .select_related("issue_type", "priority", "status")
        .order_by("created_at")
    )
    return OpenJobs(
        route,
        [field_work.with_visit(job, employee) for job in waiting],
        current,
        plan,
    )


def _point(job: Job) -> dict[str, Any]:
    return {
        "lat": float(job.latitude),
        "lng": float(job.longitude),
        "name": f"#{job.pk} {job.issue_type.name}",
        "address": job.address,  # type: ignore[attr-defined]
        "priority": job.priority.label,
        "colour": PRIORITY_COLOURS.get(job.priority.code, DEFAULT_COLOUR),
        "status": job.status.label,
        "url": reverse("employees:dispatch_detail", args=[job.pk]),
    }


def route_points(jobs: OpenJobs) -> dict[str, Any]:
    """Return what the map draws: the depot, each stop, and the other jobs.

    Jobs waiting for approval are left out: the work on the street is done.
    If the employee is on a job now, the route starts there, not at the depot.
    """
    lat, lng = geo.depot()
    return {
        "depot": {"lat": lat, "lng": lng, "name": settings.FIELD_DEPOT["name"]},
        "on_site": jobs.current is not None,
        "stops": [_point(job) for job in jobs.route],
        "waiting": [
            _point(job) for job in jobs.waiting if job.status.code != "RESOLVED"
        ],
    }


def visits(employee: Employee) -> QuerySet[VisitReport]:
    """Return the visits the employee has reported on, latest first."""
    return (
        VisitReport.objects.filter(employee=employee, submitted_at__isnull=False)
        .select_related("job__issue_type")
        .annotate(on_site=F("submitted_at") - F("arrived_at"))
        .order_by("-submitted_at", "-pk")
    )


def _period(period: str) -> tuple[datetime, datetime]:
    """Return when the period starts and ends: that many days, up to now.

    An empty period covers all their work.
    """
    now = timezone.now()
    if not period:
        return BEGINNING, now
    return now - timedelta(days=PERIODS[period][1]), now


def _closed(
    employee: Employee, start: datetime, end: datetime
) -> QuerySet[JobAssignment]:
    """Return the jobs closed in the period while the employee was case officer."""
    return JobAssignment.objects.filter(
        Q(unassigned_at__isnull=True) | Q(unassigned_at__gte=F("job__ended_at")),
        employee=employee,
        is_case_officer=True,
        job__status__code="CLOSED",
        job__ended_at__gte=start,
        job__ended_at__lt=end,
    )


def _times_to_finish(
    employee: Employee, rows: Iterable[JobAssignment]
) -> list[timedelta]:
    """Return how long each job took, from being given it to the last visit.

    The wait for a manager's approval isn't counted: it isn't theirs.
    """
    rows = list(rows)
    last_visit = {
        job_id: submitted_at
        for job_id, submitted_at in visits(employee)
        .filter(job__in=[row.job_id for row in rows])
        .order_by("submitted_at")
        .values_list("job_id", "submitted_at")
        if submitted_at is not None
    }
    return [
        last_visit[row.job_id] - row.assigned_at
        for row in rows
        if row.job_id in last_visit and last_visit[row.job_id] >= row.assigned_at
    ]


def _sent_back(employee: Employee, start: datetime, end: datetime) -> int:
    """Count the times a manager sent the employee's work back in the period."""
    return (
        JobStatusChange.objects.filter(
            Q(job__assignments__unassigned_at__isnull=True)
            | Q(job__assignments__unassigned_at__gt=F("changed_at")),
            job__assignments__employee=employee,
            job__assignments__is_case_officer=True,
            job__assignments__assigned_at__lte=F("changed_at"),
            previous_status__code="RESOLVED",
            new_status__code="IN_PROGRESS",
            changed_at__gte=start,
            changed_at__lt=end,
        )
        .distinct()
        .count()
    )


def statistics(employee: Employee, period: str) -> list[Tile]:
    """Return the employee's headline figures for the period."""
    start, end = _period(period)
    earlier = start - (end - start)
    closed = list(_closed(employee, start, end))
    took = median(_times_to_finish(employee, closed))
    closed_change: tuple[str, bool | None] = ("", None)
    took_change: tuple[str, bool | None] = ("", None)
    # Only compare when they were already working before the earlier period;
    # otherwise a part-empty period makes every figure look like a big rise.
    if employee.job_assignments.filter(assigned_at__lt=earlier).exists():
        before = list(_closed(employee, earlier, start))
        took_before = median(_times_to_finish(employee, before))
        closed_change = change(len(closed), len(before))
        took_change = change(
            took.total_seconds() if took else None,
            took_before.total_seconds() if took_before else None,
            lower_is_better=True,
        )
    outcomes = _outcome_counts(employee, period)
    total = sum(outcomes.values())
    fixed = outcomes[VisitReport.Outcome.FIXED]
    reported = f"{total} visit{'' if total == 1 else 's'}"
    return [
        Tile("Jobs closed", str(len(closed)), *closed_change),
        Tile("Median time to finish a job", describe(took), *took_change),
        Tile(
            "Visits that fixed the problem",
            f"{round(100 * fixed / total)}%" if total else "—",
            f"{fixed} of {reported}",
        ),
        Tile("Work sent back", str(_sent_back(employee, start, end))),
    ]


def _outcome_counts(employee: Employee, period: str) -> Counter[str]:
    start, end = _period(period)
    return Counter(
        visits(employee)
        .filter(submitted_at__gte=start, submitted_at__lt=end)
        .values_list("outcome", flat=True)
    )


def visit_outcomes(employee: Employee, period: str) -> list[OutcomeShare]:
    """Return how the period's visits ended, most common first."""
    counts = _outcome_counts(employee, period)
    total = sum(counts.values())
    return [
        OutcomeShare(
            VisitReport.Outcome(outcome).label, count, round(100 * count / total)
        )
        for outcome, count in counts.most_common()
        if outcome
    ]
