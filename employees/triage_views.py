"""Manager pages for the few reports automatic triage couldn't settle.

Most reports are placed on a job automatically (``user_reports.triage``).
These pages list the rest and let a manager pick the problem type, which
sends the report to a job as usual, send someone to look, or turn the report
away.
"""

from typing import Any

from django import forms
from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View
from django.views.generic import TemplateView

from user_reports import triage
from user_reports.models import UserReport

from .job_models import CancellationReason
from .organisation_models import IssueType
from .views import ManagerMixin

REJECTION_CODES = ("OUT_OF_SCOPE", "NOT_MAINTENANCE", "INVALID_REQUEST", "OTHER")


class SetTypeForm(forms.Form):
    """Pick the problem type for a report."""

    issue_type = forms.ModelChoiceField(
        queryset=IssueType.objects.problems().order_by("name"),
        empty_label="Choose a problem type",
        label="Problem type",
    )


class RejectForm(forms.Form):
    """Turn a report away with a reason."""

    reason = forms.ModelChoiceField(
        queryset=CancellationReason.objects.filter(code__in=REJECTION_CODES),
        empty_label="Choose a reason",
        label="Reason",
    )


class TriageListView(ManagerMixin, TemplateView):
    """Reports waiting for a manager, oldest first."""

    template_name = "employees/triage_list.html"

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        """List the department's reports that need a look."""
        context = super().get_context_data(**kwargs)
        department = self.manager().department
        context.update(
            self.shell_context("triage"),
            department=department,
            reports=triage.needs_review(department),
        )
        return context


class TriageDetailView(ManagerMixin, View):
    """One report: what the resident and the check said, and what to do with it."""

    template_name = "employees/triage_detail.html"

    def report(self, pk: int) -> UserReport:
        """Return the report if it is waiting for this manager's department."""
        return get_object_or_404(
            triage.needs_review(self.manager().department).prefetch_related("photos"),
            pk=pk,
        )

    def render(
        self,
        report: UserReport,
        type_form: SetTypeForm | None = None,
        reject_form: RejectForm | None = None,
    ) -> HttpResponse:
        """Show the report with both forms."""
        suggested = report.suggested_issue_type or report.issue_type
        context = {
            **self.shell_context("triage"),
            "report": report,
            "type_form": type_form
            or SetTypeForm(initial={"issue_type": suggested.pk if suggested else None}),
            "reject_form": reject_form or RejectForm(),
        }
        return render(self.request, self.template_name, context)

    def get(self, request: HttpRequest, pk: int) -> HttpResponse:
        """Show the report."""
        return self.render(self.report(pk))

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        """Set the type (and send it to a job), send someone to look, or reject."""
        report = self.report(pk)
        manager = self.manager()
        if "reject" in request.POST:
            reject_form = RejectForm(request.POST)
            if not reject_form.is_valid():
                return self.render(report, reject_form=reject_form)
            triage.reject(report, reject_form.cleaned_data["reason"], manager)
            messages.success(request, f"{report.reference} was rejected.")
            return redirect("employees:triage")

        if "send_to_look" in request.POST:
            job = triage.send_to_look(report, manager)
            messages.success(
                request, f"Job #{job.pk} started. Choose who should take a look."
            )
            return redirect("employees:dispatch_detail", pk=job.pk)

        type_form = SetTypeForm(request.POST)
        if not type_form.is_valid():
            return self.render(report, type_form=type_form)
        triage.review_as(report, type_form.cleaned_data["issue_type"], manager)
        placed = report.job
        assert placed is not None  # noqa: S101 - review_as always sets a job
        verb = (
            "started" if report.triage == UserReport.Triage.NEW_JOB else "was added to"
        )
        messages.success(request, f"{report.reference} {verb} job #{placed.pk}.")
        if placed.issue_type.department_id == manager.department_id:
            return redirect("employees:dispatch_detail", pk=placed.pk)
        return redirect("employees:triage")
