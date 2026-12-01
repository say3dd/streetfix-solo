"""Save uploaded photos for officers' visits and residents' reports."""

import uuid
from pathlib import Path
from typing import Any

import cloudinary.exceptions
import cloudinary.uploader
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import UploadedFile


def store_photo(folder: str, image: UploadedFile[Any]) -> str:
    """Save a photo under ``folder`` and return its URL.

    Photos go to Cloudinary when it is set up, so they survive deploys;
    otherwise they are saved locally, which is enough for development.
    """
    if settings.PHOTOS_ON_CLOUDINARY:
        try:
            result = cloudinary.uploader.upload(
                image,
                folder=f"streetfix/{folder}",
                resource_type="image",
            )
        except cloudinary.exceptions.Error as error:
            raise ValidationError(
                "The photo could not be uploaded. Try again."
            ) from error
        return str(result["secure_url"])
    suffix = Path(image.name or "").suffix.lower() or ".jpg"
    name = default_storage.save(f"{folder}/{uuid.uuid4().hex}{suffix}", image)
    return default_storage.url(name)
