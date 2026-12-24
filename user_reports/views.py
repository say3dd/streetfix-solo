"""Public pages for reporting a problem."""

from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.db import IntegrityError, transaction
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.formats import date_format
from django.utils.timezone import localtime
from django.views import View
from global_login_required import login_not_required

from employees.job_reports import open_jobs_near
from employees.organisation_models import IssueType
from employees.photo_storage import store_photo

from .chat import (
    GREETING,
    MAX_MESSAGE_LENGTH,
    chat_enabled,
    next_turn,
    resident_text,
)
from .forms import ChangeEmailForm, NearbyForm, TrackLookupForm, UserReportForm
from .models import UserReport, UserReportPhoto
from .triage import join_job, triage_report
from .updates import (
    BOOKED_STATUSES,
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
# The chat so far, and the report it has drafted, kept in the session.
CHAT_KEY = "report_chat"
CHAT_DRAFT_KEY = "report_chat_draft"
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
    for issue_type in IssueType.objects.problems().order_by("name", "pk"):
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
            "chat_enabled": chat_enabled(),
        }
        return render(request, self.template_name, context)

    def get(self, request: HttpRequest) -> HttpResponse:
        """Show an empty form, with the problem type chosen if the link gave one.

        Coming from the chat (``?from=chat``), what the resident already told
        the assistant is filled in, so nothing they typed is lost.
        """
        chosen = request.GET.get("type", "")
        initial: dict[str, Any] = (
            {"issue_type": int(chosen)} if chosen.isdigit() else {}
        )
        if request.GET.get("from") == "chat":
            draft = request.session.get(CHAT_DRAFT_KEY) or {}
            initial.update(
                {
                    "description": draft.get("description", ""),
                    "location_text": draft.get("location_text", ""),
                    "issue_type": draft.get("issue_type"),
                }
            )
        return self.page(request, UserReportForm(initial=initial))

    def post(self, request: HttpRequest) -> HttpResponse:
        """Save the report and its photos, then show the reference."""
        form = UserReportForm(request.POST, request.FILES)
        return submit_report(request, form, self.page)


@method_decorator(login_not_required, name="dispatch")
class NearbyReportsView(View):
    """Problems already reported near the resident's pin, as JSON.

    Anyone can ask, so it only says what kind of problem, how far away, since
    when and how it's going: never what residents wrote or who they are. The
    pin is posted so it stays out of web addresses and logs.
    """

    def post(self, request: HttpRequest) -> JsonResponse:
        """List the open jobs near the pin, closest first."""
        form = NearbyForm(request.POST)
        if not form.is_valid():
            return JsonResponse({"error": "Put a pin on the map first."}, status=400)
        found = open_jobs_near(
            form.cleaned_data["latitude"],
            form.cleaned_data["longitude"],
            form.cleaned_data["issue_type"],
        )
        problems = [
            {
                "id": item.job.pk,
                "type": item.job.issue_type.name,
                "metres": item.metres,
                "since": date_format(localtime(item.job.created_at), "j F"),
                "booked": item.job.status.code in BOOKED_STATUSES,
            }
            for item in found[: settings.NEARBY_JOBS_SHOWN]
        ]
        return JsonResponse({"problems": problems})


def submit_report(
    request: HttpRequest,
    form: UserReportForm,
    show_errors: Callable[[HttpRequest, UserReportForm], HttpResponse],
    channel: str = UserReport.Channel.FORM,
) -> HttpResponse:
    """Save a sent report and its photos, triage it, and show the reference.

    A form sent again (a double click, say) shows the report it already
    made instead of making another.
    """
    earlier = already_sent(request)
    if earlier is not None:
        return show_reference(request, earlier)
    if not form.is_valid():
        return show_errors(request, form)
    photos = [read_upload(image) for image in form.cleaned_data["photos"]]
    form.instance.channel = channel
    form.instance.submission_id = form.cleaned_data["submission_id"]
    try:
        report = save_report(form)
    except ValidationError as error:
        form.add_error("photos", error)
        return show_errors(request, form)
    except IntegrityError:
        # The same form, sent twice at the same moment: the other copy won.
        earlier = already_sent(request)
        if earlier is None:
            raise
        return show_reference(request, earlier)
    # After saving, so a slow or missing AI model never loses a report.
    same_as = form.cleaned_data["same_as"]
    if same_as is not None:
        join_job(report, same_as, photos)
    else:
        triage_report(report, photos)
    return show_reference(request, report)


def already_sent(request: HttpRequest) -> UserReport | None:
    """Return the report this same form already made, if it was sent before."""
    try:
        submission_id = UUID(str(request.POST.get("submission_id", "")))
    except ValueError:
        return None
    return UserReport.objects.filter(submission_id=submission_id).first()


def show_reference(request: HttpRequest, report: UserReport) -> HttpResponse:
    """Send the resident to the page with their report's reference."""
    request.session[LAST_REFERENCE_KEY] = report.reference
    return redirect("user_reports:thanks")


@method_decorator(login_not_required, name="dispatch")
class ChatView(View):
    """Report a problem by chatting with an assistant."""

    def get(self, request: HttpRequest) -> HttpResponse:
        """Start a new chat, or send people to the form if there's no AI."""
        if not chat_enabled():
            return redirect("user_reports:new")
        request.session[CHAT_KEY] = [{"role": "assistant", "text": GREETING}]
        request.session.pop(CHAT_DRAFT_KEY, None)
        context = {
            "greeting": GREETING,
            "issue_types": IssueType.objects.problems().order_by("name"),
            "map_centre": settings.FIELD_DEPOT,
            "max_length": MAX_MESSAGE_LENGTH,
            "submission_id": uuid4(),
        }
        return render(request, "user_reports/chat.html", context)


@method_decorator(login_not_required, name="dispatch")
class ChatMessageView(View):
    """One message from the resident; answers with the assistant's reply as JSON."""

    def post(self, request: HttpRequest) -> JsonResponse:
        """Add the message to the chat and ask the assistant what to say next."""
        chat = request.session.get(CHAT_KEY)
        if not chat_enabled() or not chat:
            return JsonResponse({"error": "start_again"}, status=409)
        text = " ".join(request.POST.get("message", "").split())
        if not text:
            return JsonResponse({"error": "empty"}, status=400)
        if len(text) > MAX_MESSAGE_LENGTH:
            return JsonResponse({"error": "too_long"}, status=400)
        key = f"chat-messages:{client_address(request)}"
        sent = cache.get(key, 0)
        if sent >= settings.CHAT_MESSAGES_PER_HOUR:
            return JsonResponse({"error": "too_many"}, status=429)
        cache.set(key, sent + 1, timeout=60 * 60)

        chat = [*chat, {"role": "user", "text": text}]
        turn = next_turn(chat)
        if turn is None:
            # Keep what they said, so the form can start from it.
            request.session[CHAT_DRAFT_KEY] = {
                "description": resident_text(chat),
                "location_text": "",
                "issue_type": None,
            }
            # Django doesn't save the session for 5xx responses by itself.
            request.session.save()
            return JsonResponse(
                {
                    "error": "unavailable",
                    "form_url": f"{reverse('user_reports:new')}?from=chat",
                },
                status=503,
            )
        chat.append({"role": "assistant", "text": turn.reply})
        request.session[CHAT_KEY] = chat
        data = turn.as_json()
        request.session[CHAT_DRAFT_KEY] = data["draft"]
        return JsonResponse(data)


@method_decorator(login_not_required, name="dispatch")
class ChatSendView(View):
    """The chat's summary card: save the report like the form does."""

    def show_errors(self, request: HttpRequest, form: UserReportForm) -> HttpResponse:
        """Show anything that needs fixing on the ordinary form."""
        messages.warning(
            request,
            "Nearly there. Please check the highlighted parts, and add your "
            "photos again if you had any.",
        )
        return render(
            request,
            "user_reports/new.html",
            {"form": form, "map_centre": settings.FIELD_DEPOT},
        )

    def post(self, request: HttpRequest) -> HttpResponse:
        """Save the report and its photos, then show the reference."""
        form = UserReportForm(request.POST, request.FILES)
        response = submit_report(
            request, form, self.show_errors, channel=UserReport.Channel.AI_CHAT
        )
        if form.is_valid():
            request.session.pop(CHAT_KEY, None)
            request.session.pop(CHAT_DRAFT_KEY, None)
        return response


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
