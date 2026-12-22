"""Drop urgency: priority alone says how pressing a job is.

Separate from the step before it, as PostgreSQL can't alter a table in the
same transaction that changed its rows. This can't be undone once there are
jobs, since their old urgency is gone.
"""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("employees", "0004_emergency_to_critical"),
    ]

    operations = [
        migrations.RemoveField(model_name="job", name="urgency"),
        migrations.RemoveField(model_name="issuetype", name="default_urgency"),
        migrations.DeleteModel(name="Urgency"),
    ]
