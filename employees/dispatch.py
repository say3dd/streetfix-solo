"""Dispatch operations: putting employees on jobs and taking them off.

These keep work assignments and job status in step, so views and
other callers do not have to.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import (
    Case,
    Count,
    Exists,
    IntegerField,
    OuterRef,
    QuerySet,
    When,
)

from .job_models import Job, JobAssignment, JobStatus
from .organisation_models import Department, Employee

ENDED_STATUSES = ("CLOSED", "CANCELLED")
NOT_YET_TRIAGED = ("SUBMITTED",)
PRIORITY_RANK = {"CRITICAL": 0, "HIGH": 1, "NORMAL": 2, "LOW": 3}
URGENCY_RANK = {"EMERGENCY": 0, "URGENT": 1, "SOON": 2, "ROUTINE": 3}


def _rank(field: str, ranks: dict[str, int]) -> Case:
    """Order option codes by a fixed rank, unknown codes last."""
    return Case(
        *(When(**{field: code}, then=rank) for code, rank in ranks.items()),
        default=len(ranks),
        output_field=IntegerField(),
    )


def dispatchable_work(department: Department) -> QuerySet[Job]:
    """Return a department's triaged, unfinished work, most pressing first.

    Each item is annotated with ``has_case_officer`` and ``report_count``,
    the number of residents' reports on it.
    """
    open_case_officer = JobAssignment.objects.filter(
        job=OuterRef("pk"),
        is_case_officer=True,
        unassigned_at__isnull=True,
    )
    return (
        Job.objects.filter(issue_type__department=department)
        .exclude(status__code__in=ENDED_STATUSES + NOT_YET_TRIAGED)
        .select_related("issue_type", "priority", "urgency", "status")
        .annotate(
            has_case_officer=Exists(open_case_officer),
            report_count=Count("user_reports"),
            priority_rank=_rank("priority__code", PRIORITY_RANK),
            urgency_rank=_rank("urgency__code", URGENCY_RANK),
        )
        .order_by("priority_rank", "urgency_rank", "created_at")
    )


def _status(code: str) -> JobStatus:
    return JobStatus.objects.get(code=code)


def _check_can_dispatch(job: Job) -> None:
    if job.status.code in NOT_YET_TRIAGED:
        raise ValidationError("Triage this job before assigning it.")
    if job.status.code in ENDED_STATUSES:
        raise ValidationError(f"{job.status.label} work cannot be assigned.")


@transaction.atomic
def assign_work(
    job: Job,
    employee: Employee,
    *,
    case_officer: bool,
    dispatcher: Employee | None,
    reason: str = "",
) -> JobAssignment:
    """Put an employee on a job and mark triaged work as assigned."""
    _check_can_dispatch(job)
    if employee.department_id != job.issue_type.department_id:
        raise ValidationError("Only employees from the responsible department.")

    assignment = JobAssignment.assign(
        job,
        employee,
        case_officer=case_officer,
        assigned_by=dispatcher,
        reason=reason,
    )
    if case_officer and job.status.code == "TRIAGED":
        job.transition_to(
            _status("ASSIGNED"),
            changed_by=dispatcher,
            notes=f"Case officer: {employee}",
        )
    return assignment


@transaction.atomic
def remove_from_work(
    assignment: JobAssignment,
    *,
    dispatcher: Employee | None,
    reason: str = "",
) -> None:
    """Take an employee off a job.

    Removing the case officer from assigned work returns it to triaged, so
    it shows up as needing someone again.
    """
    assignment.release(reason=reason)
    job = assignment.job
    job.refresh_from_db()
    still_has_case_officer = job.assignments.filter(
        is_case_officer=True,
        unassigned_at__isnull=True,
    ).exists()
    if (
        assignment.is_case_officer
        and not still_has_case_officer
        and job.status.code == "ASSIGNED"
    ):
        job.transition_to(
            _status("TRIAGED"),
            changed_by=dispatcher,
            notes=reason or "Case officer removed",
        )
