"""Model entry point for the employees app.

Django looks for an app's ``models`` module when it creates permissions
after migrating. The models live in ``organisation_models`` and
``job_models``; importing them here lets Django find them, so the app's
add/change/delete/view permissions exist.
"""

from .job_models import (
    CancellationReason,
    Job,
    JobAssignment,
    JobComment,
    JobStatus,
    JobStatusChange,
    Priority,
    Urgency,
    VisitPhoto,
    VisitReport,
)
from .organisation_models import Department, Employee, IssueType

__all__ = [
    "CancellationReason",
    "Department",
    "Employee",
    "IssueType",
    "Priority",
    "Urgency",
    "JobAssignment",
    "Job",
    "JobComment",
    "VisitPhoto",
    "VisitReport",
    "JobStatus",
    "JobStatusChange",
]
