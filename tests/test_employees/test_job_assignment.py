"""Tests for work assignments, case officers and support."""

from collections.abc import Callable
from datetime import timedelta

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from employees.job_models import Job, JobAssignment
from employees.organisation_models import Employee

pytestmark = pytest.mark.django_db

MakeEmployee = Callable[..., Employee]
MakeJob = Callable[..., Job]


def open_rows(item: Job) -> list[JobAssignment]:
    """Return the job's current assignments."""
    return list(item.assignments.filter(unassigned_at__isnull=True))


def test_assign_makes_case_officer_by_default(
    make_employee: MakeEmployee, make_job: MakeJob
) -> None:
    """Assigning gives the job a responsible case officer."""
    item = make_job()
    officer = make_employee("priya")
    manager = make_employee("manager")

    assignment = JobAssignment.assign(item, officer, assigned_by=manager)

    assert assignment.is_open
    assert assignment.is_case_officer
    assert assignment.assigned_by == manager


def test_support_joins_without_replacing_case_officer(
    make_employee: MakeEmployee, make_job: MakeJob
) -> None:
    """A crew can work one item under a single case officer."""
    item = make_job()
    lead = JobAssignment.assign(item, make_employee("priya"))
    helper = JobAssignment.assign(item, make_employee("dan"), case_officer=False)
    second = JobAssignment.assign(item, make_employee("sam"), case_officer=False)

    assert open_rows(item) == [lead, helper, second]
    assert [row.is_case_officer for row in open_rows(item)] == [True, False, False]


def test_new_case_officer_closes_previous_and_keeps_history(
    make_employee: MakeEmployee, make_job: MakeJob
) -> None:
    """Handing over the case keeps support on and records the change."""
    item = make_job()
    priya = JobAssignment.assign(item, make_employee("priya"))
    helper = JobAssignment.assign(item, make_employee("dan"), case_officer=False)

    sam = JobAssignment.assign(item, make_employee("sam"), reason="Priya off sick")
    priya.refresh_from_db()

    assert not priya.is_open
    assert priya.reason == "Priya off sick"
    assert open_rows(item) == [helper, sam]
    assert item.assignments.count() == 3


def test_promoting_support_records_role_change(
    make_employee: MakeEmployee, make_job: MakeJob
) -> None:
    """Support becoming case officer closes both old rows."""
    item = make_job()
    priya = JobAssignment.assign(item, make_employee("priya"))
    dan = make_employee("dan")
    as_support = JobAssignment.assign(item, dan, case_officer=False)

    as_lead = JobAssignment.assign(item, dan, reason="Priya moved to urgent job")
    priya.refresh_from_db()
    as_support.refresh_from_db()

    assert not priya.is_open
    assert not as_support.is_open
    assert open_rows(item) == [as_lead]
    assert as_lead.is_case_officer


def test_repeating_an_assignment_is_a_no_op(
    make_employee: MakeEmployee, make_job: MakeJob
) -> None:
    """Assigning someone to the role they already have changes nothing."""
    item = make_job()
    priya = make_employee("priya")

    first = JobAssignment.assign(item, priya)
    again = JobAssignment.assign(item, priya)

    assert again.pk == first.pk
    assert item.assignments.count() == 1


def test_release_ends_assignment(
    make_employee: MakeEmployee, make_job: MakeJob
) -> None:
    """Releasing takes the employee off the job."""
    item = make_job()
    assignment = JobAssignment.assign(item, make_employee("priya"))

    assignment.release(reason="Re-triaged")

    assert not assignment.is_open
    assert assignment.reason == "Re-triaged"
    assert open_rows(item) == []


def test_only_one_open_case_officer_per_job(
    make_employee: MakeEmployee, make_job: MakeJob
) -> None:
    """The database rejects a second open case officer."""
    item = make_job()
    JobAssignment.objects.create(
        job=item, employee=make_employee("priya"), is_case_officer=True
    )

    with pytest.raises(IntegrityError), transaction.atomic():
        JobAssignment.objects.create(
            job=item, employee=make_employee("dan"), is_case_officer=True
        )


def test_employee_cannot_hold_two_open_rows_on_one_item(
    make_employee: MakeEmployee, make_job: MakeJob
) -> None:
    """The database rejects the same person on the same job twice."""
    item = make_job()
    priya = make_employee("priya")
    JobAssignment.objects.create(job=item, employee=priya)

    with pytest.raises(IntegrityError), transaction.atomic():
        JobAssignment.objects.create(job=item, employee=priya)


def test_assignment_cannot_end_before_it_starts(
    make_employee: MakeEmployee, make_job: MakeJob
) -> None:
    """The database rejects an end time earlier than the start."""
    now = timezone.now()

    with pytest.raises(IntegrityError), transaction.atomic():
        JobAssignment.objects.create(
            job=make_job(),
            employee=make_employee("priya"),
            assigned_at=now,
            unassigned_at=now - timedelta(minutes=1),
        )
