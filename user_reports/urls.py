"""URL configuration for residents' reports.

``user_reports:home`` is the public landing page, so the logo, sign-out and
error pages link to it. The report form itself is ``user_reports:new``.
"""

from django.urls import path

from .views import HomeView, NewUserReportView, ThanksView

app_name = "user_reports"

urlpatterns = [
    path("", HomeView.as_view(), name="home"),
    path("report/new/", NewUserReportView.as_view(), name="new"),
    path("report/thanks/", ThanksView.as_view(), name="thanks"),
]
