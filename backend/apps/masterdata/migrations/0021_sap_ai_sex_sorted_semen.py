# -*- coding: utf-8 -*-
"""
Add "AI Services Sex Sorted Semen" to the SAP Sale Generator.

SUGAM now has its own product for a sex-sorted insemination — code 701, "AI Services Sex Sorted
Semen" — which SAP books on material 4000007 (the ordinary AI stays 0662 -> 4000000). This widens
the AI sheet's columns to ``4000000, 4000007`` and links the SUGAM product to the new material, so
a compiled SUGAM sheet's sexed rows land in their own column instead of being skipped.

If the office already added the link from the SAP Mappings page (by name or by code 701), that row
is updated in place rather than duplicated.
"""
from django.db import migrations

AI_CATEGORY = "AI"
NEW_COLUMN = "4000007"
NAME = "AI Services Sex Sorted Semen"
CODE = "701"


def _columns(raw):
    return [c.strip() for c in (raw or "").replace("\n", ",").split(",") if c.strip()]


def apply(apps, schema_editor):
    SapCategoryConfig = apps.get_model("masterdata", "SapCategoryConfig")
    SapMaterialMapping = apps.get_model("masterdata", "SapMaterialMapping")

    cfg = SapCategoryConfig.objects.filter(category=AI_CATEGORY).first()
    if cfg is not None:
        cols = _columns(cfg.material_columns)
        if NEW_COLUMN not in cols:
            cols.append(NEW_COLUMN)
            cfg.material_columns = ", ".join(cols)
            cfg.save(update_fields=["material_columns"])

    existing = (
        SapMaterialMapping.objects.filter(indent_product_name__iexact=NAME).first()
        or SapMaterialMapping.objects.filter(indent_product_code=CODE).first()
    )
    values = dict(
        category=AI_CATEGORY,
        indent_product_code=CODE,
        sap_material_code=NEW_COLUMN,
        sap_material_desc=NAME,
        is_active=True,
    )
    if existing is None:
        SapMaterialMapping.objects.create(indent_product_name=NAME, **values)
    else:
        for k, v in values.items():
            setattr(existing, k, v)
        existing.save()


def revert(apps, schema_editor):
    SapCategoryConfig = apps.get_model("masterdata", "SapCategoryConfig")
    SapMaterialMapping = apps.get_model("masterdata", "SapMaterialMapping")
    cfg = SapCategoryConfig.objects.filter(category=AI_CATEGORY).first()
    if cfg is not None:
        cols = [c for c in _columns(cfg.material_columns) if c != NEW_COLUMN]
        cfg.material_columns = ", ".join(cols)
        cfg.save(update_fields=["material_columns"])
    SapMaterialMapping.objects.filter(indent_product_name=NAME).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("masterdata", "0020_mait_exclude_from_payout"),
    ]

    operations = [
        migrations.RunPython(apply, revert),
    ]
