"""Template context processors shared by every page."""

from typing import TypedDict

from django.conf import settings
from django.http import HttpRequest


class BrandingContext(TypedDict):
    """Template variables for the site's name and theme."""

    site_name: str
    favicon_url: str
    navbar_brand_icon: str
    theme_css_vars: dict[str, str]


def site_branding(request: HttpRequest) -> BrandingContext:
    """Expose the site name to every template.

    The theme itself comes from ``static/css/theme.css``, so there are no
    per-site colour overrides to add here.
    """
    return {
        "site_name": settings.SITE_NAME,
        "favicon_url": "",
        "navbar_brand_icon": "",
        "theme_css_vars": {},
    }
