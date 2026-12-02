"""Public pages for reporting a problem."""

from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views import View
from global_login_required import login_not_required

from employees.organisation_models import IssueType
from employees.photo_storage import store_photo

from .forms import UserReportForm
from .models import UserReport, UserReportPhoto
from .triage import triage_report

LAST_REFERENCE_KEY = "last_user_report"


@method_decorator(login_not_required, name="dispatch")
class HomeView(View):
    """The public landing page: what the site is for and where to start."""

    def get(self, request: HttpRequest) -> HttpResponse:
        """Show the landing page with the kinds of problem people can report."""
        return render(
            request, "user_reports/home.html", {"issue_types": reportable_types()}
        )


def reportable_types() -> list[IssueType]:
    """Return one issue type per name, so departments sharing a name show once."""
    seen: dict[str, IssueType] = {}
    for issue_type in IssueType.objects.order_by("name", "pk"):
        seen.setdefault(issue_type.name, issue_type)
    return list(seen.values())


@method_decorator(login_not_required, name="dispatch")
class NewUserReportView(View):
    """The report form."""

    template_name = "user_reports/new.html"

    def page(self, request: HttpRequest, form: UserReportForm) -> HttpResponse:
        """Show the form, centred on the council's area."""
        context: dict[str, Any] = {
            "form": form,
            "map_centre": settings.FIELD_DEPOT,
        }
        return render(request, self.template_name, context)

    def get(self, request: HttpRequest) -> HttpResponse:
        """Show an empty form, with the problem type chosen if the link gave one."""
        chosen = request.GET.get("type", "")
        initial = {"issue_type": int(chosen)} if chosen.isdigit() else {}
        return self.page(request, UserReportForm(initial=initial))

    def post(self, request: HttpRequest) -> HttpResponse:
        """Save the report and its photos, then show the reference."""
        form = UserReportForm(request.POST, request.FILES)
        if not form.is_valid():
            return self.page(request, form)
        photos = [read_upload(image) for image in form.cleaned_data["photos"]]
        try:
            report = save_report(form)
        except ValidationError as error:
            form.add_error("photos", error)
            return self.page(request, form)
        # After saving, so a slow or missing AI model never loses a report.
        triage_report(report, photos)
        request.session[LAST_REFERENCE_KEY] = report.reference
        return redirect("user_reports:thanks")


def read_upload(image: UploadedFile[Any]) -> bytes:
    """Return an upload's bytes and rewind it for storage."""
    data: bytes = bytes(image.read())
    image.seek(0)
    return data


@transaction.atomic
def save_report(form: UserReportForm) -> UserReport:
    """Save a valid form's report and upload its photos."""
    report: UserReport = form.save()
    for image in form.cleaned_data["photos"]:
        UserReportPhoto.objects.create(
            user_report=report,
            image_url=store_photo(f"report-photos/{report.reference}", image),
        )
    return report


@method_decorator(login_not_required, name="dispatch")
class ThanksView(View):
    """Confirm the report and give the resident their reference."""

    def get(self, request: HttpRequest) -> HttpResponse:
        """Show the reference of the report this browser just sent."""
        reference = request.session.get(LAST_REFERENCE_KEY)
        report = UserReport.objects.filter(reference=reference).first()
        if report is None:
            return HttpResponseRedirect(reverse("user_reports:new"))
        return render(request, "user_reports/thanks.html", {"report": report})
