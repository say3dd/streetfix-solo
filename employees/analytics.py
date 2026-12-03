"""Figures for a manager's analytics page: how the department has been doing.

The overview shows what is happening now; this looks back over a period
(the last 30 days, 90 days or 12 months) and compares it with the period
before. Everything is worked out from what the app already records: when
reports and jobs came in, when a job was first booked in with an officer,
how it ended, and what triage did with each report.

The figures are about the work that came in during the period: a job
reported in the period and fixed after it still counts as fixed.
"""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from math import ceil
from typing import Any

from django.db.models import Prefetch, Q
from django.utils import timezone

from user_reports.models import UserReport
from user_reports.updates import BOOKED_STATUSES

from .job_models import Job, JobStatusChange, Priority, VisitReport
from .organisation_models import Department

DAY = timedelta(days=1)
SLOW = timedelta(days=7)

# The periods a manager can pick, by ?period= value: label and length in days.
PERIODS = {
    "30": ("Last 30 days", 30),
    "90": ("Last 90 days", 90),
    "365": ("Last 12 months", 365),
}
DEFAULT_PERIOD = "90"

PRIORITY_ORDER = ("CRITICAL", "HIGH", "NORMAL", "LOW")

# How the work that came in ended, in the order the outcomes chart lists them.
FIXED = "fixed"
NO_FAULT = "no_fault"
CANCELLED = "cancelled"
TURNED_AWAY = "turned_away"
OPEN = "open"
OUTCOME_LABELS = {
    FIXED: "Fixed",
    NO_FAULT: "No fault found",
    CANCELLED: "Cancelled",
    TURNED_AWAY: "Turned away at triage",
    OPEN: "Still open",
}


@dataclass(frozen=True)
class Bucket:
    """One bar on a chart over time: a week, or a month for the 12 months."""

    label: str
    start: datetime
    end: datetime

    def holds(self, moment: datetime) -> bool:
        """Return whether the moment falls in this bucket."""
        return self.start <= moment < self.end


@dataclass(frozen=True)
class Tile:
    """A headline figure, with how it compares to the period before."""

    label: str
    value: str
    change: str = ""
    # True when the change is good news, False when bad, None when neither.
    good: bool | None = None


@dataclass
class JobFacts:
    """What happened to one job, worked out once and used by every figure."""

    job: Job
    outcome: str
    to_book_in: timedelta | None = None
    to_fix: timedelta | None = None
    visits: int = 0


@dataclass
class Window:
    """The reports and jobs that came in between two moments."""

    start: datetime
    end: datetime
    reports: list[UserReport] = field(default_factory=list)
    jobs: list[JobFacts] = field(default_factory=list)


def buckets(period: str, now: datetime | None = None) -> list[Bucket]:
    """Split the period into weeks, or months for the 12 months, oldest first."""
    now = timezone.localtime(now)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    days = PERIODS[period][1]
    if days >= 365:
        month = midnight.replace(day=1)
        starts = [month]
        for _ in range(11):
            starts.insert(0, (starts[0] - DAY).replace(day=1))
        ends = [*starts[1:], (month + 32 * DAY).replace(day=1)]
        return [
            Bucket(start.strftime("%b %Y"), start, end)
            for start, end in zip(starts, ends, strict=True)
        ]
    end = midnight + DAY
    weeks = ceil(days / 7)
    result = []
    for index in range(weeks, 0, -1):
        start = end - index * 7 * DAY
        result.append(Bucket(f"{start.day} {start:%b}", start, start + 7 * DAY))
    return result


def _department_reports(department: Department) -> Any:
    """Return the department's reports: by their job, or their type if no job."""
    return UserReport.objects.filter(
        Q(job__issue_type__department=department)
        | Q(job__isnull=True, issue_type__department=department)
        | Q(
            job__isnull=True,
            issue_type__isnull=True,
            suggested_issue_type__department=department,
        )
    )


def _booked_at(job: Job) -> datetime | None:
    """Return when the job was first booked in with an officer."""
    for change in job.status_history.all():
        if change.new_status.code in BOOKED_STATUSES:
            return change.changed_at
    return None


def _outcome(job: Job, visits: list[VisitReport]) -> str:
    """Return how the job ended, or that it is still open."""
    code = job.status.code
    if code == "CANCELLED":
        return CANCELLED
    if code != "CLOSED":
        return OPEN
    last = max(
        visits, key=lambda visit: visit.submitted_at or job.created_at, default=None
    )
    if last is not None and last.outcome == VisitReport.Outcome.NO_FAULT_FOUND:
        return NO_FAULT
    return FIXED


def job_facts(job: Job) -> JobFacts:
    """Work out what happened to a job, from its prefetched history and visits."""
    visits = [visit for visit in job.visit_reports.all() if visit.submitted_at]
    facts = JobFacts(job, _outcome(job, visits), visits=len(visits))
    booked = _booked_at(job)
    if booked is not None:
        facts.to_book_in = booked - job.created_at
    if facts.outcome == FIXED and job.ended_at is not None:
        facts.to_fix = job.ended_at - job.created_at
    return facts


def window(department: Department, start: datetime, end: datetime) -> Window:
    """Gather the department's reports and jobs that came in between two moments."""
    reports = list(
        _department_reports(department)
        .filter(created_at__gte=start, created_at__lt=end)
        .select_related(
            "issue_type", "suggested_issue_type", "rejection_reason", "job__issue_type"
        )
    )
    jobs = (
        Job.objects.filter(
            issue_type__department=department,
            created_at__gte=start,
            created_at__lt=end,
        )
        .select_related("issue_type", "priority", "status", "cancellation_reason")
        .prefetch_related(
            Prefetch(
                "status_history",
                queryset=JobStatusChange.objects.select_related("new_status"),
            ),
            "visit_reports",
        )
    )
    return Window(start, end, reports, [job_facts(job) for job in jobs])


def median(durations: Iterable[timedelta | None]) -> timedelta | None:
    """Return the middle duration, ignoring missing ones, or None if none."""
    known = sorted(duration for duration in durations if duration is not None)
    if not known:
        return None
    middle = len(known) // 2
    if len(known) % 2:
        return known[middle]
    return (known[middle - 1] + known[middle]) / 2


def in_days(duration: timedelta | None) -> float | None:
    """Return a duration in days to one decimal place, for the charts."""
    return None if duration is None else round(duration / DAY, 1)


def describe(duration: timedelta | None) -> str:
    """Return a duration in words: hours under a day, otherwise days."""
    if duration is None:
        return "—"
    if duration < DAY:
        hours = max(1, round(duration / timedelta(hours=1)))
        return f"{hours} hour{'s' if hours != 1 else ''}"
    days = duration / DAY
    return f"{days:.1f} days"


def change(
    now: float | None, before: float | None, *, lower_is_better: bool = False
) -> tuple[str, bool | None]:
    """Describe the change from the period before, and whether it is good news."""
    if now is None or not before:
        return "", None
    percent = round(100 * (now - before) / before)
    if percent == 0:
        return "Same as the period before", None
    arrow = "↑" if percent > 0 else "↓"
    good = (percent < 0) if lower_is_better else (percent > 0)
    return f"{arrow} {abs(percent)}% on the period before", good


def _seconds(duration: timedelta | None) -> float | None:
    return None if duration is None else duration.total_seconds()


def _fixed_count(jobs: list[JobFacts]) -> int:
    return sum(1 for facts in jobs if facts.outcome == FIXED)


def tiles(current: Window, previous: Window) -> list[Tile]:
    """Return the headline figures for the period, compared with the one before."""
    received, received_before = len(current.reports), len(previous.reports)
    book_in = median(facts.to_book_in for facts in current.jobs)
    book_in_before = median(facts.to_book_in for facts in previous.jobs)
    fix = median(facts.to_fix for facts in current.jobs)
    fix_before = median(facts.to_fix for facts in previous.jobs)
    fixed, fixed_before = _fixed_count(current.jobs), _fixed_count(previous.jobs)
    return [
        Tile("Reports received", str(received), *change(received, received_before)),
        Tile(
            "Median time to book in",
            describe(book_in),
            *change(_seconds(book_in), _seconds(book_in_before), lower_is_better=True),
        ),
        Tile(
            "Median time to fix",
            describe(fix),
            *change(_seconds(fix), _seconds(fix_before), lower_is_better=True),
        ),
        Tile("Jobs fixed", str(fixed), *change(fixed, fixed_before)),
    ]


def _issue_type_name(report: UserReport) -> str:
    if report.job is not None:
        return report.job.issue_type.name
    if report.issue_type is not None:
        return report.issue_type.name
    return "Type not known yet"


def _ranked(counts: Counter[str]) -> list[list[Any]]:
    """Return counts as [name, count] pairs, largest first, for JSON."""
    return [[name, count] for name, count in counts.most_common()]


def volume_chart(current: Window, periods: list[Bucket]) -> dict[str, Any]:
    """Return reports per week (or month), with each bar's breakdown."""
    bars = []
    for bucket in periods:
        reports = [r for r in current.reports if bucket.holds(r.created_at)]
        jobs = [f for f in current.jobs if bucket.holds(f.job.created_at)]
        fixed = _fixed_count(jobs)
        bars.append(
            {
                "label": bucket.label,
                "count": len(reports),
                "types": _ranked(Counter(_issue_type_name(r) for r in reports)),
                "duplicates": sum(
                    1 for r in reports if r.triage == UserReport.Triage.ADDED_TO_JOB
                ),
                "new_jobs": len(jobs),
                "book_in": describe(median(f.to_book_in for f in jobs)),
                "fixed_percent": round(100 * fixed / len(jobs)) if jobs else None,
            }
        )
    return {"bars": bars}


def speed_chart(current: Window) -> dict[str, Any]:
    """Return median times to book in and to fix, for each priority."""
    labels = dict(Priority.objects.values_list("code", "label"))
    bars = []
    for code in PRIORITY_ORDER:
        jobs = [f for f in current.jobs if f.job.priority.code == code]
        if not jobs:
            continue
        book_in = median(f.to_book_in for f in jobs)
        fix = median(f.to_fix for f in jobs)
        waiting = [f for f in jobs if f.to_book_in is None and f.outcome == OPEN]
        bars.append(
            {
                "label": labels.get(code, code),
                "book_in_days": in_days(book_in),
                "fix_days": in_days(fix),
                "book_in": describe(book_in),
                "fix": describe(fix),
                "jobs": len(jobs),
                "slow": sum(1 for f in jobs if f.to_book_in and f.to_book_in > SLOW),
                "waiting": len(waiting),
            }
        )
    return {"bars": bars}


def outcomes_chart(current: Window) -> dict[str, Any]:
    """Return how the period's work ended, with the reasons behind each outcome."""
    by_outcome: dict[str, list[JobFacts]] = {key: [] for key in OUTCOME_LABELS}
    for facts in current.jobs:
        by_outcome[facts.outcome].append(facts)
    turned_away = [r for r in current.reports if r.triage == UserReport.Triage.REJECTED]
    bars = []
    for key, label in OUTCOME_LABELS.items():
        jobs = by_outcome[key]
        if key == TURNED_AWAY:
            count = len(turned_away)
            reasons = Counter(
                r.rejection_reason.label if r.rejection_reason else "No reason given"
                for r in turned_away
            )
            note = "Reports turned away before a job was made."
        elif key == CANCELLED:
            count = len(jobs)
            reasons = Counter(
                f.job.cancellation_reason.label
                if f.job.cancellation_reason
                else "No reason given"
                for f in jobs
            )
            note = "Jobs cancelled without any work."
        elif key == OPEN:
            count = len(jobs)
            reasons = Counter(f.job.status.label for f in jobs)
            note = "Where the open jobs are now."
        else:
            count = len(jobs)
            second = sum(1 for f in jobs if f.visits > 1)
            reasons = Counter(
                {
                    "Done in one visit": count - second,
                    "Needed more than one visit": second,
                }
            )
            reasons = +reasons
            note = "Closed after the work was checked."
        bars.append(
            {
                "key": key,
                "label": label,
                "count": count,
                "reasons": _ranked(reasons),
                "note": note,
            }
        )
    return {"bars": bars}


def triage_tiles(current: Window) -> list[Tile]:
    """Return how the period's reports were sorted: by triage, or by a person."""
    reports = current.reports
    total = len(reports)
    by_person = sum(
        1
        for r in reports
        if r.reviewed_by_id is not None or r.triage == UserReport.Triage.NEEDS_REVIEW
    )
    sorted_reports = sum(1 for r in reports if r.triage != UserReport.Triage.PENDING)
    automatic = sorted_reports - by_person
    duplicates = sum(1 for r in reports if r.triage == UserReport.Triage.ADDED_TO_JOB)

    def share(count: int) -> str:
        return f"{round(100 * count / total)}% of reports" if total else ""

    return [
        Tile("Sorted automatically", str(automatic), share(automatic)),
        Tile("Needed a person to look", str(by_person), share(by_person)),
        Tile("Added to an existing job", str(duplicates), share(duplicates)),
    ]


def analytics(
    department: Department, period: str, now: datetime | None = None
) -> dict[str, Any]:
    """Return everything the analytics page shows for the department."""
    if period not in PERIODS:
        period = DEFAULT_PERIOD
    periods = buckets(period, now)
    start, end = periods[0].start, periods[-1].end
    current = window(department, start, end)
    # Only compare with the period before when there is data for all of it;
    # otherwise a part-empty period makes every figure look like a big rise.
    earlier = start - (end - start)
    compared = _department_reports(department).filter(created_at__lt=earlier).exists()
    previous = (
        window(department, earlier, start) if compared else Window(earlier, start)
    )
    return {
        "period": period,
        "period_label": PERIODS[period][0],
        "period_span": PERIODS[period][0].removeprefix("Last "),
        "compared": compared,
        "tiles": tiles(current, previous),
        "triage": triage_tiles(current),
        "charts": {
            "volume": volume_chart(current, periods),
            "speed": speed_chart(current),
            "outcomes": outcomes_chart(current),
        },
        "bucket_name": "month" if PERIODS[period][1] >= 365 else "week",
    }
