"""URL configuration for residents' reports.

``user_reports:home`` is the public landing page, so the logo, sign-out and
error pages link to it. The report form itself is ``user_reports:new``.
"""

from django.urls import path

from .views import (
    ChatMessageView,
    ChatSendView,
    ChatView,
    HomeView,
    NearbyReportsView,
    NewUserReportView,
    StopUpdatesView,
    ThanksView,
    TrackLookupView,
    TrackView,
)

app_name = "user_reports"

urlpatterns = [
    path("", HomeView.as_view(), name="home"),
    path("report/new/", NewUserReportView.as_view(), name="new"),
    path("report/nearby/", NearbyReportsView.as_view(), name="nearby"),
    path("report/chat/", ChatView.as_view(), name="chat"),
    path("report/chat/message/", ChatMessageView.as_view(), name="chat_message"),
    path("report/chat/send/", ChatSendView.as_view(), name="chat_send"),
    path("report/thanks/", ThanksView.as_view(), name="thanks"),
    path("report/track/", TrackLookupView.as_view(), name="track_lookup"),
    path("report/track/<str:token>/", TrackView.as_view(), name="track"),
    path(
        "report/track/<str:token>/stop/",
        StopUpdatesView.as_view(),
        name="stop_updates",
    ),
]
