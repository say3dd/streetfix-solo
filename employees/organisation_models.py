"""Organisation and employee models."""

from uuid import uuid4

from django.conf import settings
from django.db import models, transaction


class Department(models.Model):
    """An organisation unit responsible for jobs."""

    name = models.CharField(max_length=150, unique=True)

    def __str__(self) -> str:
        """Return the department name."""
        return self.name


class IssueTypeQuerySet(models.QuerySet["IssueType"]):
    """Find real problem types, or a department's inspection type."""

    def problems(self) -> IssueTypeQuerySet:
        """Leave out inspections, which nobody should pick as a problem."""
        return self.exclude(code=IssueType.INSPECTION)

    def inspection(self, department: Department) -> IssueType:
        """Return the department's inspection type, adding it the first time."""
        issue_type, _ = self.get_or_create(
            department=department,
            code=IssueType.INSPECTION,
            defaults={"name": "Inspection"},
        )
        return issue_type


class IssueType(models.Model):
    """A kind of issue managed by a department."""

    # The type a job has while nobody knows what the problem is.
    INSPECTION = "INSPECTION"

    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        related_name="issue_types",
    )
    name = models.CharField(max_length=150)
    code = models.CharField(max_length=40)
    # Automatic triage: what a new job of this type starts with, and words
    # that point to this type when a resident isn't sure which to pick.
    default_priority = models.ForeignKey(
        "employees.Priority",
        on_delete=models.PROTECT,
        related_name="+",
        null=True,
        blank=True,
        help_text="New jobs of this type start at this priority (Normal if empty).",
    )
    keywords = models.CharField(
        max_length=500,
        blank=True,
        help_text="Comma-separated words that suggest this type, e.g. pothole, crater.",
    )

    objects = IssueTypeQuerySet.as_manager()

    class Meta:
        """Order issue types by department and name."""

        constraints = [
            models.UniqueConstraint(
                fields=("department", "name"),
                name="unique_issue_type_name_per_department",
            ),
        ]
        ordering = ("department__name", "name")

    def __str__(self) -> str:
        """Return the issue type name."""
        return self.name

    def keyword_list(self) -> list[str]:
        """Return the keywords, lower-cased, without blanks."""
        words = (word.strip().lower() for word in self.keywords.split(","))
        return [word for word in words if word]


class Employee(models.Model):
    """An employee profile linked to a Django authentication user."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="employee_profile",
    )
    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        related_name="employees",
    )
    manager = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        related_name="direct_reports",
        null=True,
        blank=True,
    )
    email = models.EmailField(max_length=254, unique=True, null=True, blank=True)
    name = models.CharField(max_length=150)

    class Meta:
        """Order employees by display name."""

        ordering = ("name",)

    def __str__(self) -> str:
        """Return the attribution name."""
        return self.name

    @transaction.atomic
    def deactivate_and_anonymize(self) -> None:
        """Deactivate login and clear contact details while retaining attribution."""
        employee = (
            Employee.objects.select_for_update().select_related("user").get(pk=self.pk)
        )
        employee.email = None
        employee.save(update_fields=("email",))

        user = employee.user
        user.is_active = False
        user.email = ""
        user.first_name = ""
        user.last_name = ""
        user.username = f"offboarded-{uuid4().hex}"
        user.set_unusable_password()
        user.save(
            update_fields=(
                "email",
                "first_name",
                "last_name",
                "username",
                "password",
                "is_active",
            )
        )

        self.email = None
