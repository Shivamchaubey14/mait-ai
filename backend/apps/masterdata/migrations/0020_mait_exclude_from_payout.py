"""
Keep the office's training account off the Mait payment report.

SHIVAM KUMAR CHAUBEY (vendor 5500000054) is the login the office demonstrates the app with — see
``prune_test_maits.DEFAULT_KEEP``. Activated, so the report's roster picked it up as a working
Mait. It is flagged here; any other training account is flagged from the Mait editor.
"""

from django.db import migrations, models

TRAINING_VENDOR_CODES = ["5500000054"]  # SHIVAM KUMAR CHAUBEY


def flag_training(apps, schema_editor):
    Mait = apps.get_model("masterdata", "Mait")
    Mait.objects.filter(sahayak_vendor_code__in=TRAINING_VENDOR_CODES).update(
        exclude_from_payout=True
    )


def unflag_training(apps, schema_editor):
    Mait = apps.get_model("masterdata", "Mait")
    Mait.objects.filter(sahayak_vendor_code__in=TRAINING_VENDOR_CODES).update(
        exclude_from_payout=False
    )


class Migration(migrations.Migration):

    dependencies = [
        ("masterdata", "0019_sap_mappings_from_shwetdhara"),
    ]

    operations = [
        migrations.AddField(
            model_name="mait",
            name="exclude_from_payout",
            field=models.BooleanField(
                default=False,
                help_text="Training / demo account: left out of the Mait payment report.",
            ),
        ),
        migrations.RunPython(flag_training, unflag_training),
    ]
