"""Tests for the intake stand-in the workforce side relies on."""

from collections.abc import Callable

import pytest
from django.test import Client
from django.urls import reverse

from employees.job_models import Job
from intake.models import ReportSubmission


@pytest.mark.django_db
def test_home_page_is_public_and_links_to_staff_sign_in(client: Client) -> None:
    """Visitors reach the placeholder home page without signing in."""
    response = client.get(reverse("intake:form_intake"))

    assert response.status_code == 200
    assert reverse("account_login") in response.content.decode()


def test_submissions_hang_off_jobs(
    make_job: Callable[..., Job],
) -> None:
    """Officer screens read the resident's description through ``submissions``."""
    item = make_job()
    submission = ReportSubmission.objects.create(
        job=item, description="Pothole by the bus stop"
    )

    assert list(item.submissions.all()) == [submission]
    assert str(submission) == f"Submission {submission.pk} for job {item.pk}"
