# -*- coding: utf-8 -*-
"""
Seed the SAP Sale (Order) Generator config, ported from the shwetDhara project
(main_app/migrations/0027_seed_sap_order_config.py):

  * SapCategoryConfig  — the three output files (Cattle Feed / Ghee / AI) with their SAP header
    constants and the exact, ordered material-code columns as seen in the reference SAP files.
  * SapMaterialMapping — the demand product -> SAP material links derived from the sample demand
    sheet + Material master.

All rows are safe to edit afterwards (Django admin / a future editor). The 'Ghee ceka pack' link
is a best guess (1 Kg) and is flagged for the admin to confirm against 500 GM (1400005).
"""
from django.db import migrations


CATEGORIES = [
    dict(
        category="CATTLE_FEED", order_type="ZO04", vkorg="1000", vtweg="02", spart="03",
        sheet_name="E&I", filename="Sap Cattle Feed", display_order=1,
        material_columns=(
            "3600000, 3600001, 3600004, 3600009, 3600010, 3600019, 3600020, "
            "3600024, 3600026, 3600027, 3600029, 3600035, 3600037, 3600038, "
            "3600039, 3600043, 3600045, 3600046"
        ),
    ),
    dict(
        category="GHEE", order_type="ZO03", vkorg="1000", vtweg="02", spart="04",
        sheet_name="GHEE", filename="Sap Ghee", display_order=2,
        material_columns="1400000, 1400005",
    ),
    dict(
        category="AI", order_type="ZSER", vkorg="1000", vtweg="02", spart="06",
        sheet_name="AI Service", filename="Sap AI", display_order=3,
        material_columns="4000000",
    ),
]

# (indent_product_name, indent_product_code, sap_material_code, sap_material_desc, category, notes)
MAPPINGS = [
    ("Cattle feed SAG 50 kg", "402", "3600010", "CF- SAG 50 KG", "CATTLE_FEED", ""),
    ("Cattle feed SAG 25 kg", "403", "3600009", "CF- SAG 25 KG", "CATTLE_FEED", ""),
    ("Buffalo Special Cattle Feed(40Kg)", "529", "3600004", "CF- Buff Spl 40 KG", "CATTLE_FEED", ""),
    ("CALCIUM 5 LTR", "10", "3600001", "Calcium 5 Ltr", "CATTLE_FEED", ""),
    ("CALCIUM 1 LTRS POUCH", "466", "3600000", "Calcium 1 Ltr", "CATTLE_FEED", ""),
    ("CHELATED MINERAL MIXTURE", "3", "3600029", "MM- Chealted", "CATTLE_FEED", ""),
    ("Dewormer Boles", "377", "3600019", "Dewormer- Bolus", "CATTLE_FEED", ""),
    ("Dewormer Nilzan Suspension", "378", "3600020", "Dewormr- Nilzn Sup", "CATTLE_FEED", ""),
    ("Dwormer IIL", "0658", "3600037", "Dewormr- IIL", "CATTLE_FEED", ""),
    ("California mastitis test dip cups", "398", "3600045", "CMT DIP CUP", "CATTLE_FEED", ""),
    ("Teat dip solution", "399", "3600043", "Teat Dip Solution", "CATTLE_FEED", ""),
    ("Iodophor solution", "400", "3600046", "IODOPHORE SOLU 200ML", "CATTLE_FEED", ""),
    (
        "Ghee ceka pack", "491", "1400000", "Ghee - 1 Kg", "GHEE",
        "VERIFY: mapped to Ghee 1 Kg (1400000). Change to 1400005 if this is Ghee 500 GM.",
    ),
    ("AI", "0662", "4000000", "AI Service", "AI", ""),
]


def seed(apps, schema_editor):
    SapCategoryConfig = apps.get_model("masterdata", "SapCategoryConfig")
    SapMaterialMapping = apps.get_model("masterdata", "SapMaterialMapping")

    for c in CATEGORIES:
        SapCategoryConfig.objects.update_or_create(category=c["category"], defaults=c)

    for name, code, mat, desc, cat, notes in MAPPINGS:
        SapMaterialMapping.objects.update_or_create(
            indent_product_name=name,
            defaults=dict(
                indent_product_code=code, sap_material_code=mat,
                sap_material_desc=desc, category=cat, notes=notes, is_active=True,
            ),
        )


def unseed(apps, schema_editor):
    SapCategoryConfig = apps.get_model("masterdata", "SapCategoryConfig")
    SapMaterialMapping = apps.get_model("masterdata", "SapMaterialMapping")
    SapCategoryConfig.objects.filter(category__in=[c["category"] for c in CATEGORIES]).delete()
    SapMaterialMapping.objects.filter(
        indent_product_name__in=[m[0] for m in MAPPINGS]
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("masterdata", "0017_sapcategoryconfig_sapmaterialmapping"),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
