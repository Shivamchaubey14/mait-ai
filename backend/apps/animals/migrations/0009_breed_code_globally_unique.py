"""
Breed codes must be unique across the whole list, not just within one animal type.

Two breeds had been created forty seconds apart sharing the code ``SEX_SORTED_SEMEN`` — a cow
(GIR SEX SORTED SEMEN) and a buffalo (MURRAH SEX SORTED SEMEN). The old constraint allowed it,
being per ``(animal_type, code)``, but nothing downstream carries the animal type: a straw
(``semen_batch.breed``), an indent (``indent_request.breed``) and the inventory ``by_breed``
buckets all key on the bare code. So picking either breed resolved to whichever row sorted
first, and their stock pooled under one key — selecting the cow breed surfaced the buffalo one.

This migration does two things, in order:

  1. recodes the buffalo breed to ``MURRAH_SEX_SORTED_SEMEN`` so the two no longer collide.
     Per the business decision, the cow breed keeps ``SEX_SORTED_SEMEN`` and every existing
     straw and indent on that code (none were ever buffalo in the data — there was no way to
     tell them apart), so only the ``breed_config`` row changes here; stock rows are untouched;
  2. swaps the per-animal-type unique constraint for a global one on ``code``, so the real
     invariant — one code, one breed — is enforced by the database from now on.

Both steps are guarded so the migration is safe to run where the collision was already cleared
up by hand.
"""

from django.db import migrations, models

OLD_CODE = "SEX_SORTED_SEMEN"
NEW_CODE = "MURRAH_SEX_SORTED_SEMEN"


def recode_buffalo_sexed_semen(apps, schema_editor):
    BreedConfig = apps.get_model("animals", "BreedConfig")
    # Only the buffalo row moves; the cow row keeps the code and the existing stock.
    BreedConfig.objects.filter(animal_type="BUFF", code=OLD_CODE).exclude(
        code=NEW_CODE
    ).update(code=NEW_CODE)


def restore_buffalo_sexed_semen(apps, schema_editor):
    """
    Reverse is only possible if nothing has since taken the old code back.

    A no-op otherwise rather than a crash: a reversal must not resurrect the very collision
    this migration removed.
    """
    BreedConfig = apps.get_model("animals", "BreedConfig")
    if BreedConfig.objects.filter(code=OLD_CODE).exists():
        return
    BreedConfig.objects.filter(animal_type="BUFF", code=NEW_CODE).update(code=OLD_CODE)


class Migration(migrations.Migration):
    dependencies = [
        ("animals", "0008_non_descript_hindi_name"),
    ]

    operations = [
        migrations.RunPython(recode_buffalo_sexed_semen, restore_buffalo_sexed_semen),
        migrations.RemoveConstraint(
            model_name="breedconfig",
            name="uniq_breed_per_animal_type",
        ),
        migrations.AddConstraint(
            model_name="breedconfig",
            constraint=models.UniqueConstraint(fields=["code"], name="uniq_breed_code"),
        ),
    ]
