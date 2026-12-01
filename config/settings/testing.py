"""Test settings for the project."""

import tempfile
from pathlib import Path

from .development import *

DEBUG = False

SECURE_SSL_REDIRECT = False
WHITENOISE_MANIFEST_STRICT = False

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",  # type: ignore[typeddict-item]
    }
}

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]

# Never call external address lookups or uploads from tests.
REVERSE_GEOCODING = False
OFFICER_PHOTOS_ON_CLOUDINARY = False
PHOTO_CHECK = False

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
