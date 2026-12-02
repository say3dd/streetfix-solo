"""Test settings for the project."""

import tempfile
from pathlib import Path

from .development import *

DEBUG = False

SECURE_SSL_REDIRECT = False
WHITENOISE_MANIFEST_STRICT = False

# Tests run on the same PostgreSQL server as development (DATABASE_URL).
# pytest-django creates and drops a separate test_ database there.

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]

# Never call external address lookups or uploads from tests.
REVERSE_GEOCODING = False
PHOTOS_ON_CLOUDINARY = False
PHOTO_CHECK = False
TRIAGE_AI = ""

# Serve static files straight from the source folders, so tests don't need
# collectstatic to have been run first.
STORAGES = {
    **STORAGES,
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}

# Keep photos uploaded by tests out of the real media folder.
MEDIA_ROOT = Path(tempfile.gettempdir()) / "streetfix-test-media"
