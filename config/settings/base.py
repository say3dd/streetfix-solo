"""Shared configuration elements and global project settings."""

import os
from pathlib import Path

from django.contrib.messages import constants as messages

BASE_DIR = Path(__file__).resolve().parent.parent.parent


# Application definition

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third-party
    "allauth",
    "allauth.account",
    "cloudinary",
    # Local
    "employees",
    "user_reports",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    "global_login_required.GlobalLoginRequiredMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"


# Authentication

AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]

LOGIN_URL = "/auth/login/"
LOGIN_REDIRECT_URL = "/employees/"
ACCOUNT_LOGOUT_REDIRECT_URL = "/"

ACCOUNT_LOGIN_METHODS = ["email"]
ACCOUNT_SIGNUP_FIELDS = [
    "first_name",
    "last_name",
    "email*",
    "username*",
    "password1*",
    "password2*",
]
ACCOUNT_EMAIL_VERIFICATION = "mandatory"
ACCOUNT_ADAPTER = "config.adapters.NoSignupAccountAdapter"

# Signing in twice by accident (a double click) isn't an error.
CSRF_FAILURE_VIEW = "config.error_handlers.csrf_failure"

# Let Allauth and Django admin handle their own authentication,
# rather than applying the project's global login requirement.
PUBLIC_PATHS = [
    r"^/auth/.*",
    r"^/site-admin/.*",
]

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "config.context_processors.site_branding",
            ],
        },
    },
]


# Branding
# The name shown in page titles, the sidebar and the sign-in page.
SITE_NAME = "StreetFix"


# Field work
# Where officers start and end their day, used to estimate travel times.
FIELD_DEPOT = {
    "name": "Council House, Victoria Square",
    "lat": 52.4797,
    "lng": -1.9026,
}
# Look up street addresses for job locations with OpenStreetMap's Nominatim.
REVERSE_GEOCODING = True
GEOCODER_USER_AGENT = "StreetFix field app"
# Store officers' and residents' photos on Cloudinary when it is configured.
PHOTOS_ON_CLOUDINARY = bool(os.environ.get("CLOUDINARY_URL"))
# Ask Claude to compare before and after photos when an API key is set.
PHOTO_CHECK = bool(os.environ.get("ANTHROPIC_API_KEY"))


# Automatic triage
# Check the problem type residents pick with an AI model. TRIAGE_AI is
# "ollama" for a local model, "api" for a hosted one with an OpenAI-style
# chat endpoint (e.g. Google Gemini), or empty for off. Keyword rules are used
# when it is off or the model can't be reached.
TRIAGE_AI = os.environ.get("TRIAGE_AI", "").strip().lower()
TRIAGE_TIMEOUT = float(os.environ.get("TRIAGE_TIMEOUT", "60"))
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "gemma3:4b")
TRIAGE_API_URL = (
    os.environ.get("TRIAGE_API_URL")
    or "https://generativelanguage.googleapis.com/v1beta/openai"
).rstrip("/")
TRIAGE_API_KEY = os.environ.get("TRIAGE_API_KEY", "")
TRIAGE_API_MODEL = os.environ.get("TRIAGE_API_MODEL") or "gemini-3.5-flash-lite"
# Chat reporting uses the same model; this caps messages per IP address.
CHAT_MESSAGES_PER_HOUR = 60
# A report joins an open job of the same type within this many metres.
DUPLICATE_RADIUS_METRES = 50
# A job's priority goes up one level when this many reports are on it.
PRIORITY_BUMP_REPORTS = 3
# The job page lists other open jobs of the same type within this distance,
# which may be the same problem reported from a little further away.
NEARBY_JOBS_RADIUS_METRES = 300
NEARBY_JOBS_SHOWN = 5


# Updates for residents
# Residents who leave an email get a tracking link and an email at each step.
# SITE_URL is where the links in those emails point.
SITE_URL = (os.environ.get("SITE_URL") or "http://localhost:8000").rstrip("/")
DEFAULT_FROM_EMAIL = (
    os.environ.get("DEFAULT_FROM_EMAIL") or "StreetFix <updates@streetfix.test>"
)
# Stops one address being used to flood someone's inbox.
REPORTS_PER_EMAIL_PER_DAY = 5
# Reference lookups allowed per visitor per hour, so references can't be guessed.
TRACK_LOOKUPS_PER_HOUR = 10
# Contact details are deleted, and tracking links stop, this long after a
# report is closed.
REPORT_RETENTION_DAYS = 180


# Password validation
# https://docs.djangoproject.com/en/6.1/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",  # noqa
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",  # noqa
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",  # noqa
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",  # noqa
    },
]


# Internationalization
# https://docs.djangoproject.com/en/6.1/topics/i18n/

LANGUAGE_CODE = "en-gb"

TIME_ZONE = "Europe/London"

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/6.1/howto/static-files/

STATIC_URL = "static/"

STATICFILES_DIRS = [
    BASE_DIR / "static",
]

STATIC_ROOT = BASE_DIR / "staticfiles"

# Uploaded files, such as officers' site photos
MEDIA_URL = "media/"

MEDIA_ROOT = BASE_DIR / "media"

# Production can serve uploads itself when there is no Cloudinary.
SERVE_MEDIA = False


STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

# Security

# Explicit security defaults
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"

# Extended security baseline
SECURE_CONTENT_TYPE_NOSNIFF = True
# OpenStreetMap blocks map tiles requested without a Referer, so send our
# origin (never the full URL) to other sites.
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
X_FRAME_OPTIONS = "DENY"


# Messages

MESSAGE_TAGS = {
    messages.INFO: "primary",
    messages.ERROR: "danger",
}
