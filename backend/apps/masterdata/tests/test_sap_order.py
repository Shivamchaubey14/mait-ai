"""
SAP Sale (Order) Generator (apps/masterdata/sap_order.py), ported from the shwetDhara project.

Turns a SUGAM/zone demand + the member (vendor) master into the SAP sales-order .xlsx files. These
tests build the config and the sheets in memory and assert the transform: approved lines become
rows under the mapped material column, carrying the member's WERKS/KUNNR and the one order date;
rejected lines, unmapped products and unknown members are skipped and reported.
"""

from __future__ import annotations

import io
import zipfile

import openpyxl
import pytest

from apps.masterdata import sap_order
from apps.masterdata.models import SapCategoryConfig, SapMaterialMapping

pytestmark = pytest.mark.django_db


@pytest.fixture
def sap_config():
    SapCategoryConfig.objects.create(
        category="CATTLE_FEED", order_type="ZO04", vkorg="1000", vtweg="02", spart="03",
        sheet_name="E&I", filename="Sap Cattle Feed", display_order=1,
        material_columns="3600010, 3600009",
    )
    SapCategoryConfig.objects.create(
        category="AI", order_type="ZSER", vkorg="1000", vtweg="02", spart="06",
        sheet_name="AI Service", filename="Sap AI", display_order=3,
        material_columns="4000000",
    )
    SapMaterialMapping.objects.create(
        category="CATTLE_FEED", indent_product_name="Cattle feed SAG 50 kg",
        indent_product_code="402", sap_material_code="3600010",
    )
    SapMaterialMapping.objects.create(
        category="AI", indent_product_name="AI", indent_product_code="0662",
        sap_material_code="4000000",
    )


def _book(header, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(header)
    for r in rows:
        ws.append(r)
    b = io.BytesIO()
    wb.save(b)
    b.seek(0)
    return b


def _demand(rows):
    return _book(
        ["Demand Date", "BMC Code", "Member Code", "Product Name", "Product Code", "Qty", "Status"],
        rows,
    )


def _member(rows):
    return _book(["Member code", "SAP Vendor", "BMC/MCC"], rows)


def test_approved_lines_become_sap_rows_under_the_mapped_column(sap_config):
    demand = _demand([
        ["2026-11-30", "001", "M1", "AI", "0662", 1, "Approved"],
        ["2026-11-30", "001", "M1", "Cattle feed SAG 50 kg", "402", 2, "Approved"],
    ])
    member = _member([["M1", "500123", "1301"]])

    zip_bytes, summary = sap_order.generate([demand], member, None, order_date="2026-11-30")

    assert summary["written"] == 2
    assert summary["per_category"]["CATTLE_FEED"] == 1
    assert summary["per_category"]["AI"] == 1

    zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    assert "Sap Cattle Feed.xlsx" in zf.namelist()
    wb = openpyxl.load_workbook(io.BytesIO(zf.read("Sap Cattle Feed.xlsx")))
    ws = wb.active
    header = [c.value for c in ws[1]]
    row = [c.value for c in ws[2]]
    # Fixed SAP columns carry the constants + the member's plant/vendor + the order date.
    assert row[header.index("Date")] == "30.11.2026"
    assert row[header.index("Order Type")] == "ZO04"
    assert str(row[header.index("VBAK-SPART")]) == "03"
    assert str(row[header.index("VBAP-WERKS")]) == "1301"
    assert str(row[header.index("VBAK-KUNNR")]) == "500123"
    assert str(row[header.index("PO")]) == "M1"
    # Quantity lands under the mapped material column.
    assert row[header.index("3600010")] == 2


def test_rejected_lines_and_unknown_members_are_skipped(sap_config):
    demand = _demand([
        ["2026-11-30", "001", "M1", "AI", "0662", 1, "Rejected"],   # not Approved
        ["2026-11-30", "001", "GHOST", "AI", "0662", 1, "Approved"],  # no member row
        ["2026-11-30", "001", "M1", "Mystery", "999", 1, "Approved"],  # unmapped product
    ])
    member = _member([["M1", "500123", "1301"]])

    _, summary = sap_order.generate([demand], member, None, order_date="2026-11-30")

    assert summary["written"] == 0
    assert summary["skipped_status"] == 1
    assert "GHOST" in summary["unknown_members"]
    assert any(v["name"] == "Mystery" for v in summary["unmapped_products"].values())


def test_duplicate_lines_for_one_member_and_product_are_summed(sap_config):
    demand = _demand([
        ["2026-11-30", "001", "M1", "Cattle feed SAG 50 kg", "402", 2, "Approved"],
        ["2026-11-30", "001", "M1", "Cattle feed SAG 50 kg", "402", 3, "Approved"],
    ])
    member = _member([["M1", "500123", "1301"]])

    zip_bytes, summary = sap_order.generate([demand], member, None, order_date="2026-11-30")

    assert summary["written"] == 1
    assert summary["merged_duplicates"] == 1
    zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    wb = openpyxl.load_workbook(io.BytesIO(zf.read("Sap Cattle Feed.xlsx")))
    ws = wb.active
    header = [c.value for c in ws[1]]
    assert [c.value for c in ws[2]][header.index("3600010")] == 5  # 2 + 3 summed


def test_compiled_sugam_sheet_is_consumed_dropping_removed_lines(sap_config):
    # The compiled SUGAM sheet (from the SUGAM Compiler) has no Demand Date, an "Action" column
    # (REMOVE/Keep) and a budget "Status" ("Over budget"), not Approved/Rejected. The generator
    # must still read it: drop the REMOVE line, keep the rest as the settled, approved demand —
    # even with approved_only on. (This is the "No rows were generated" case the office hit.)
    demand = _book(
        ["Member Code", "Member Name", "MPP", "Product Name", "Product Code", "Qty", "Rate",
         "Value", "Member Total", "Milk Money", "Status", "Action"],
        [
            ["M1", "A", "MPP", "AI", "0662", 1, 100, 100, 1500, 300, "Over budget", "Keep"],
            ["M1", "A", "MPP", "Cattle feed SAG 50 kg", "402", 1, 1400, 1400, 1500, 300,
             "Over budget", "REMOVE"],
        ],
    )
    member = _member([["M1", "500123", "1301"]])

    zip_bytes, summary = sap_order.generate([demand], member, None, order_date="2026-11-30")

    assert summary["written"] == 1          # AI kept; the feed line removed
    assert summary["per_category"]["AI"] == 1
    assert summary["per_category"]["CATTLE_FEED"] == 0
    assert summary["skipped_status"] == 0   # budget "Status" is not treated as a rejection


def test_no_categories_configured_is_a_clear_error():
    demand = _demand([["2026-11-30", "001", "M1", "AI", "0662", 1, "Approved"]])
    member = _member([["M1", "500123", "1301"]])
    with pytest.raises(ValueError, match="No active SAP categories"):
        sap_order.generate([demand], member, None, order_date="2026-11-30")


def test_sex_sorted_ai_gets_its_own_4000007_column_on_the_ai_sheet(sap_config):
    # The mapping is added on the SAP Mappings page; the AI sheet's column list still only has
    # 4000000. The new material must still get a column rather than its lines being dropped.
    SapMaterialMapping.objects.create(
        category="AI", indent_product_name="AI Services Sex Sorted Semen",
        indent_product_code="701", sap_material_code="4000007",
    )
    demand = _demand([
        ["2026-11-30", "001", "M1", "AI", "0662", 1, "Approved"],
        ["2026-11-30", "001", "M2", "AI Services Sex Sorted Semen", "701", 2, "Approved"],
    ])
    member = _member([["M1", "500123", "1301"], ["M2", "500124", "1301"]])

    zip_bytes, summary = sap_order.generate([demand], member, None, order_date="2026-11-30")

    assert summary["per_category"]["AI"] == 2
    ws = openpyxl.load_workbook(
        io.BytesIO(zipfile.ZipFile(io.BytesIO(zip_bytes)).read("Sap AI.xlsx"))
    ).active
    header = [c.value for c in ws[1]]
    assert header[-2:] == ["4000000", "4000007"]
    rows = {str(r[header.index("PO")]): r for r in ws.iter_rows(min_row=2, values_only=True)}
    assert rows["M1"][header.index("4000000")] == 1
    assert rows["M1"][header.index("4000007")] is None
    assert rows["M2"][header.index("4000007")] == 2
    assert rows["M2"][header.index("4000000")] is None
