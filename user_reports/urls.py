"""URL configuration for residents' reports.

``user_reports:new`` is the public home page, so the logo, sign-out and
error pages link to it.
"""

from django.urls import path

from .views import NewUserReportView, ThanksView

app_name = "user_reports"

urlpatterns = [
    path("", NewUserReportView.as_view(), name="new"),
    path("report/thanks/", ThanksView.as_view(), name="thanks"),
]
