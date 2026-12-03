"""Tracking links and update emails for residents.

Existing reports each need their own tracking token, so the field is added
without the unique rule, filled in one report at a time, then made unique.
"""

from typing import Any

import django.db.models.deletion
from django.db import migrations, models

import user_reports.models


def give_each_report_a_token(apps: Any, schema_editor: Any) -> None:
    """Give every existing report its own tracking token."""
    user_report = apps.get_model("user_reports", "UserReport")
    for report in user_report.objects.filter(tracking_token__isnull=True):
        report.tracking_token = user_reports.models.new_tracking_token()
        report.save(update_fields=["tracking_token"])


class Migration(migrations.Migration):
    dependencies = [
        ("user_reports", "0002_auto_triage"),
    ]

    operations = [
        migrations.AddField(
            model_name="userreport",
            name="tracking_token",
            field=models.CharField(editable=False, max_length=64, null=True),
        ),
        migrations.RunPython(give_each_report_a_token, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="userreport",
            name="tracking_token",
            field=models.CharField(
                default=user_reports.models.new_tracking_token,
                editable=False,
                help_text="The secret in the resident's tracking link.",
                max_length=64,
                unique=True,
            ),
        ),
        migrations.CreateModel(
            name="UpdateEmail",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "stage",
                    models.CharField(
                        choices=[
                            ("RECEIVED", "Received"),
                            ("BOOKED", "Booked in"),
                            ("DONE", "Done"),
                            ("CLOSED", "Closed without a fix"),
                        ],
                        max_length=10,
                    ),
                ),
                ("sent_to", models.EmailField(blank=True, max_length=254)),
                ("sent_at", models.DateTimeField(auto_now_add=True)),
                (
                    "user_report",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="update_emails",
                        to="user_reports.userreport",
                    ),
                ),
            ],
            options={
                "ordering": ("sent_at", "pk"),
                "constraints": [
                    models.UniqueConstraint(
                        fields=("user_report", "stage"),
                        name="one_update_email_per_stage",
                    )
                ],
            },
        ),
    ]
