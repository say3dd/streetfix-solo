"""Fixtures shared by the field work and visit summary tests."""

from collections.abc import Callable

import pytest
from django.test import Client

from employees.dispatch import assign_work
from employees.job_models import Job, JobStatus
from employees.organisation_models import Employee


@pytest.fixture
def officer(make_employee: Callable[..., Employee]) -> Employee:
    """Provide a Roads officer."""
    return make_employee("priya")


@pytest.fixture
def job(make_job: Callable[..., Job], officer: Employee, manager: Employee) -> Job:
    """Provide triaged work with the officer as case officer."""
    item = make_job()
    item.transition_to(JobStatus.objects.get(code="TRIAGED"))
    assign_work(item, officer, case_officer=True, dispatcher=manager)
    item.refresh_from_db()
    return item


@pytest.fixture
def officer_client(client: Client, officer: Employee) -> Client:
    """Provide a client signed in as the officer."""
    client.force_login(officer.user)
    return client
