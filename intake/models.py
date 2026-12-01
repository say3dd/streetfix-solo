"""The smallest public-report model the workforce side reads.

Officers see the resident's original description on each job. This model
holds just that, until public reporting is rebuilt.
"""

from django.db import models


class ReportSubmission(models.Model):
    """A resident's description of a problem, linked to a job."""

    job = models.ForeignKey(
        "employees.Job",
        on_delete=models.PROTECT,
        related_name="submissions",
    )
    description = models.TextField()
    submitted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-submitted_at",)

    def __str__(self) -> str:
        """Identify the submission and its job."""
        return f"Submission {self.pk} for job {self.job_id}"
