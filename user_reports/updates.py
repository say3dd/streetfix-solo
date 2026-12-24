"""Keep residents up to date on their reports.

Residents only hear about the steps they care about, not every internal
status change:

* Received: we've got the report (or already knew about the problem).
* Booked in: an officer has been given the job.
* Done: the job is closed after the work was checked.
* Closed without a fix: the report was turned away or the job cancelled.

Each step is emailed at most once per report, and only ever forwards, so a
job moving back a step (an officer taken off it, say) sends nothing.
Sending happens after the change is saved, and a failure is only logged:
an email problem never stops staff updating a job.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from employees.job_models import Job, VisitReport

from .models import UpdateEmail, UserReport

logger = logging.getLogger(__name__)

Stage = UpdateEmail.Stage

BOOKED_STATUSES = frozenset(
    {
        "ASSIGNED",
        "IN_PROGRESS",
        "AWAITING_INFORMATION",
        "AWAITING_PARTS",
        "ON_HOLD",
        "RESOLVED",
    }
)
# How far along each step is. Done and closed are both the end.
STAGE_RANK = {Stage.RECEIVED: 0, Stage.BOOKED: 1, Stage.DONE: 2, Stage.CLOSED: 2}


def stage_of(report: UserReport) -> UpdateEmail.Stage:
    """Return the step the resident would see for this report now."""
    if report.triage == UserReport.Triage.REJECTED:
        return Stage.CLOSED
    job = report.job
    if job is None:
        return Stage.RECEIVED
    code = job.status.code
    if code == "CANCELLED":
        return Stage.CLOSED
    if code == "CLOSED":
        return Stage.DONE
    if code in BOOKED_STATUSES:
        return Stage.BOOKED
    return Stage.RECEIVED


def closed_reason(report: UserReport) -> str:
    """Return why the report was closed without a fix, in a few words."""
    if report.rejection_reason is not None:
        return report.rejection_reason.label
    if report.job is not None and report.job.cancellation_reason is not None:
        return report.job.cancellation_reason.label
    return ""


def outcome_of(job: Job | None) -> str:
    """Return the outcome of the job's last submitted visit, if any."""
    if job is None:
        return ""
    visit = (
        job.visit_reports.filter(submitted_at__isnull=False)
        .order_by("-submitted_at")
        .first()
    )
    return visit.outcome if visit is not None else ""


def track_url(report: UserReport) -> str:
    """Return the full tracking link for the report."""
    path = reverse("user_reports:track", args=[report.tracking_token])
    return f"{settings.SITE_URL}{path}"


def stop_url(report: UserReport) -> str:
    """Return the full link that stops update emails for the report."""
    path = reverse("user_reports:stop_updates", args=[report.tracking_token])
    return f"{settings.SITE_URL}{path}"


def gets_emails(report: UserReport) -> bool:
    """Return whether the resident asked for updates and gave an email."""
    return bool(report.wants_updates and report.email)


def notify_report(report: UserReport) -> UpdateEmail | None:
    """Email the resident if their report has reached a step they haven't had."""
    report.refresh_from_db()
    if not gets_emails(report):
        return None
    stage = stage_of(report)
    sent = set(report.update_emails.values_list("stage", flat=True))
    if any(STAGE_RANK[Stage(done)] >= STAGE_RANK[stage] for done in sent):
        return None
    try:
        with transaction.atomic():
            record = UpdateEmail.objects.create(
                user_report=report, stage=stage, sent_to=report.email
            )
    except IntegrityError:
        # Another request is already sending this step.
        return None
    try:
        build_email(report, stage, first=not sent).send()
    except Exception:  # noqa: BLE001 - any email failure must not break the job.
        logger.exception("Couldn't send the %s email for %s", stage, report)
        record.delete()
        return None
    return record


def notify_job(job_id: int) -> None:
    """Email everyone whose report is on this job about its new step."""
    for report in UserReport.objects.filter(job_id=job_id):
        notify_report(report)


def notify_after_save(report: UserReport) -> None:
    """Email the resident once the current transaction has been saved."""
    transaction.on_commit(lambda: notify_report(report))


def build_email(
    report: UserReport, stage: UpdateEmail.Stage, *, first: bool
) -> EmailMultiAlternatives:
    """Return the update email, as plain text with an HTML copy."""
    context = email_context(report, stage, first=first)
    text = render_to_string("user_reports/email/update.txt", context)
    html = render_to_string("user_reports/email/update.html", context)
    message = EmailMultiAlternatives(
        subject=str(context["subject"]),
        body=text,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[report.email],
    )
    message.attach_alternative(html, "text/html")
    return message


@dataclass(frozen=True)
class Wording:
    """What an update email or the tracking page says about a step."""

    subject: str
    headline: str
    detail: str


def wording(
    report: UserReport, stage: UpdateEmail.Stage, *, first: bool = False
) -> Wording:
    """Return the words for a step, in plain English."""
    ref = report.reference
    already_known = report.triage == UserReport.Triage.ADDED_TO_JOB
    if stage == Stage.RECEIVED:
        detail = (
            "Other people have reported this too, so it's already on our list."
            if already_known
            else "We'll let you know when someone is booked in to fix it."
        )
        return Wording(f"We've got your report {ref}", "We've got your report", detail)
    if stage == Stage.BOOKED:
        detail = "One of our officers has been given the job."
        if first and already_known:
            detail = "We already knew about this problem, and it's booked in."
        return Wording(f"Your report {ref} is booked in", "It's booked in", detail)
    if stage == Stage.DONE:
        outcome = outcome_of(report.job)
        if outcome == VisitReport.Outcome.NO_FAULT_FOUND:
            return Wording(
                f"Your report {ref} has been checked",
                "We've checked it",
                "An officer visited and found no fault, so we've closed the job.",
            )
        return Wording(
            f"Your report {ref} has been fixed",
            "It's fixed",
            "The work is done and has been checked. Thanks for telling us.",
        )
    reason = closed_reason(report)
    detail = "We've closed this report without doing any work."
    if reason:
        detail = f"{detail} Reason: {reason}."
    return Wording(f"Your report {ref} has been closed", "It's been closed", detail)


def email_context(
    report: UserReport, stage: UpdateEmail.Stage, *, first: bool
) -> dict[str, object]:
    """Return what the update email templates need."""
    words = wording(report, stage, first=first)
    return {
        "report": report,
        "subject": words.subject,
        "headline": words.headline,
        "detail": words.detail,
        "first": first,
        "track_url": track_url(report),
        "stop_url": stop_url(report),
        "site_name": settings.SITE_NAME,
        "issue_type": issue_type_name(report),
    }


def issue_type_name(report: UserReport) -> str:
    """Return the problem type to show the resident."""
    if report.job is not None and not report.job.is_unidentified:
        return report.job.issue_type.name
    if report.issue_type is not None:
        return report.issue_type.name
    return "Problem type to be confirmed"


@dataclass(frozen=True)
class Step:
    """One stop on the tracking page's journey."""

    label: str
    done: bool
    when: datetime | None = None
    note: str = ""
    # The latest stop reached, which the page highlights.
    current: bool = False
    # Whether the line on to the next stop is travelled, so drawn in colour.
    line_done: bool = False
    closed: bool = False


def steps(report: UserReport) -> list[Step]:
    """Return the stops on the report's journey, in order."""
    stage = stage_of(report)
    rank = STAGE_RANK[stage]
    job = report.job
    already_known = report.triage == UserReport.Triage.ADDED_TO_JOB
    received_note = (
        "Others had reported this too, so it was already on our list."
        if already_known
        else "We've got your report and sent it to the right team."
    )
    if stage == Stage.CLOSED:
        ended = job.ended_at if job is not None and job.ended_at else report.triaged_at
        return [
            Step("Received", True, report.created_at, received_note, line_done=True),
            Step(
                "Closed",
                True,
                ended,
                wording(report, stage).detail,
                current=True,
                closed=True,
            ),
        ]
    booked_at = None
    if job is not None:
        change = (
            job.status_history.filter(new_status__code__in=BOOKED_STATUSES)
            .order_by("changed_at")
            .first()
        )
        booked_at = change.changed_at if change is not None else None
    no_fault = (
        stage == Stage.DONE and outcome_of(job) == VisitReport.Outcome.NO_FAULT_FOUND
    )
    return [
        Step(
            "Received",
            True,
            report.created_at,
            received_note,
            current=rank == 0,
            line_done=rank >= 1,
        ),
        Step(
            "Booked in",
            rank >= 1,
            booked_at if rank >= 1 else None,
            "An officer has been given the job."
            if rank >= 1
            else "Next, we'll give the job to one of our officers.",
            current=rank == 1,
            line_done=rank >= 2,
        ),
        Step(
            "Checked" if no_fault else "Fixed",
            rank >= 2,
            job.ended_at if rank >= 2 and job is not None else None,
            wording(report, stage).detail
            if rank >= 2
            else "Once the work is done and checked, we'll close the job.",
            current=rank == 2,
        ),
    ]


def closed_at(report: UserReport) -> datetime | None:
    """Return when the report was finished with, or ``None`` while it is open."""
    stage = stage_of(report)
    if STAGE_RANK[stage] < 2:
        return None
    if report.job is not None and report.job.ended_at is not None:
        return report.job.ended_at
    return report.triaged_at


def is_expired(report: UserReport) -> bool:
    """Return whether the report closed so long ago that its link has stopped."""
    ended = closed_at(report)
    if ended is None:
        return False
    return ended < timezone.now() - timedelta(days=settings.REPORT_RETENTION_DAYS)


def stop_updates(report: UserReport) -> None:
    """Forget the report's email address, so no more updates go to it."""
    report.email = ""
    report.wants_updates = bool(report.phone)
    report.save(update_fields=("email", "wants_updates"))
    report.update_emails.update(sent_to="")


def change_email(report: UserReport, email: str) -> None:
    """Send updates to a corrected address, starting again with the latest step."""
    report.email = email
    report.wants_updates = True
    report.save(update_fields=("email", "wants_updates"))
    report.update_emails.all().delete()
    notify_report(report)
