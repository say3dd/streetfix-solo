"""Ask Claude whether the before and after photos show the job was done.

The check only advises the manager: it never changes the job's status, and
if it can't run (no API key, no photos, an API error) the report is
submitted as normal without a verdict. It runs only when PHOTO_CHECK is
on, which it is when ANTHROPIC_API_KEY is set.
"""

import base64
import json
import logging
import mimetypes
from typing import Any

import anthropic
from django.conf import settings
from django.core.files.storage import default_storage

from .work_models import WorkItemPhoto, WorkItemReport

logger = logging.getLogger(__name__)

MODEL = "claude-opus-5-5"

PROMPT = """You are helping a council manager check a street repair.

The job: {job}
The officer's outcome: {outcome}
What the officer says they did: {work_done}

The first photo(s) were taken BEFORE the work and the last photo(s) AFTER it.
Compare them and decide whether the after photos show the problem fixed.

Answer "done" if the after photos clearly show the problem fixed, "not_done"
if they show the problem still there or a different place, and "unsure" if
the photos are too unclear to tell. Give a one or two sentence reason a
manager can read quickly, describing what you can see."""

SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["done", "not_done", "unsure"]},
        "reason": {"type": "string"},
    },
    "required": ["verdict", "reason"],
    "additionalProperties": False,
}

VERDICTS = {
    "done": WorkItemReport.PhotoCheck.DONE,
    "not_done": WorkItemReport.PhotoCheck.NOT_DONE,
    "unsure": WorkItemReport.PhotoCheck.UNSURE,
}


def _image_block(photo: WorkItemPhoto) -> dict[str, object]:
    """Describe a photo for the API, by URL or from local storage."""
    url = photo.image_url
    if url.startswith(("http://", "https://")):
        return {"type": "image", "source": {"type": "url", "url": url}}
    name = url.lstrip("/").removeprefix(settings.MEDIA_URL.lstrip("/"))
    with default_storage.open(name, "rb") as image:
        data = base64.standard_b64encode(image.read()).decode("ascii")
    media_type = mimetypes.guess_type(name)[0] or "image/jpeg"
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": media_type, "data": data},
    }


def can_check(report: WorkItemReport) -> bool:
    """Return whether the report has both a before and an after photo."""
    tags = set(report.photos.values_list("tag", flat=True))
    return {WorkItemPhoto.Tag.BEFORE, WorkItemPhoto.Tag.AFTER} <= tags


def check_photos(report: WorkItemReport) -> bool:
    """Compare the report's photos and save the verdict on the report.

    Returns whether a verdict was saved.
    """
    if not settings.PHOTO_CHECK or not can_check(report):
        return False
    photos = list(report.photos.order_by("tag", "taken_at"))
    before = [p for p in photos if p.tag == WorkItemPhoto.Tag.BEFORE]
    after = [p for p in photos if p.tag == WorkItemPhoto.Tag.AFTER]
    text = PROMPT.format(
        job=report.work_item.issue_type,
        outcome=report.get_outcome_display() or "not given",
        work_done=report.work_done.strip() or "not given",
    )
    try:
        content: list[Any] = [_image_block(p) for p in before + after]
        content.append({"type": "text", "text": text})
        response = anthropic.Anthropic().beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={
                "effort": "medium",
                "format": {"type": "json_schema", "schema": SCHEMA},
            },
            messages=[{"role": "user", "content": content}],
        )
    except anthropic.AnthropicError, OSError:
        logger.exception("Photo check failed for report %s", report.pk)
        return False
    if response.stop_reason != "end_turn":
        logger.warning(
            "Photo check stopped early (%s) for report %s",
            response.stop_reason,
            report.pk,
        )
        return False
    answer = json.loads(next(b.text for b in response.content if b.type == "text"))
    report.photo_check = VERDICTS[answer["verdict"]]
    report.photo_check_reason = answer["reason"].strip()
    report.save(update_fields=("photo_check", "photo_check_reason"))
    return True
