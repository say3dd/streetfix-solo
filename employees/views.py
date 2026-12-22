"""Views for the employees application.

This module contains views for employee management,
dashboards, and related functionality.
"""

from typing import Any

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.contrib.auth.models import AnonymousUser, User
from django.contrib.auth.views import LoginView
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View
from django.views.generic import TemplateView

from user_reports.triage import needs_review

from . import approval, geo, job_reports
from .analytics import DEFAULT_PERIOD, PERIODS, analytics, preset_days
from .dispatch import (
    NOT_YET_TRIAGED,
    assign_work,
    dispatchable_work,
    narrow_work,
    remove_from_work,
)
from .forms import (
    AnalyticsFilterForm,
    AssignWorkForm,
    DispatchFilterForm,
    RemoveFromWorkForm,
)
from .individual import open_jobs, route_points, statistics, visit_outcomes, visits
from .job_models import Job, JobAssignment
from .organisation_models import Employee
from .overview import (
    STAGE_FILTERS,
    job_flow,
    job_pins,
    needs_attention,
    needs_case_officer_count,
    priority_key,
    status_label,
    urgent_heading,
    urgent_unassigned,
    workforce,
)

# How many of an employee's latest visits their page lists.
RECENT_VISITS = 10


def home_url(user: User | AnonymousUser) -> str | None:
    """Return where a user should land after signing in, if they have a home.

    Managers go to the operations overview and officers to their jobs.
    Administrators who are not employees go to the site admin. Anyone else
    has no particular home, so callers use their own default.
    """
    is_employee = user.is_authenticated and Employee.objects.filter(user=user).exists()
    if is_employee and user.has_perm("employees.add_jobassignment"):
        return reverse("employees:dashboard")
    if is_employee:
        return reverse("employees:my_jobs")
    if user.is_staff:
        return reverse("admin:index")
    return None


class SignInView(LoginView):
    """Sign employees in; managers land on the operations overview."""

    template_name = "registration/login.html"
    redirect_authenticated_user = True

    def get_default_redirect_url(self) -> str:
        """Send managers to the overview and officers to their jobs."""
        return home_url(self.request.user) or reverse("user_reports:home")

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        """Use the site's branding name rather than the host name."""
        context = super().get_context_data(**kwargs)
        context.pop("site_name", None)
        return context


class ManagerMixin(PermissionRequiredMixin):
    """Restrict a view to managers: employees allowed to assign work."""

    permission_required = "employees.add_jobassignment"
    request: HttpRequest

    def manager(self) -> Employee:
        """Return the signed-in employee, or refuse access."""
        user = self.request.user
        employee = (
            Employee.objects.filter(user=user).first()
            if user.is_authenticated
            else None
        )
        if employee is None:
            raise PermissionDenied("Only employees can manage work.")
        return employee

    def shell_context(self, active: str) -> dict[str, Any]:
        """Return what the manager layout's sidebar needs."""
        return {
            "active": active,
            "needs_case_officer": needs_case_officer_count(self.manager().department),
            "needs_review": needs_review(self.manager().department).count(),
        }


class EmployeeDashboardView(ManagerMixin, TemplateView):
    """The manager's operations overview for their department.

    Shows the job flow from triage to closure, who is working on what,
    and the exceptions that need the manager's attention.
    """

    template_name = "employees/dashboard.html"

    def handle_no_permission(self) -> HttpResponseRedirect:
        """Send signed-in staff who are not managers to their own page.

        /employees/ is where the site's Employees link and sign-in lead, so
        officers arriving here are taken to their jobs instead of an error.
        """
        if self.request.user.is_authenticated:
            home = home_url(self.request.user)
            if home and home != self.request.path:
                return redirect(home)
        return super().handle_no_permission()

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        """Gather the department's figures."""
        context = super().get_context_data(**kwargs)
        department = self.manager().department
        attention = needs_attention(department)
        rows = workforce(department)
        pins = job_pins(department)
        context.update(
            self.shell_context("overview"),
            pins=pins,
            priority_key=priority_key(pins),
            pin_types=sorted({pin["type"] for pin in pins}),
            unassigned_pins=sum(1 for pin in pins if pin["unassigned"]),
            department=department,
            urgent=urgent_unassigned(department),
            urgent_heading=urgent_heading(),
            flow=job_flow(department),
            attention=attention,
            attention_total=sum(stage.count for stage in attention),
            workforce=rows,
            working=sum(1 for row in rows if row.working_on is not None),
        )
        return context


class EmployeeView(ManagerMixin, TemplateView):
    """One employee: the jobs they have open, and how their work has gone."""

    template_name = "employees/employee.html"

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        """Gather the employee's jobs, route, statistics and recent visits."""
        context = super().get_context_data(**kwargs)
        employee = get_object_or_404(
            Employee, pk=self.kwargs["pk"], department=self.manager().department
        )
        period = self.request.GET.get("period", "")
        if period not in PERIODS:
            period = ""  # None picked: all their work.
        jobs = open_jobs(employee)
        context.update(
            self.shell_context("overview"),
            employee=employee,
            jobs=jobs,
            points=route_points(jobs),
            period=period,
            periods=[(key, label) for key, (label, _) in PERIODS.items()],
            tiles=statistics(employee, period),
            outcomes=visit_outcomes(employee, period),
            recent_visits=visits(employee)[:RECENT_VISITS],
        )
        return context


class AnalyticsView(ManagerMixin, TemplateView):
    """How the manager's department has been doing over a period.

    Chart.js draws the charts from figures worked out here, so the page
    shows the latest data each time it loads.
    """

    template_name = "employees/analytics.html"

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        """Gather the department's figures for the chosen period."""
        context = super().get_context_data(**kwargs)
        department = self.manager().department
        query = self.request.GET
        form = AnalyticsFilterForm(query or None, department=department)
        period = query.get("period", "")
        if period not in PERIODS:
            period = DEFAULT_PERIOD
        preset = preset_days(period)
        dates = form.dates()
        # The boxes start filled with the preset's dates; sent back unchanged
        # (say, when picking a problem type), the preset still applies.
        if dates == preset:
            dates = None
        figures = analytics(department, period, dates=dates, filters=form.filters())
        if dates is None:
            shown = query.copy()
            shown["start"], shown["end"] = (day.isoformat() for day in preset)
            form = AnalyticsFilterForm(shown, department=department)
        context.update(figures)
        context.update(
            self.shell_context("analytics"),
            department=department,
            periods=[(key, label) for key, (label, _) in PERIODS.items()],
            form=form,
            filtered=dates is not None
            or any(query.get(name) for name in ("issue_type", "priority", "officer")),
        )
        return context


class DispatchListView(ManagerMixin, TemplateView):
    """Department work that needs a case officer, and work already assigned."""

    template_name = "employees/dispatch_list.html"

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        """Split the department's work into unassigned and assigned."""
        context = super().get_context_data(**kwargs)
        dispatcher = self.manager()
        stage = self.request.GET.get("stage", "")
        form = DispatchFilterForm(
            self.request.GET or None, department=dispatcher.department
        )
        jobs = narrow_work(dispatchable_work(dispatcher.department), **form.narrowing())
        if stage in STAGE_FILTERS:
            jobs = jobs.filter(status__code__in=STAGE_FILTERS[stage])
        else:
            stage = ""
        work = list(jobs)
        case_officers = {
            row.job_id: row.employee
            for row in JobAssignment.objects.filter(
                job__in=work,
                is_case_officer=True,
                unassigned_at__isnull=True,
            ).select_related("employee")
        }
        for item in work:
            item.case_officer = case_officers.get(item.pk)  # type: ignore[attr-defined]
        context.update(
            self.shell_context("dispatch"),
            department=dispatcher.department,
            filter_form=form,
            filtered=form.is_filtered(),
            unassigned=[item for item in work if not item.has_case_officer],  # type: ignore[attr-defined]
            assigned=[item for item in work if item.has_case_officer],  # type: ignore[attr-defined]
            assigned_label=status_label("ASSIGNED"),
            stage=stage,
            stage_items=work,
            stage_label=(
                "Paused" if stage == "paused" else status_label(stage.upper())
            ),
        )
        return context


class DispatchDetailView(ManagerMixin, View):
    """Assign, reassign or remove people on one job."""

    template_name = "employees/dispatch_detail.html"

    def job(self, pk: int) -> Job:
        """Return the job if it belongs to the dispatcher's department."""
        return get_object_or_404(
            Job.objects.select_related("issue_type", "priority", "status"),
            pk=pk,
            issue_type__department=self.manager().department,
        )

    def render(
        self,
        job: Job,
        form: AssignWorkForm | None = None,
        review_error: str = "",
    ) -> HttpResponse:
        """Show the job, its team, the assign form and the history."""
        assignments = job.assignments.select_related("employee", "assigned_by")
        current = [row for row in assignments if row.is_open]
        report = approval.latest_report(job)
        awaiting_approval = (
            report is not None and job.status.code == approval.AWAITING_APPROVAL
        )
        return render(
            self.request,
            self.template_name,
            {
                **self.shell_context("dispatch"),
                "job": job,
                "current": current,
                "has_case_officer": any(row.is_case_officer for row in current),
                "support_count": sum(not row.is_case_officer for row in current),
                "history": list(assignments.order_by("-assigned_at", "-pk")),
                "form": form or AssignWorkForm(job=job),
                "can_assign": job.status.code not in NOT_YET_TRIAGED,
                "address": geo.street_address(job),
                "report": report,
                "awaiting_approval": awaiting_approval,
                "review_error": review_error,
                "residents_reports": job_reports.residents_reports(job),
                "nearby_jobs": job_reports.nearby_jobs(job),
                "nearby_radius": settings.NEARBY_JOBS_RADIUS_METRES,
            },
        )

    def get(self, request: HttpRequest, pk: int) -> HttpResponse:
        """Show the dispatch page for a job."""
        return self.render(self.job(pk))

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        """Handle assigning someone or taking them off the job."""
        job = self.job(pk)
        if "remove" in request.POST:
            return self.remove(job)
        if "approve" in request.POST or "send_back" in request.POST:
            return self.review(job)

        form = AssignWorkForm(request.POST, job=job)
        if not form.is_valid():
            return self.render(job, form)
        employee = form.cleaned_data["employee"]
        try:
            assign_work(
                job,
                employee,
                case_officer=form.as_case_officer,
                dispatcher=self.manager(),
                reason=form.cleaned_data["reason"],
            )
        except ValidationError as error:
            form.add_error(None, error)
            return self.render(job, form)
        role = "case officer" if form.as_case_officer else "support"
        messages.success(request, f"{employee} is now {role} on this job.")
        return redirect("employees:dispatch_detail", pk=job.pk)

    def remove(self, job: Job) -> HttpResponse:
        """Take one person off the job."""
        form = RemoveFromWorkForm(self.request.POST)
        if form.is_valid():
            assignment = get_object_or_404(
                JobAssignment,
                pk=form.cleaned_data["assignment"],
                job=job,
                unassigned_at__isnull=True,
            )
            remove_from_work(
                assignment,
                dispatcher=self.manager(),
                reason=form.cleaned_data["reason"],
            )
            messages.success(self.request, f"{assignment.employee} removed from job.")
        return redirect("employees:dispatch_detail", pk=job.pk)

    def review(self, job: Job) -> HttpResponse:
        """Approve the officer's report and close the job, or send it back."""
        note = self.request.POST.get("note", "")
        try:
            if "approve" in self.request.POST:
                approval.approve(job, self.manager(), note=note)
                messages.success(self.request, "Job approved and closed.")
                return redirect("employees:dispatch")
            approval.send_back(job, self.manager(), note=note)
        except ValidationError as error:
            return self.render(job, review_error=" ".join(error.messages))
        messages.success(self.request, "Report sent back to the case officer.")
        return redirect("employees:dispatch_detail", pk=job.pk)
