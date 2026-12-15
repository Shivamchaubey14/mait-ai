# -*- coding: utf-8 -*-
"""
Bring the SAP Sale Generator config up to shwetDhara's live set.

The initial seed (0018) carried the 14 mappings in shwetDhara's seed migration, but the dairy had
since added more through the editor. This copies those: it widens the Cattle Feed column list to
shwetDhara's full 21 material codes (adding 3600025 / 3600034 / 3600048) and adds the 10 product
links mait-ai was missing — the eight the office saw reported as unmapped, plus Multicut sorghum
and Ghee 500 g. It also clears the "Ghee ceka pack" VERIFY flag: shwetDhara's data confirms it is
Ghee 1 Kg (1400000), with a separate Ghee 500 g (1400005).

All values were read straight from shwetDhara's ``main_app_sapcategoryconfig`` /
``main_app_sapmaterialmapping`` tables. Safe to edit afterwards from the SAP Mappings page.
"""
from django.db import migrations


# shwetDhara's full Cattle Feed material-code columns (21), in order.
CATTLE_FEED_COLUMNS = (
    "3600000, 3600001, 3600004, 3600009, 3600010, 3600019, 3600020, 3600024, 3600025, 3600026, "
    "3600027, 3600029, 3600034, 3600035, 3600037, 3600038, 3600039, 3600043, 3600045, 3600046, "
    "3600048"
)

# (indent_product_name, indent_product_code, sap_material_code, sap_material_desc, category)
NEW_MAPPINGS = [
    ("Berseem 1kg", "699", "3600048", "Berseem seeds", "CATTLE_FEED"),
    ("Silage", "422", "3600035", "Silage", "CATTLE_FEED"),
    ("Calsagar Plus-1kg", "0660", "3600025", "Calsagar Plus 1 Kg", "CATTLE_FEED"),
    ("MINERAL MIXTURE", "4", "3600027", "MM- 1 KG", "CATTLE_FEED"),
    ("Goudhara Shakti 1kg", "0661", "3600026", "Gaudhra Shakti 1Kg", "CATTLE_FEED"),
    ("Trisodium citrate", "397", "3600024", "Trisodium Citrate", "CATTLE_FEED"),
    ("Dwormer IIL Calf 150 Mg", "0659", "3600038", "Dewormr- 150 mg", "CATTLE_FEED"),
    ("SAG Cattle feed Type-I (40kg)", "586", "3600039", "CF- SAG 40 KG TYPE1", "CATTLE_FEED"),
    ("Multicut sorghum-CSH43 MF(3KG)", "600", "3600034", "Seeds- Sorgum 3 KG", "CATTLE_FEED"),
    ("Ghee 500g", "700", "1400005", "GHEE - 500 GM", "GHEE"),
]


def apply(apps, schema_editor):
    SapCategoryConfig = apps.get_model("masterdata", "SapCategoryConfig")
    SapMaterialMapping = apps.get_model("masterdata", "SapMaterialMapping")

    SapCategoryConfig.objects.filter(category="CATTLE_FEED").update(
        material_columns=CATTLE_FEED_COLUMNS
    )

    for name, code, mat, desc, cat in NEW_MAPPINGS:
        SapMaterialMapping.objects.update_or_create(
            indent_product_name=name,
            defaults=dict(
                indent_product_code=code, sap_material_code=mat, sap_material_desc=desc,
                category=cat, notes="", is_active=True,
            ),
        )

    # shwetDhara's live data confirms the ceka pack is Ghee 1 Kg — clear the verify flag.
    SapMaterialMapping.objects.filter(indent_product_name="Ghee ceka pack").update(notes="")


def unapply(apps, schema_editor):
    SapMaterialMapping = apps.get_model("masterdata", "SapMaterialMapping")
    SapMaterialMapping.objects.filter(
        indent_product_name__in=[m[0] for m in NEW_MAPPINGS]
    ).delete()
    # Column list and the ceka-pack note are left as-is (harmless to keep the wider column set).


class Migration(migrations.Migration):

    dependencies = [
        ("masterdata", "0018_seed_sap_order_config"),
    ]

    operations = [
        migrations.RunPython(apply, unapply),
    ]
