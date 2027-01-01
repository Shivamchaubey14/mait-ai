"""
Animal-husbandry products, added to the catalogue a Mait can indent (SRS §6.6.1).

Introduced under the existing ``consumable`` category for now; a separate category is planned,
and the ``AH_`` code prefix is what makes that later split a clean filter rather than a list
typed out by hand. Seeded as data for the same reason the first catalogue was (``0003``): a
request form is only as useful as the list behind it, and that list is the same at every MPP.

**Only the MAIT rate is stored** — ``Consumable.rate`` is what the payout recovers from a Mait
when the stock is issued to them, exactly as for sheaths and gloves. The retail price (MRP) the
proposal also listed has no field in this schema and nothing in the platform consumes it, so it
is recorded here for the record only, not stored:

    Product                         UOM     MRP    Rate for MAIT (stored)
    Mineral Mixture Kemin           1 Kg    400    165
    Calcium-SS                      5 Ltr   1050   725
    Goudhara Shakti                 1 Kg    325    225
    Dewormer IIL 2200 Mg - Adult    Nos     60     35
    Dewormer IIL 150 Mg - Calf      Nos     64     35
    TSC                             Nos     100    35
"""

from decimal import Decimal

from django.db import migrations

#: ``(code, name, unit, rate, display_order)``. Order sits above the original consumables'
#: 10/20/30 so these group together at the foot of the list.
PRODUCTS = [
    ("AH_MIN_MIX_KEMIN", "Mineral Mixture Kemin", "1 Kg", "165", 110),
    ("AH_CALCIUM_SS", "Calcium-SS", "5 Ltr", "725", 120),
    ("AH_GOUDHARA_SHAKTI", "Goudhara Shakti", "1 Kg", "225", 130),
    ("AH_DEWORMER_ADULT", "Dewormer IIL 2200 Mg - Adult", "Nos", "35", 140),
    ("AH_DEWORMER_CALF", "Dewormer IIL 150 Mg - Calf", "Nos", "35", 150),
    ("AH_TSC", "TSC", "Nos", "35", 160),
]


def seed(apps, schema_editor):
    Consumable = apps.get_model("inventory", "Consumable")
    for code, name, unit, rate, order in PRODUCTS:
        Consumable.objects.update_or_create(
            code=code,
            defaults={
                "name": name,
                "unit": unit,
                "category": "consumable",
                "rate": Decimal(rate),
                "display_order": order,
                "is_active": True,
            },
        )


def unseed(apps, schema_editor):
    """
    Deactivated rather than deleted — a Mait's inventory rows and any raised indent point at
    these by id, and deleting a row that history references would break the evidence of it
    (the same reason ``0003`` unseeds by deactivating).
    """
    Consumable = apps.get_model("inventory", "Consumable")
    Consumable.objects.filter(code__in=[code for code, *_ in PRODUCTS]).update(is_active=False)


class Migration(migrations.Migration):
    dependencies = [
        ("inventory", "0005_consumable_rate"),
    ]

    operations = [migrations.RunPython(seed, unseed)]
