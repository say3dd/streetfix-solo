"""Email residents when a job they reported moves on.

Every job status change, wherever it happens (dispatch, the officer's
phone, manager approval, the admin site), records a ``JobStatusChange``.
Listening for that one record means no status change is missed.
"""

from typing import Any

from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from employees.job_models import JobStatusChange

from .updates import notify_job


@receiver(post_save, sender=JobStatusChange)
def email_residents_on_status_change(
    sender: type[JobStatusChange],
    instance: JobStatusChange,
    created: bool,
    **kwargs: Any,
) -> None:
    """Once the change is saved, email residents whose report reached a new step."""
    if not created:
        return
    job_id = instance.job_id
    transaction.on_commit(lambda: notify_job(job_id))
