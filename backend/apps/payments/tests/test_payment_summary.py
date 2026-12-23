# ruff: noqa: F811  (fixtures imported from the payout tests are used as arguments)
"""
The MAIT Payment Summary: Finance's payment for a month reconciled against the payout.

Built on the payout tests' March sheet (five MAITs whose figures are the office's own), so the
summary's net payable is checked against numbers already proven rupee for rupee.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import BytesIO

import pytest
from openpyxl import Workbook, load_workbook

from apps.ai_events.models import AIEvent
from apps.payments import payment_summary
from apps.payments.models import MaitPaymentLine, MaitPaymentRun
from apps.payments.payment_summary import (
    FinanceSheetError,
    parse_finance_sheet,
    record_payment,
    summary_rows,
    summary_totals,
)
from apps.payments.payment_summary_export import build_summary_workbook
from apps.payments.tests.test_payout_report import (  # noqa: F401  (fixtures)
    BASE,
    MONTH,
    SHEET_ROWS,
    YEAR,
    mait_factory,
    payout_client,
    scheme,
    sheet,
)

pytestmark = pytest.mark.django_db


def finance_sheet(rows, *, header=("S.No", "Vendor Code", "Name", "Paid Amount")):
    """An in-memory Finance workbook: a title line, a heading row, then the rows."""
    workbook = Workbook()
    ws = workbook.active
    ws.append(["MAIT PAYMENT"])
    ws.append(list(header))
    for index, (code, paid) in enumerate(rows, start=1):
        ws.append([index, code, f"Mait {index}", paid])
    ws.append([None, None, "TOTAL", None])
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    buffer.name = "MAIT PAYMENT MAR-26.xlsx"
    return buffer


def vendor(name):
    return MaitPaymentLine.objects.get(mait_name=name).vendor_code


def events_of(name):
    return list(AIEvent.objects.filter(mait__name=name).order_by("id").values_list("id", flat=True))


@pytest.fixture
def unsettled(monkeypatch):
    """Which AI events are unsettled right now; tests change the set to settle them."""
    current: set[int] = set()
    monkeypatch.setattr(payment_summary, "unsettled_event_ids", lambda: set(current))
    return current


def paid_for(net_by_name: dict) -> dict:
    from apps.masterdata.models import Mait

    return {
        Mait.objects.get(name=name).sahayak_vendor_code: Decimal(str(amount))
        for name, amount in net_by_name.items()
    }


def test_freezes_the_payout_and_holds_back_unsettled_ai(sheet, unsettled):
    unsettled.update(events_of("RANDHEER SINGH")[:2])
    run = record_payment(
        year=YEAR, month=MONTH, paid=paid_for({"RANDHEER SINGH": 14000}), finance_ai_count=160
    )

    line = run.lines.get(mait_name="RANDHEER SINGH")
    assert (line.ai_performed, line.conventional_ai, line.sexed_ai) == (67, 67, 0)
    assert line.unsettled_ai == 2
    assert line.gross_incentive == Decimal("17240")
    assert line.material_deduction == Decimal("2685")
    assert line.unsettled_recovery == Decimal("440")  # ₹220 for each unsettled AI
    assert line.net_payable == Decimal("14555") - Decimal("440")
    assert line.finance_paid == Decimal("14000")

    # Finance's sheet had no row for the others.
    other = run.lines.get(mait_name="PAWAN YADAV")
    assert other.finance_paid is None and other.unsettled_ai == 0

    rows = summary_rows(run)
    randheer = next(r for r in rows if r.line.mait_name == "RANDHEER SINGH")
    # What Finance kept back is TDS: net payable ₹14,115 less ₹14,000 paid.
    assert randheer.tds == Decimal("115")
    assert randheer.tds_rate == Decimal("0.0081")
    assert randheer.payment_record == "Matched"
    pawan = next(r for r in rows if r.line.mait_name == "PAWAN YADAV")
    assert pawan.payment_record == "No payment record"
    # Nothing paid, so no TDS: blank, not a negative or a ₹450 "deduction".
    assert pawan.tds is None and pawan.tds_rate is None

    totals = summary_totals(run, rows)
    assert totals["tds"] == Decimal("115")
    assert totals["tds_rate"] == Decimal("0.0081")
    assert totals["ai_performed"] == sum(r[1] for r in SHEET_ROWS)
    assert totals["ai_gap"] == totals["ai_performed"] - 160
    assert totals["no_payment_record"] == len(SHEET_ROWS) - 1


def test_ai_settled_after_payment_is_credit_due_and_the_month_does_not_move(sheet, unsettled):
    ids = events_of("RANDHEER SINGH")[:2]
    unsettled.update(ids)
    run = record_payment(year=YEAR, month=MONTH, paid={})

    # One member settles after the payment was made.
    unsettled.discard(ids[0])
    randheer = next(r for r in summary_rows(run) if r.line.mait_name == "RANDHEER SINGH")
    assert randheer.settled_since == 1
    assert randheer.credit_due == Decimal("220")
    # The frozen figures are what was paid against; they stay.
    assert randheer.line.unsettled_ai == 2
    assert randheer.line.net_payable == Decimal("14115")


def test_uploading_again_replaces_only_what_was_paid(sheet, unsettled):
    unsettled.update(events_of("RANDHEER SINGH")[:1])
    record_payment(year=YEAR, month=MONTH, paid=paid_for({"RANDHEER SINGH": 100}))

    unsettled.clear()  # would change the payout if it were rebuilt
    run = record_payment(
        year=YEAR, month=MONTH, paid=paid_for({"RANDHEER SINGH": 14335, "PAWAN YADAV": 450})
    )
    assert MaitPaymentRun.objects.count() == 1
    line = run.lines.get(mait_name="RANDHEER SINGH")
    assert line.unsettled_ai == 1 and line.net_payable == Decimal("14335")
    assert line.finance_paid == Decimal("14335")
    assert run.lines.get(mait_name="PAWAN YADAV").finance_paid == Decimal("450")


def test_unmatched_finance_rows_are_kept(sheet, unsettled):
    run = record_payment(year=YEAR, month=MONTH, paid={"9999999999": Decimal("500")})
    assert run.unmatched == [{"vendor_code": "9999999999", "paid": "500"}]


def test_unsettled_ai_are_the_newest_up_to_the_balance(sheet, monkeypatch):
    """Milk recovers the oldest charge first, so an outstanding balance is the newest AI."""
    event = AIEvent.objects.filter(mait__name="PAWAN YADAV").order_by("id").first()
    member_id = event.member_id
    ids = list(
        AIEvent.objects.filter(member_id=member_id)
        .order_by("completed_at", "id")
        .values_list("id", flat=True)
    )
    from apps.dashboard import exception_details

    # Each AI is ₹300 in the fixtures; ₹450 owed covers the newest two.
    monkeypatch.setattr(
        exception_details,
        "unsettled_ai_ledgers",
        lambda: {member_id: [{"balance": Decimal("450")}]},
    )
    assert payment_summary.unsettled_event_ids() == set(ids[-2:])


# --------------------------------------------------------------------------------------
# Finance's sheet
# --------------------------------------------------------------------------------------
def test_reads_finance_sheet_by_its_headings():
    paid = parse_finance_sheet(
        finance_sheet([(9900000016, 7251), (9900000018.0, "5,291"), ("9900000016", 100)])
    )
    assert paid == {"9900000016": Decimal("7351"), "9900000018": Decimal("5291")}


def test_finance_sheet_without_the_columns_is_refused():
    with pytest.raises(FinanceSheetError):
        parse_finance_sheet(finance_sheet([(1, 2)], header=("A", "B", "C", "D")))


def test_finance_sheet_that_is_not_excel_is_refused():
    with pytest.raises(FinanceSheetError):
        parse_finance_sheet(BytesIO(b"not a workbook"))


# --------------------------------------------------------------------------------------
# The workbook
# --------------------------------------------------------------------------------------
def test_workbook_is_the_reconciliation_sheet(sheet, unsettled):
    unsettled.update(events_of("RANDHEER SINGH")[:1])
    run = record_payment(
        year=YEAR, month=MONTH, paid=paid_for({"RANDHEER SINGH": 14000}), finance_ai_count=150
    )
    workbook, _rows, _totals = build_summary_workbook(run)
    ws = workbook["MAIT Summary"]
    assert ws["A1"].value == "MARCH 2026 | MAIT PAYMENT RECONCILIATION"
    assert ws["A2"].value == "AI performed" and ws["E2"].value == 150
    headings = [c.value for c in ws[5]]
    assert headings[:15] == [
        "MCC",
        "MAIT name",
        "Vendor code",
        "AI performed",
        "Conventional",
        "Sex sorted",
        "Unsettled AI",
        "Gross incentive (₹)",
        "Material deduction (₹)",
        "Unsettled recovery (₹)",
        "Net payable (₹)",
        "Finance paid (₹)",
        "TDS (₹)",
        "TDS % of net",
        "Payment record",
    ]
    assert headings[15:] == ["Settled since", "Credit due (₹)"]
    names = [ws.cell(row=r, column=2).value for r in range(6, 6 + len(SHEET_ROWS))]
    row = 6 + names.index("RANDHEER SINGH")
    assert ws.cell(row=row, column=11).value == Decimal("14335")
    assert (
        ws.cell(row=row, column=13).value == f'=IF(AND(ISNUMBER(L{row}),K{row}>0),K{row}-L{row},"")'
    )
    assert ws.cell(row=row, column=14).number_format == "0.0%"
    assert ws.cell(row=6 + len(SHEET_ROWS), column=1).value == "TOTAL"
    assert "Notes" in workbook.sheetnames


# --------------------------------------------------------------------------------------
# The API
# --------------------------------------------------------------------------------------
def test_api_records_lists_shows_and_downloads(sheet, unsettled, payout_client):
    from apps.core.models import AuditLog
    from apps.masterdata.models import Mait

    code = Mait.objects.get(name="RANDHEER SINGH").sahayak_vendor_code
    upload = finance_sheet([(code, 14555)])
    response = payout_client.post(
        f"{BASE}/reports/mait-payment/summary/",
        {"month": f"{YEAR}-{MONTH:02d}", "finance_ai_count": "171", "file": upload},
        format="multipart",
    )
    assert response.status_code == 201, response.data
    assert response.data["totals"]["finance_paid"] == "14555.00"

    listed = payout_client.get(f"{BASE}/reports/mait-payment/summary/")
    assert [m["month"] for m in listed.data["results"]] == [f"{YEAR}-{MONTH:02d}"]

    detail = payout_client.get(f"{BASE}/reports/mait-payment/summary/{YEAR}-{MONTH:02d}/")
    assert detail.status_code == 200
    row = next(r for r in detail.data["rows"] if r["mait_name"] == "RANDHEER SINGH")
    assert row["payment_record"] == "Matched" and row["tds"] == "0.00"

    export = payout_client.get(f"{BASE}/reports/mait-payment/summary/{YEAR}-{MONTH:02d}/export/")
    assert export.status_code == 200
    assert export["Content-Disposition"].endswith('MAIT_March_2026_Payment_Summary.xlsx"')
    assert load_workbook(BytesIO(export.content))["MAIT Summary"]["A1"].value.startswith("MARCH")
    assert AuditLog.objects.filter(entity_id="mait_payment_summary_export").exists()

    again = payout_client.post(
        f"{BASE}/reports/mait-payment/summary/",
        {"month": f"{YEAR}-{MONTH:02d}", "file": finance_sheet([(code, 14000)])},
        format="multipart",
    )
    assert again.status_code == 200


def test_api_refuses_a_month_that_has_not_finished(payout_client):
    today = date.today()
    response = payout_client.post(
        f"{BASE}/reports/mait-payment/summary/",
        {"month": f"{today:%Y-%m}", "file": finance_sheet([("1", 1)])},
        format="multipart",
    )
    assert response.status_code == 400
    assert "month" in response.data["errors"]


def test_api_unknown_month_is_404(payout_client):
    response = payout_client.get(f"{BASE}/reports/mait-payment/summary/2026-02/")
    assert response.status_code == 404
