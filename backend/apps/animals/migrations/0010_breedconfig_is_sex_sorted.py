"""
Mark which breeds are sex-sorted (sexed) semen.

Sex-sorted is a *kind* of semen that can apply to any breed, not a breed of its own — so it is
a flag on the breed list rather than more "X SEX SORTED SEMEN" rows. This adds the flag and
backfills it True for the sexed breeds already on the list, recognised by their name (they were
all created with "SEX SORTED" in the English label). Everything keeps its own code, so straws,
indents and stock are untouched.
"""

from django.db import migrations, models


def flag_existing_sexed(apps, schema_editor):
    BreedConfig = apps.get_model("animals", "BreedConfig")
    # The sexed breeds on the list all carry "SORTED" in their English name (GIR / SAHIWAL / HF /
    # MURRAH SEX SORTED SEMEN). Matched on the label rather than a code list so it holds whatever
    # the business has added since.
    BreedConfig.objects.filter(name__icontains="sorted").update(is_sex_sorted=True)


def unflag(apps, schema_editor):
    BreedConfig = apps.get_model("animals", "BreedConfig")
    BreedConfig.objects.update(is_sex_sorted=False)


class Migration(migrations.Migration):
    dependencies = [
        ("animals", "0009_breed_code_globally_unique"),
    ]

    operations = [
        migrations.AddField(
            model_name="breedconfig",
            name="is_sex_sorted",
            field=models.BooleanField(
                default=False,
                db_index=True,
                help_text="Marks this breed as sex-sorted (sexed) semen rather than conventional. "
                "It is a kind of semen that can apply to any breed, so it is a flag here rather "
                "than a breed of its own — the app labels and groups these across the list.",
            ),
        ),
        migrations.RunPython(flag_existing_sexed, unflag),
    ]
