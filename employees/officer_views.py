"""Phone screens for officers doing the work on site."""

from typing import Any

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from user_reports.models import UserReportPhoto

from . import field_work, geo, photo_check, report_summary
from .forms import BeforePhotoForm, CommentForm, ProblemTypeForm
from .job_models import Job, JobComment, VisitPhoto, VisitReport
from .organisation_models import Employee
from .templatetags.fieldops import PRIORITY_COLOURS
from .visit_report import (
    CONFIRMATIONS,
    FURTHER_WORK_OUTCOMES,
    UNFINISHED_OUTCOMES,
    VisitReportForm,
)


class OfficerMixin(LoginRequiredMixin):
    """Restrict a view to signed-in employees and find their profile."""

    request: HttpRequest

    def employee(self) -> Employee:
        """Return the signed-in employee, or refuse access."""
        user = self.request.user
        employee = (
            Employee.objects.filter(user=user).select_related("department").first()
            if user.is_authenticated
            else None
        )
        if employee is None:
            raise PermissionDenied("Only employees can use the field app.")
        return employee

    def job(self, pk: int) -> Job:
        """Return a job the employee is currently on."""
        return get_object_or_404(
            Job.objects.select_related(
                "issue_type__department", "priority", "status"
            ).distinct(),
            pk=pk,
            assignments__employee=self.employee(),
            assignments__unassigned_at__isnull=True,
        )

    def page(self, template: str, context: dict[str, Any]) -> HttpResponse:
        """Render an officer page with what the header and tabs need."""
        return render(
            self.request,
            f"employees/officer/{template}",
            {"employee": self.employee(), **context},
        )


def _map_points(jobs: list[Job]) -> dict[str, Any]:
    """Return what the map script needs: the depot and each stop."""
    lat, lng = geo.depot()
    return {
        "depot": {"lat": lat, "lng": lng, "name": settings.FIELD_DEPOT["name"]},
        "tiles": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
        "stops": [
            {
                "lat": float(job.latitude),
                "lng": float(job.longitude),
                "title": job.issue_type.name,
                "address": job.address,  # type: ignore[attr-defined]
                "colour": PRIORITY_COLOURS.get(job.priority.code, "#64748b"),
                "url": reverse("employees:my_job", args=[job.pk]),
            }
            for job in jobs
        ],
    }


class MyJobsView(OfficerMixin, View):
    """The officer's day: current or next job, the rest, and what's done."""

    def get(self, request: HttpRequest) -> HttpResponse:
        """Show the officer's jobs as a list or on a map."""
        employee = self.employee()
        jobs, current, plan = field_work.day_of_work(employee)
        hero = jobs[0] if jobs else None
        done = list(field_work.reported_today(employee))
        total = len(jobs) + len(done)
        show_map = request.GET.get("show") == "map"
        return self.page(
            "my_jobs.html",
            {
                "tab": "today",
                "hero": hero,
                "is_current": hero is not None and hero is current,
                "rest": jobs[1:],
                "remaining": len(jobs),
                "plan": plan,
                "done": done,
                "total": total,
                "progress": round(100 * len(done) / total) if total else 0,
                "show_map": show_map,
                "map_points": _map_points(jobs) if show_map else None,
            },
        )


class MapView(OfficerMixin, View):
    """All the officer's remaining stops on a map."""

    def get(self, request: HttpRequest) -> HttpResponse:
        """Show the route map."""
        jobs, _, _ = field_work.day_of_work(self.employee())
        return self.page("map.html", {"tab": "map", "map_points": _map_points(jobs)})


class AlertsView(OfficerMixin, View):
    """Messages from managers on the officer's jobs."""

    def get(self, request: HttpRequest) -> HttpResponse:
        """List recent comments others have left on the officer's jobs."""
        employee = self.employee()
        alerts = (
            JobComment.objects.filter(
                job__assignments__employee=employee,
                job__assignments__unassigned_at__isnull=True,
            )
            .exclude(author=employee)
            .select_related("author", "job__issue_type")
            .distinct()
            .order_by("-created_at")[:40]
        )
        return self.page("alerts.html", {"tab": "alerts", "alerts": alerts})


class JobView(OfficerMixin, View):
    """One job: details, next step, and comments to the manager."""

    def render_job(
        self,
        item: Job,
        form: CommentForm | None = None,
        type_form: ProblemTypeForm | None = None,
    ) -> HttpResponse:
        """Show the job page."""
        employee = self.employee()
        jobs, _, _ = field_work.day_of_work(employee)
        planned = next((job for job in jobs if job.pk == item.pk), None)
        job = planned or field_work.with_visit(item, employee)
        comments = list(item.comments.select_related("author"))
        first_report = item.user_reports.order_by("created_at").first()
        return self.page(
            "job.html",
            {
                "job": job,
                "leg": getattr(job, "leg", None),
                "on_site_minutes": geo.ON_SITE_MINUTES,
                "description": first_report.description if first_report else "",
                # Everyone's photos, starting with the first person to report it.
                "residents_photos": UserReportPhoto.objects.filter(
                    user_report__job=item
                ).order_by("user_report__created_at", "uploaded_at", "pk"),
                "from_management": [c for c in comments if c.author_id != employee.pk],
                "mine": [c for c in comments if c.author_id == employee.pk],
                "form": form or CommentForm(),
                "type_form": type_form or ProblemTypeForm(job=item),
                "map_points": _map_points([job]),
            },
        )

    def get(self, request: HttpRequest, pk: int) -> HttpResponse:
        """Show the job."""
        return self.render_job(self.job(pk))

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        """Add a comment, record arriving, or say what an inspection found."""
        item = self.job(pk)
        employee = self.employee()
        if "arrive" in request.POST:
            try:
                field_work.arrive(item, employee)
            except ValidationError as error:
                messages.error(request, " ".join(error.messages))
                return redirect("employees:my_job", pk=item.pk)
            return redirect("employees:before_photo", pk=item.pk)

        if "set_type" in request.POST:
            return self.set_type(item, employee)

        form = CommentForm(request.POST)
        if not form.is_valid():
            return self.render_job(item, form)
        field_work.add_comment(item, employee, form.cleaned_data["content"])
        messages.success(request, "Comment sent to your manager.")
        return redirect("employees:my_job", pk=item.pk)

    def set_type(self, item: Job, employee: Employee) -> HttpResponse:
        """Record what the officer found the problem to be."""
        form = ProblemTypeForm(self.request.POST, job=item)
        if not form.is_valid():
            return self.render_job(item, type_form=form)
        issue_type = form.cleaned_data["issue_type"]
        try:
            field_work.set_problem_type(item, employee, issue_type)
        except ValidationError as error:
            messages.error(self.request, " ".join(error.messages))
        else:
            messages.success(self.request, f"Problem type set to {issue_type}.")
        return redirect("employees:my_job", pk=item.pk)


class BeforePhotoView(OfficerMixin, View):
    """Photograph the site as found, then start work."""

    def visit(self, pk: int) -> VisitReport:
        """Return the visit's draft report, recording arrival if needed."""
        item = self.job(pk)
        try:
            return field_work.arrive(item, self.employee())
        except ValidationError as error:
            raise PermissionDenied(" ".join(error.messages)) from error

    def render_page(
        self, report: VisitReport, form: BeforePhotoForm | None = None
    ) -> HttpResponse:
        """Show the before photo step."""
        return self.page(
            "before_photo.html",
            {
                "job": field_work.with_visit(report.job, self.employee()),
                "photos": report.photos.filter(tag=VisitPhoto.Tag.BEFORE),
                "form": form or BeforePhotoForm(),
                "min_reason": field_work.NO_PHOTO_REASON_MIN_LENGTH,
            },
        )

    def get(self, request: HttpRequest, pk: int) -> HttpResponse:
        """Show the before photo step."""
        return self.render_page(self.visit(pk))

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        """Upload a before photo, or start work."""
        report = self.visit(pk)
        employee = self.employee()
        form = BeforePhotoForm(request.POST, request.FILES)
        if not form.is_valid():
            return self.render_page(report, form)
        if form.cleaned_data["photo"]:
            try:
                field_work.add_photo(
                    report,
                    form.cleaned_data["photo"],
                    tag=VisitPhoto.Tag.BEFORE,
                    employee=employee,
                )
            except ValidationError as error:
                form.add_error("photo", error)
                return self.render_page(report, form)
        if "start" not in request.POST:
            return redirect("employees:before_photo", pk=report.job_id)
        try:
            field_work.start_work(
                report,
                employee,
                no_photo_reason=form.cleaned_data["no_photo_reason"],
            )
        except ValidationError as error:
            form.add_error(None, error)
            return self.render_page(report, form)
        messages.success(request, "Before photo saved — work started.")
        return redirect("employees:my_job", pk=report.job_id)


class VisitReportView(OfficerMixin, View):
    """The completion report, saved as a draft every time it is sent."""

    def visit(self, pk: int) -> VisitReport:
        """Return the draft report for work that has started."""
        item = self.job(pk)
        report = field_work.draft_report(item, self.employee())
        if item.status.code != "IN_PROGRESS" or report is None:
            raise PermissionDenied("Start the work before reporting on it.")
        return report

    def render_page(
        self,
        report: VisitReport,
        form: VisitReportForm | None = None,
        errors: list[str] | None = None,
    ) -> HttpResponse:
        """Show the report form."""
        form = form or VisitReportForm(instance=report)
        return self.page(
            "report.html",
            {
                "job": field_work.with_visit(report.job, self.employee()),
                "report": report,
                "form": form,
                "outcomes": VisitReport.Outcome.choices,
                "further_outcomes": [str(value) for value in FURTHER_WORK_OUTCOMES],
                "unfinished_outcomes": [str(value) for value in UNFINISHED_OUTCOMES],
                "confirmations": [
                    (name, label, form[name].value()) for name, label in CONFIRMATIONS
                ],
                "photos": report.photos.all(),
                "has_before_photo": report.has_before_photo(),
                "errors": errors or [],
            },
        )

    def get(self, request: HttpRequest, pk: int) -> HttpResponse:
        """Show the report form."""
        return self.render_page(self.visit(pk))

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        """Save the draft, add a photo, or submit the report."""
        report = self.visit(pk)
        employee = self.employee()
        form = VisitReportForm(request.POST, request.FILES, instance=report)
        if not form.is_valid():
            return self.render_page(report, form)
        report = form.save()
        if form.cleaned_data["photo"]:
            try:
                field_work.add_photo(
                    report,
                    form.cleaned_data["photo"],
                    tag=(
                        VisitPhoto.Tag.BEFORE
                        if request.POST.get("photo_tag") == VisitPhoto.Tag.BEFORE
                        else VisitPhoto.Tag.AFTER
                    ),
                    employee=employee,
                )
            except ValidationError as error:
                return self.render_page(report, form, error.messages)
        if "finish" not in request.POST:
            return redirect("employees:visit_report", pk=report.job_id)
        problems = form.problems(report) or list(report.submission_errors().values())
        if problems:
            return self.render_page(report, form, problems)
        # Write the case note and let the officer check it before submitting.
        report.ai_summary = report_summary.plain_summary(report)
        report.save(update_fields=("ai_summary",))
        request.session[_summary_key(report)] = True
        return redirect("employees:visit_summary", pk=report.job_id)


def _summary_key(report: VisitReport) -> str:
    return f"visit_summary_{report.pk}"


class VisitSummaryView(VisitReportView):
    """The officer checks the drafted case note, then approves and submits."""

    def render_summary(
        self, report: VisitReport, text: str, errors: list[str]
    ) -> HttpResponse:
        """Show the drafted summary for checking."""
        return self.page(
            "summary.html",
            {
                "job": field_work.with_visit(report.job, self.employee()),
                "report": report,
                "text": text,
                "errors": errors,
            },
        )

    def drafted(self, report: VisitReport) -> bool:
        """Return whether the officer has been given a summary to check."""
        return bool(
            self.request.session.get(_summary_key(report)) and report.ai_summary
        )

    def get(self, request: HttpRequest, pk: int) -> HttpResponse:
        """Show the drafted summary."""
        report = self.visit(pk)
        if not self.drafted(report):
            return redirect("employees:visit_report", pk=pk)
        return self.render_summary(report, report.ai_summary, [])

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        """Approve the summary and submit the report."""
        report = self.visit(pk)
        if not self.drafted(report):
            return redirect("employees:visit_report", pk=pk)
        text = request.POST.get("summary", "")
        try:
            field_work.submit_report_with_summary(report, self.employee(), text)
        except ValidationError as error:
            return self.render_summary(report, text, error.messages)
        request.session.pop(_summary_key(report), None)
        # Advisory only: a failed check still leaves the report submitted.
        photo_check.check_photos(report)
        messages.success(request, "Report submitted.")
        return redirect("employees:my_jobs")
