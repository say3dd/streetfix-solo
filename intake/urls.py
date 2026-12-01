"""URL configuration for the intake stand-in.

``form_intake`` is the name the rest of the site uses for "home" (logo,
sign-out, error pages), so the rebuilt reporting app can take it over.
"""

from django.urls import path

from .views import HomeView

app_name = "intake"

urlpatterns = [
    path("", HomeView.as_view(), name="form_intake"),
]
