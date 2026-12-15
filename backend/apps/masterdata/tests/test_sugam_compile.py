"""
SUGAM Demand Compiler (apps/masterdata/sugam_compile.py).

The compiler values each member's demand against a rate master and their milk money, flags whoever
is over budget, and recommends which products to remove — smallest-rate first — so the remainder
settles. These tests build the three sheets in memory (no DB, no network) and assert the money
math and the recommendation, which is the part a wrong answer would quietly mis-bill a member on.
"""

from __future__ import annotations

import io

import openpyxl
import pytest

from apps.masterdata import sugam_compile as sc


def _book(header, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(header)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _rate_master(rows=None):
    rows = rows or [
        ["AI", 100, 0, 0, 0, 1, 0, 100],
        ["Dewormer", 30, 0, 0, 0, 1, 0, 30],
        ["Bolus", 50, 0, 0, 0, 1, 0, 50],
        ["Calcium", 130, 0, 0, 0, 1, 0, 130],
        ["Cattle Feed", 1400, 0, 0, 0, 1, 0, 1400],
    ]
    return _book(
        ["product_name", "rate", "product_discount", "sale_commission", "vsp_commission",
         "tax_code", "tax_amount", "final_rate"],
        rows,
    )


def _money(rows):
    # header mirrors the real MemberWise procurement report
    header = [
        "mcc_tr_code", "bmc_tr_code", "bmc_name", "from_date", "to_date", "mpp_unique_code",
        "mpp_tr_code", "mpp_ex_code", "mpp_name", "unique_member_code", "member_tr_code",
        "member_ex_code", "member_name", "form_no", "qty", "avg_fat", "avg_snf", "amount",
        "no_of_pouring_days", "no_of_pouring_shift",
    ]
    body = []
    for code, name, amount in rows:
        body.append(
            ["001", "001", "BMC", "", "", "010", "001301", "1301", "MPP", code, "", "",
             name, "F1", 0, 0, 0, amount, 0, 0]
        )
    return _book(header, body)


def _demand(rows, header=None):
    header = header or [
        "Demand Date", "BMC Code", "BMC Name", "MPP Code", "MPP Name", "Member Code",
        "Member Name", "Product Name", "Product Code", "Qty", "Status",
    ]
    return _book(header, rows)


def _d(member, product, qty, status="Approved", name="MEMBER"):
    return ["2026-11-30", "001", "BMC", "001301", "MPP", member, name, product, "", qty, status]


def _action_by_code(summary):
    return {a["member_code"]: a for a in summary["action_needed"]}


def test_within_budget_member_is_untouched():
    demand = _demand([_d("M1", "AI", 1)])            # value 100
    money = _money([("M1", "ALICE", 500)])           # money 500
    _, summary = sc.compile_demand([demand], _rate_master(), money, use_ollama=False)
    assert summary["within_budget"] == 1
    assert summary["over_budget"] == 0
    assert summary["action_needed"] == []


def test_over_budget_member_gets_smallest_rate_first_removals_that_settle():
    # Demanded: AI 100 + Calcium 130 + Cattle Feed 1400 = 1630; money 300 -> deficit 1330.
    demand = _demand([_d("M2", "AI", 1), _d("M2", "Calcium", 1), _d("M2", "Cattle Feed", 1)])
    money = _money([("M2", "BimLA", 300)])
    _, summary = sc.compile_demand([demand], _rate_master(), money, use_ollama=False)

    assert summary["over_budget"] == 1
    a = _action_by_code(summary)["M2"]
    assert a["total_value"] == 1630
    assert a["available"] == 300
    assert a["deficit"] == 1330
    # settled must fit the money (the recommendation is the deterministic smallest-rate rule)
    assert a["settled"] <= a["available"]
    # removals are smallest-rate first: AI (100), then Calcium (130), then Feed (1400)
    removed_values = [r["value"] for r in a["remove"]]
    assert removed_values == sorted(removed_values)
    assert sum(removed_values) >= a["deficit"]


def test_no_milk_member_has_her_whole_demand_removed():
    # A member not in the procurement sheet has no milk money, so nothing can be deducted from
    # her — her whole demand must come off, and she must appear in the action list (she used to
    # be flagged "no milk" and then quietly left out of the removals).
    demand = _demand([_d("GHOST", "AI", 1, name="MANJU"), _d("GHOST", "Cattle Feed", 1, name="MANJU")])
    money = _money([("OTHER", "SOMEONE", 500)])  # GHOST deliberately absent
    _, summary = sc.compile_demand([demand], _rate_master(), money, use_ollama=False)

    assert summary["no_milk_on_record"] == 1
    a = _action_by_code(summary)["GHOST"]        # she IS in the action list now
    assert a["reason"] == "No milk on record"
    assert a["available"] is None
    assert a["deficit"] == a["total_value"]      # the whole demand is the deficit
    assert a["settled"] == 0                     # everything removed
    assert {r["product"] for r in a["remove"]} == {"AI", "Cattle Feed"}


def test_qty_multiplies_the_rate():
    demand = _demand([_d("M3", "Cattle Feed", 3)])   # 3 x 1400 = 4200
    money = _money([("M3", "CARE", 1000)])
    _, summary = sc.compile_demand([demand], _rate_master(), money, use_ollama=False)
    a = _action_by_code(summary)["M3"]
    assert a["total_value"] == 4200
    assert a["deficit"] == 3200


def test_unknown_member_and_unmatched_product_are_reported():
    demand = _demand([_d("GHOST", "AI", 1), _d("M4", "Mystery Tonic", 1)])
    money = _money([("M4", "DEV", 500)])
    _, summary = sc.compile_demand([demand], _rate_master(), money, use_ollama=False)
    assert summary["no_milk_on_record"] >= 1          # GHOST has no money row
    assert summary["unmatched_total"] == 1            # Mystery Tonic has no rate
    assert summary["unmatched_products"][0]["name"] == "Mystery Tonic"


def test_member_code_matches_across_zero_padding():
    # Demand carries a zero-padded code; money sheet carries the bare code (or vice-versa).
    demand = _demand([_d("0000123", "Cattle Feed", 1)])
    money = _money([("123", "PADDY", 100)])
    _, summary = sc.compile_demand([demand], _rate_master(), money, use_ollama=False)
    # Matched -> she is over budget (1400 > 100), not "no milk on record".
    assert summary["no_milk_on_record"] == 0
    assert summary["over_budget"] == 1


def test_header_detection_tolerates_reordered_columns():
    demand = _demand(
        [["AI", "M5", 1, "Approved"]],
        header=["Product Name", "Member Code", "Qty", "Status"],
    )
    money = _money([("M5", "REORDER", 50)])
    _, summary = sc.compile_demand([demand], _rate_master(), money, use_ollama=False)
    assert summary["over_budget"] == 1               # AI 100 > 50


def test_only_approved_lines_are_valued_by_default():
    demand = _demand([_d("M6", "Cattle Feed", 1, status="Rejected"), _d("M6", "AI", 1)])
    money = _money([("M6", "APP", 500)])
    _, summary = sc.compile_demand([demand], _rate_master(), money, use_ollama=False)
    assert summary["skipped_status"] == 1
    a = _action_by_code(summary)
    assert "M6" not in a                              # only the AI (100) counts -> within 500


def test_members_sharing_a_local_code_do_not_merge_money():
    # `member_ex_code` is unique only within an MPP: two members at different MPPs can both be
    # "0011". Keying money on it (as an early version did) merged their amounts and read a member
    # back millions of rupees that were not hers. Money must key on the globally-unique codes.
    header = [
        "mpp_name", "unique_member_code", "member_tr_code", "member_ex_code",
        "member_name", "amount",
    ]
    money = _book(
        header,
        [
            ["ALI PUR", "0100000000011", "0906033400010011", "0011", "ASIYA", 6544],
            ["TARA KHURD", "0100000000012", "0906167700010011", "0011", "REETA", 478],
        ],
    )
    # Demand 5 x Cattle Feed = 7000. Against her real ₹6,544 she is over budget; against the
    # merged ₹7,022 she would (wrongly) read as within budget. So appearing here at all, with
    # ₹6,544, proves the money was not merged.
    demand = _demand([_d("0906033400010011", "Cattle Feed", 5, name="ASIYA")])
    _, summary = sc.compile_demand([demand], _rate_master(), money, use_ollama=False)
    a = _action_by_code(summary)["0906033400010011"]
    assert a["available"] == 6544


def test_workbook_has_the_three_sheets():
    demand = _demand([_d("M7", "AI", 1)])
    money = _money([("M7", "WB", 500)])
    xlsx, _ = sc.compile_demand([demand], _rate_master(), money, use_ollama=False)
    rb = openpyxl.load_workbook(io.BytesIO(xlsx), read_only=True)
    assert rb.sheetnames == ["Compiled Demand", "Action Needed", "Summary"]
    rb.close()
