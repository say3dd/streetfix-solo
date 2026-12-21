"""Tests for residents reporting problems."""

import io
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.test import Client
from django.urls import reverse
from PIL import Image

from employees.job_models import Job
from employees.organisation_models import Department, Employee, IssueType
from user_reports import views
from user_reports.models import REFERENCE_ALPHABET, UserReport, new_reference


def photo(name: str = "pothole.jpg") -> SimpleUploadedFile:
    """Return a tiny real JPEG upload."""
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "grey").save(buffer, "JPEG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/jpeg")


@pytest.fixture
def pothole_type(db: None) -> IssueType:
    """Provide an issue type residents can choose."""
    roads = Department.objects.create(name="Highways")
    return IssueType.objects.create(department=roads, name="Pothole", code="POTHOLE")


@pytest.fixture
def valid_data(pothole_type: IssueType) -> dict[str, Any]:
    """Provide the minimum a resident must fill in."""
    return {
        "issue_type": pothole_type.pk,
        "description": "Deep pothole in the left lane outside number 14.",
        "latitude": "52.478500",
        "longitude": "-1.911000",
        "location_source": "PIN",
    }


def test_new_reference_is_readable() -> None:
    """References use the unambiguous alphabet and a fixed shape."""
    reference = new_reference()

    assert reference.startswith("SF-")
    assert len(reference) == 9
    assert set(reference[3:]) <= set(REFERENCE_ALPHABET)


@pytest.mark.django_db
def test_form_is_public(client: Client) -> None:
    """Anyone can open the report form without signing in."""
    response = client.get(reverse("user_reports:new"))

    assert reverse("user_reports:new") == "/report/new/"
    assert response.status_code == 200
    assert "user_reports/new.html" in [t.name for t in response.templates]


@pytest.mark.django_db
def test_landing_page_is_the_public_home_page(client: Client) -> None:
    """The home page explains the site and leads to the form."""
    response = client.get("/")
    content = response.content.decode()

    assert response.status_code == 200
    assert "user_reports/home.html" in [t.name for t in response.templates]
    assert f'href="{reverse("user_reports:new")}"' in content
    assert "999" in content


def test_landing_page_lists_each_problem_type_once(
    client: Client, pothole_type: IssueType
) -> None:
    """Residents see what they can report, without duplicate names."""
    parks = Department.objects.create(name="Parks")
    IssueType.objects.create(department=parks, name="Pothole", code="PATH_POTHOLE")
    IssueType.objects.create(department=parks, name="Fallen tree", code="TREE")

    response = client.get(reverse("user_reports:home"))

    names = [issue_type.name for issue_type in response.context["issue_types"]]
    assert names == ["Fallen tree", "Pothole"]
    assert response.context["issue_types"][1] == pothole_type


def test_problem_tiles_open_the_form_with_the_type_chosen(
    client: Client, pothole_type: IssueType
) -> None:
    """Each tile links to the form with its problem type already selected."""
    home = client.get(reverse("user_reports:home")).content.decode()
    link = f"{reverse('user_reports:new')}?type={pothole_type.pk}"
    assert f'href="{link}"' in home

    form = client.get(link).context["form"]

    assert form["issue_type"].value() == pothole_type.pk


@pytest.mark.django_db
def test_form_ignores_a_type_that_is_not_a_number(client: Client) -> None:
    """A tampered link just shows an empty choice."""
    form = client.get(f"{reverse('user_reports:new')}?type=abc").context["form"]

    assert form["issue_type"].value() is None


def test_minimal_report_is_saved_and_shows_its_reference(
    client: Client, valid_data: dict[str, Any]
) -> None:
    """A report with what, where and no contact details is accepted."""
    response = client.post(reverse("user_reports:new"), valid_data, follow=True)

    report = UserReport.objects.get()
    assert report.job is not None
    assert report.channel == UserReport.Channel.FORM
    assert report.description == valid_data["description"]
    assert response.redirect_chain[-1][0] == reverse("user_reports:thanks")
    assert report.reference in response.content.decode()


def test_photos_are_stored_with_the_report(
    client: Client, valid_data: dict[str, Any]
) -> None:
    """Every uploaded photo is saved and linked to the report."""
    valid_data["photos"] = [photo("a.jpg"), photo("b.jpg")]

    client.post(reverse("user_reports:new"), valid_data)

    report = UserReport.objects.get()
    urls = [p.image_url for p in report.photos.all()]
    assert len(urls) == 2
    assert all(f"report-photos/{report.reference}/" in url for url in urls)


def test_more_than_three_photos_are_refused(
    client: Client, valid_data: dict[str, Any]
) -> None:
    """The form limits photos so uploads stay small."""
    valid_data["photos"] = [photo(f"{n}.jpg") for n in range(4)]

    response = client.post(reverse("user_reports:new"), valid_data)

    assert response.status_code == 200
    assert "Add up to 3 photos." in response.content.decode()
    assert not UserReport.objects.exists()


def test_files_that_are_not_images_are_refused(
    client: Client, valid_data: dict[str, Any]
) -> None:
    """Only image files can be attached."""
    valid_data["photos"] = [SimpleUploadedFile("notes.txt", b"not an image")]

    client.post(reverse("user_reports:new"), valid_data)

    assert not UserReport.objects.exists()


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ("latitude", "Put a pin on the map where the problem is."),
        ("description", "This field is required."),
    ],
)
def test_what_and_where_are_required(
    client: Client, valid_data: dict[str, Any], field: str, message: str
) -> None:
    """A report needs a description and a pin."""
    del valid_data[field]

    response = client.post(reverse("user_reports:new"), valid_data)

    assert message in response.content.decode()
    assert not UserReport.objects.exists()


def test_short_descriptions_are_refused(
    client: Client, valid_data: dict[str, Any]
) -> None:
    """A few characters aren't enough for an officer to go on."""
    valid_data["description"] = "pothole"

    response = client.post(reverse("user_reports:new"), valid_data)

    assert "at least 10 characters" in response.content.decode()


def test_updates_need_an_email_or_phone(
    client: Client, valid_data: dict[str, Any]
) -> None:
    """Asking for updates without contact details is caught on the form."""
    valid_data["wants_updates"] = "on"

    response = client.post(reverse("user_reports:new"), valid_data)
    assert "Add an email address or phone number" in response.content.decode()

    valid_data["phone"] = "07700 900123"
    client.post(reverse("user_reports:new"), valid_data)
    assert UserReport.objects.get().wants_updates


def test_database_also_requires_contact_for_updates(pothole_type: IssueType) -> None:
    """The rule holds even for reports saved outside the form."""
    with pytest.raises(IntegrityError):
        UserReport.objects.create(
            issue_type=pothole_type,
            description="No way to send these updates",
            latitude=52,
            longitude=-1,
            wants_updates=True,
        )


@pytest.mark.django_db
def test_thanks_page_without_a_report_goes_back_to_the_form(client: Client) -> None:
    """The thanks page only shows the report this browser just sent."""
    response = client.get(reverse("user_reports:thanks"))

    assert response.headers["Location"] == reverse("user_reports:new")


def test_officers_see_the_first_report_on_their_job(
    make_job: Callable[..., Job],
    make_employee: Callable[..., Employee],
    client: Client,
) -> None:
    """The officer's job page shows what the first resident wrote."""
    from employees.dispatch import assign_work
    from employees.job_models import JobStatus

    job = make_job()
    job.transition_to(JobStatus.objects.get(code="TRIAGED"))
    officer = make_employee("priya")
    assign_work(job, officer, case_officer=True, dispatcher=None)
    for text in ("First: pothole by the bus stop", "Second: still there"):
        UserReport.objects.create(
            job=job,
            issue_type=job.issue_type,
            description=text,
            latitude=job.latitude,
            longitude=job.longitude,
        )
    client.force_login(officer.user)

    content = client.get(reverse("employees:my_job", args=[job.pk])).content.decode()

    assert "First: pothole by the bus stop" in content
    assert "Second: still there" not in content


@pytest.mark.django_db
def test_the_form_has_a_new_one_time_id_each_time(client: Client) -> None:
    """Each fresh form carries its own hidden ID."""
    first = client.get(reverse("user_reports:new")).context["form"]
    second = client.get(reverse("user_reports:new")).context["form"]

    assert first["submission_id"].value() != second["submission_id"].value()


def test_sending_the_same_form_twice_makes_one_report(
    client: Client, valid_data: dict[str, Any]
) -> None:
    """A double click shows the first report again instead of making another."""
    valid_data["submission_id"] = str(uuid.uuid4())

    first = client.post(reverse("user_reports:new"), valid_data)
    second = client.post(reverse("user_reports:new"), valid_data)

    assert first["Location"] == second["Location"] == reverse("user_reports:thanks")
    report = UserReport.objects.get()
    assert str(report.submission_id) == valid_data["submission_id"]
    assert client.session[views.LAST_REFERENCE_KEY] == report.reference


def test_a_new_form_makes_a_new_report(
    client: Client, valid_data: dict[str, Any]
) -> None:
    """Two forms, two reports, even with the same words."""
    for _ in range(2):
        valid_data["submission_id"] = str(uuid.uuid4())
        client.post(reverse("user_reports:new"), valid_data)

    assert UserReport.objects.count() == 2


def test_a_form_without_an_id_still_sends(
    client: Client, valid_data: dict[str, Any]
) -> None:
    """A page loaded before this change has no ID; it still makes a report."""
    client.post(reverse("user_reports:new"), valid_data)

    assert UserReport.objects.get().submission_id is None


def test_two_sends_at_the_same_moment_make_one_report(
    client: Client, valid_data: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """If both copies get past the first check, the database stops the second."""
    valid_data["submission_id"] = str(uuid.uuid4())
    client.post(reverse("user_reports:new"), valid_data)
    first = UserReport.objects.get()
    # The second copy's first look happens before the first copy is saved.
    looks = iter([None])
    real_already_sent = views.already_sent
    monkeypatch.setattr(
        views,
        "already_sent",
        lambda request: next(looks, real_already_sent(request)),
    )

    response = client.post(reverse("user_reports:new"), valid_data)

    assert response["Location"] == reverse("user_reports:thanks")
    assert UserReport.objects.get() == first
