"""Tests for the demo seed command."""

from datetime import timedelta
from typing import Any

import pytest
from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db.models import QuerySet
from django.utils import timezone

from employees.field_work import my_work
from employees.job_models import Job
from employees.organisation_models import Employee
from user_reports.models import UserReport

User = get_user_model()


def recent(model: type[Job] | type[UserReport]) -> QuerySet[Any]:
    """Return the live demo's rows, leaving out the year of history."""
    return model.objects.filter(created_at__gte=timezone.now() - timedelta(days=1))


@pytest.mark.django_db
def test_seed_creates_staff_and_jobs_with_verified_emails() -> None:
    """The demo has a manager, two officers with work, and verified emails."""
    call_command("seed_demo", verbosity=0)

    manager = Employee.objects.get(user__username="maya")
    assert manager.user.has_perm("employees.add_jobassignment")
    assert my_work(Employee.objects.get(user__username="priya")).count() == 2
    assert Job.objects.filter(status__code="RESOLVED").count() == 1
    assert EmailAddress.objects.filter(verified=True).count() == 3
    assert recent(UserReport).count() == 9


@pytest.mark.django_db
def test_seed_adds_a_year_of_finished_history() -> None:
    """Past work for the analytics page is all finished and older than today."""
    call_command("seed_demo", verbosity=0)

    past = Job.objects.filter(created_at__lt=timezone.now() - timedelta(days=1))
    assert past.count() > 100
    assert not past.exclude(status__code__in=("CLOSED", "CANCELLED")).exists()
    assert not past.filter(ended_at__isnull=True).exists()
    assert UserReport.objects.filter(triage=UserReport.Triage.REJECTED).exists()


@pytest.mark.django_db
def test_seed_triages_the_new_reports() -> None:
    """New reports start a job, join a nearby one, or wait for a manager."""
    call_command("seed_demo", verbosity=0)

    triage = UserReport.Triage
    assert not UserReport.objects.filter(triage=triage.PENDING).exists()
    sofa = UserReport.objects.get(description__startswith="Sofa")
    assert sofa.triage == triage.NEW_JOB
    light = UserReport.objects.get(description__startswith="Street light out")
    assert light.triage == triage.ADDED_TO_JOB
    assert light.job is not None
    assert light.job.user_reports.count() == 2
    leak = UserReport.objects.get(description__startswith="Something is leaking")
    assert leak.triage == triage.NEEDS_REVIEW
    assert leak.job is None


@pytest.mark.django_db
def test_seeding_twice_adds_nothing_but_still_verifies_emails() -> None:
    """A second run leaves the data alone and verifies any new accounts."""
    call_command("seed_demo", verbosity=0)
    User.objects.create_user(username="admin", email="admin@streetfix.test")

    call_command("seed_demo", verbosity=0)

    assert recent(Job).count() == 7
    assert EmailAddress.objects.get(email="admin@streetfix.test").verified
