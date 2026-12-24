"""Tests for sending someone to look when nobody can tell what a problem is."""

from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse

from employees import field_work
from employees.dispatch import assign_work
from employees.job_models import Job, JobStatus, Priority
from employees.organisation_models import Department, Employee, IssueType
from employees.visit_report import VisitReportForm
from user_reports import classify
from user_reports.models import UserReport
from user_reports.triage import send_to_look
from user_reports.updates import issue_type_name
from user_reports.views import reportable_types

pytestmark = pytest.mark.django_db

LAT, LNG = Decimal("52.478500"), Decimal("-1.911000")
REASON = "Camera not working on my phone."


@pytest.fixture(autouse=True)
def media_root(settings: Any, tmp_path: Path) -> None:
    """Keep uploaded test photos out of the project folder."""
    settings.MEDIA_ROOT = tmp_path


@pytest.fixture
def drain(manager: Employee) -> IssueType:
    """A Roads problem type that starts at High."""
    return IssueType.objects.create(
        department=manager.department,
        name="Blocked drain",
        code="BLOCKED_DRAIN",
        keywords="drain",
        default_priority=Priority.objects.get(code="HIGH"),
    )


@pytest.fixture
def make_waiting(db: None) -> Callable[..., UserReport]:
    """Save a report that is waiting for a manager."""

    def make() -> UserReport:
        return UserReport.objects.create(
            description="Something smells awful here.",
            latitude=LAT,
            longitude=LNG,
            triage=UserReport.Triage.NEEDS_REVIEW,
        )

    return make


@pytest.fixture
def inspection(
    make_waiting: Callable[..., UserReport], manager: Employee, officer: Employee
) -> Job:
    """An inspection with the officer as case officer."""
    job = send_to_look(make_waiting(), manager)
    assign_work(job, officer, case_officer=True, dispatcher=manager)
    job.refresh_from_db()
    return job


def start(job: Job, officer: Employee) -> None:
    """Arrive and start work without a photo."""
    report = field_work.arrive(job, officer)
    field_work.start_work(report, officer, no_photo_reason=REASON)
    job.refresh_from_db()


# --- The manager --------------------------------------------------------------


def test_manager_sends_someone_to_look(
    manager_client: Client, manager: Employee, make_waiting: Callable[..., UserReport]
) -> None:
    """The report gets an inspection job, ready to give to an officer."""
    report = make_waiting()
    url = reverse("employees:triage_detail", args=[report.pk])
    assert "Send someone to look" in manager_client.get(url).content.decode()

    response = manager_client.post(url, {"send_to_look": ""}, follow=True)

    report.refresh_from_db()
    job = report.job
    assert job is not None
    assert job.inspection
    assert job.is_unidentified
    assert job.status.code == "TRIAGED"
    assert (job.latitude, job.longitude) == (LAT, LNG)
    assert report.triage == UserReport.Triage.NEW_JOB
    assert report.reviewed_by == manager
    assert response.redirect_chain[0][0] == reverse(
        "employees:dispatch_detail", args=[job.pk]
    )
    assert "Choose who should take a look." in response.content.decode()


def test_sending_twice_makes_one_job(
    make_waiting: Callable[..., UserReport], manager: Employee
) -> None:
    """A double click must not send two people."""
    report = make_waiting()

    assert send_to_look(report, manager) == send_to_look(report, manager)
    assert Job.objects.count() == 1


def test_unclear_reports_close_together_stay_apart(
    make_waiting: Callable[..., UserReport], manager: Employee
) -> None:
    """Two unknown problems in one place may be different problems."""
    assert send_to_look(make_waiting(), manager) != send_to_look(
        make_waiting(), manager
    )


# --- Nobody can pick it as a problem --------------------------------------------


def test_inspection_is_never_offered_as_a_problem(
    client: Client, inspection: Job, drain: IssueType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Residents, the AI and managers only see real problem types."""
    assert reportable_types() == [drain]
    form_page = client.get(reverse("user_reports:new")).content.decode()
    assert "Blocked drain" in form_page
    assert "Inspection" not in form_page

    offered: list[IssueType] = []

    def keywords(description: str, types: list[IssueType]) -> classify.Classification:
        offered.extend(types)
        return classify.Classification(source=UserReport.Classifier.NONE)

    monkeypatch.setattr(classify, "by_keywords", keywords)
    classify.classify("Something smells", None, ())
    assert offered == [drain]


def test_residents_cannot_join_an_inspection(client: Client, inspection: Job) -> None:
    """It isn't listed as already reported, since nobody knows what it is."""
    response = client.post(
        reverse("user_reports:nearby"), {"latitude": LAT, "longitude": LNG}
    )

    assert response.json() == {"problems": []}


def test_resident_sees_their_own_words_until_it_is_known(
    inspection: Job, officer: Employee, drain: IssueType
) -> None:
    """The tracking page doesn't call the problem an inspection."""
    report = UserReport.objects.get(job=inspection)
    assert issue_type_name(report) == "Problem type to be confirmed"

    start(inspection, officer)
    field_work.set_problem_type(inspection, officer, drain)

    report = UserReport.objects.get(job=inspection)
    assert issue_type_name(report) == "Blocked drain"


# --- The officer ----------------------------------------------------------------


def test_officer_picks_the_type_on_site(
    officer_client: Client, inspection: Job, officer: Employee, drain: IssueType
) -> None:
    """The job carries on as that type, at that type's priority."""
    url = reverse("employees:my_job", args=[inspection.pk])
    assert 'name="set_type"' not in officer_client.get(url).content.decode()
    start(inspection, officer)
    assert 'name="set_type"' in officer_client.get(url).content.decode()

    officer_client.post(url, {"set_type": "", "issue_type": drain.pk})

    inspection.refresh_from_db()
    assert inspection.issue_type == drain
    assert inspection.priority.code == "HIGH"
    assert "Blocked drain" in inspection.comments.get().content


def test_officer_can_correct_the_type(
    make_job: Callable[..., Job], inspection: Job, officer: Employee, drain: IssueType
) -> None:
    """A wrong pick can be changed, and the priority follows."""
    pothole = make_job().issue_type
    start(inspection, officer)

    field_work.set_problem_type(inspection, officer, drain)
    field_work.set_problem_type(inspection, officer, pothole)

    inspection.refresh_from_db()
    assert inspection.issue_type == pothole
    assert inspection.priority.code == "NORMAL"


def test_type_must_be_a_real_one_from_the_department(
    officer_client: Client, inspection: Job, officer: Employee
) -> None:
    """Nothing chosen, or another department's type, is refused."""
    parks = Department.objects.create(name="Parks")
    bench = IssueType.objects.create(department=parks, name="Bench", code="BENCH")
    start(inspection, officer)
    url = reverse("employees:my_job", args=[inspection.pk])

    for choice in ("", bench.pk, inspection.issue_type_id):
        response = officer_client.post(url, {"set_type": "", "issue_type": choice})
        assert response.status_code == 200

    inspection.refresh_from_db()
    assert inspection.is_unidentified


def test_only_the_case_officer_sets_it_once_started(
    inspection: Job,
    officer: Employee,
    manager: Employee,
    make_employee: Callable[..., Employee],
    drain: IssueType,
) -> None:
    """Not before starting, not by support, and not after reporting."""
    with pytest.raises(ValidationError):
        field_work.set_problem_type(inspection, officer, drain)
    start(inspection, officer)
    helper = make_employee("dan")
    assign_work(inspection, helper, case_officer=False, dispatcher=manager)
    with pytest.raises(ValidationError):
        field_work.set_problem_type(inspection, helper, drain)

    inspection.transition_to(JobStatus.objects.get(code="RESOLVED"))
    with pytest.raises(ValidationError):
        field_work.set_problem_type(inspection, officer, drain)


def test_ordinary_jobs_keep_their_type(
    officer_client: Client, job: Job, officer: Employee, drain: IssueType
) -> None:
    """Officers only pick the type of jobs they were sent to look at."""
    start(job, officer)
    page = officer_client.get(reverse("employees:my_job", args=[job.pk]))
    assert 'name="set_type"' not in page.content.decode()

    with pytest.raises(ValidationError):
        field_work.set_problem_type(job, officer, drain)


@pytest.mark.parametrize(
    ("outcome", "blocked"), [("FIXED", True), ("NO_FAULT_FOUND", False)]
)
def test_fixed_needs_a_problem_type(
    inspection: Job, officer: Employee, outcome: str, blocked: bool
) -> None:
    """You can't fix an unknown problem, but you can find nothing there."""
    start(inspection, officer)
    report = field_work.draft_report(inspection, officer)
    assert report is not None
    form = VisitReportForm({"outcome": outcome}, instance=report)
    assert form.is_valid()

    problems = form.problems(form.save())

    message = "Go back to the job and pick what the problem is."
    assert (message in problems) is blocked
