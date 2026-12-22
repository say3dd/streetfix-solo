"""Keep emergencies at the top now that jobs only have a priority."""

from django.db import migrations


def raise_emergencies(apps, schema_editor):
    """Make emergency jobs, and types that start as emergencies, critical."""
    Priority = apps.get_model("employees", "Priority")
    Job = apps.get_model("employees", "Job")
    IssueType = apps.get_model("employees", "IssueType")
    critical = Priority.objects.get(code="CRITICAL")
    Job.objects.filter(urgency__code="EMERGENCY").update(priority=critical)
    IssueType.objects.filter(default_urgency__code="EMERGENCY").update(
        default_priority=critical
    )


class Migration(migrations.Migration):
    dependencies = [
        ("employees", "0003_auto_triage"),
    ]

    operations = [
        migrations.RunPython(raise_emergencies, migrations.RunPython.noop),
    ]
