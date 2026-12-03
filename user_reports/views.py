"""Public pages for reporting a problem."""

from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views import View
from global_login_required import login_not_required

from employees.organisation_models import IssueType
from employees.photo_storage import store_photo

from .forms import ChangeEmailForm, TrackLookupForm, UserReportForm
from .models import UserReport, UserReportPhoto
from .triage import triage_report
from .updates import (
    change_email,
    gets_emails,
    is_expired,
    issue_type_name,
    stage_of,
    steps,
    stop_updates,
    track_url,
)

LAST_REFERENCE_KEY = "last_user_report"
EMAIL_CHANGES_KEY = "email_changes"
# Corrections allowed per report sent, so the thanks page can't be used
# to email lots of strangers.
MAX_EMAIL_CHANGES = 3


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
    """Confirm the report, give the reference and link, and let them fix the email."""

    def report(self, request: HttpRequest) -> UserReport | None:
        """Return the report this browser just sent, if any."""
        reference = request.session.get(LAST_REFERENCE_KEY)
        return UserReport.objects.filter(reference=reference).first()

    def page(
        self,
        request: HttpRequest,
        report: UserReport,
        form: ChangeEmailForm | None = None,
    ) -> HttpResponse:
        """Show the thanks page."""
        changes = request.session.get(EMAIL_CHANGES_KEY, 0)
        context = {
            "report": report,
            "track_url": track_url(report),
            "gets_emails": gets_emails(report),
            "can_change_email": changes < MAX_EMAIL_CHANGES,
            "form": form or ChangeEmailForm(initial={"email": report.email}),
            "show_form": form is not None or "change" in request.GET,
        }
        return render(request, "user_reports/thanks.html", context)

    def get(self, request: HttpRequest) -> HttpResponse:
        """Show the reference of the report this browser just sent."""
        report = self.report(request)
        if report is None:
            return HttpResponseRedirect(reverse("user_reports:new"))
        return self.page(request, report)

    def post(self, request: HttpRequest) -> HttpResponse:
        """Send updates to a corrected email address."""
        report = self.report(request)
        if report is None:
            return HttpResponseRedirect(reverse("user_reports:new"))
        changes = request.session.get(EMAIL_CHANGES_KEY, 0)
        if changes >= MAX_EMAIL_CHANGES:
            return self.page(request, report)
        form = ChangeEmailForm(request.POST)
        if not form.is_valid():
            return self.page(request, report, form)
        request.session[EMAIL_CHANGES_KEY] = changes + 1
        change_email(report, form.cleaned_data["email"])
        return redirect("user_reports:thanks")


def client_address(request: HttpRequest) -> str:
    """Return the visitor's IP address, for rate limits."""
    return str(request.META.get("REMOTE_ADDR", "unknown"))


def contact_matches(report: UserReport, contact: str) -> bool:
    """Return whether the email or phone number is the one given with the report."""
    contact = contact.strip()
    if "@" in contact:
        return bool(report.email) and report.email.lower() == contact.lower()
    digits = "".join(c for c in contact if c.isdigit())
    given = "".join(c for c in report.phone if c.isdigit())
    return len(digits) >= 6 and digits == given


@method_decorator(login_not_required, name="dispatch")
class TrackLookupView(View):
    """Find a report by reference, for people without the emailed link."""

    template_name = "user_reports/track_lookup.html"

    def get(self, request: HttpRequest) -> HttpResponse:
        """Show the lookup form."""
        return render(request, self.template_name, {"form": TrackLookupForm()})

    def post(self, request: HttpRequest) -> HttpResponse:
        """Open the report if the reference and contact details match."""
        form = TrackLookupForm(request.POST)
        key = f"track-lookups:{client_address(request)}"
        tries = cache.get(key, 0)
        if tries >= settings.TRACK_LOOKUPS_PER_HOUR:
            form.add_error(None, "Too many tries. Please wait an hour and try again.")
            return render(request, self.template_name, {"form": form}, status=429)
        if not form.is_valid():
            return render(request, self.template_name, {"form": form})
        cache.set(key, tries + 1, timeout=60 * 60)
        report = UserReport.objects.filter(
            reference=form.cleaned_data["reference"]
        ).first()
        if report is None or not contact_matches(report, form.cleaned_data["contact"]):
            form.add_error(
                None,
                "We couldn't find a report with those details. Check the "
                "reference and use the email or phone number you gave us.",
            )
            return render(request, self.template_name, {"form": form})
        return redirect("user_reports:track", token=report.tracking_token)


@method_decorator(login_not_required, name="dispatch")
class TrackView(View):
    """How a report is going, opened from the emailed link."""

    def get(self, request: HttpRequest, token: str) -> HttpResponse:
        """Show the report's steps, without anyone's personal details."""
        report = get_object_or_404(
            UserReport.objects.select_related(
                "job__status", "job__issue_type", "issue_type"
            ),
            tracking_token=token,
        )
        context = {
            "report": report,
            "expired": is_expired(report),
            "stage": stage_of(report),
            "steps": steps(report),
            "issue_type": issue_type_name(report),
            "gets_emails": gets_emails(report),
        }
        return render(request, "user_reports/track.html", context)


@method_decorator(login_not_required, name="dispatch")
class StopUpdatesView(View):
    """Stop update emails, for a resident who's had enough or got them by mistake.

    Stopping needs a button press, because some email systems open every
    link in a message to check it.
    """

    template_name = "user_reports/stop_updates.html"

    def get(self, request: HttpRequest, token: str) -> HttpResponse:
        """Ask the resident to confirm."""
        report = get_object_or_404(UserReport, tracking_token=token)
        return render(request, self.template_name, {"report": report, "done": False})

    def post(self, request: HttpRequest, token: str) -> HttpResponse:
        """Forget the email address and stop the emails."""
        report = get_object_or_404(UserReport, tracking_token=token)
        stop_updates(report)
        return render(request, self.template_name, {"report": report, "done": True})
