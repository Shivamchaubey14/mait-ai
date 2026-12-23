"""
The MAIT Payment Summary as a workbook: the office's "MAIT PAYMENT RECONCILIATION" sheet.

Same layout as the sheet the office reconciled November 2026 by hand: a title band, the
AI performed / Finance AI count / AI gap line, a note, the fifteen columns, a TOTAL row,
and a Notes tab saying where each figure comes from. Two columns are added at the end,
``Settled since`` and ``Credit due (₹)``: the frozen unsettled AI that members have settled
after the payment, and the commission held back for them that is now owed to the MAIT.

TDS and TDS % are written as formulas (net payable less Finance paid), like the office's
sheet, so a correction typed into Finance paid recalculates the row.
"""

from __future__ import annotations

from io import BytesIO

from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from apps.payments.models import MaitPaymentRun
from apps.payments.payment_summary import summary_rows, summary_totals

BRAND = "164E45"
BAND_FILL = PatternFill("solid", fgColor=BRAND)
BAND_FONT = Font(color="FFFFFF", bold=True, size=11)
TITLE_FONT = Font(color="FFFFFF", bold=True, size=14)
KPI_LABEL = Font(bold=True, color=BRAND)
KPI_VALUE = Font(bold=True, size=12)
NOTE_FONT = Font(italic=True, color="5B6B73", size=9)
CREDIT_FILL = PatternFill("solid", fgColor="EAF7F1")
THIN = Side(style="thin", color="D4DBE0")
GRID = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
#: Thousands, negatives in red brackets, zero as a dash — the office sheet's own format.
MONEY = "#,##0;[Red]\\(#,##0\\);\\–"
COUNT = "#,##0;[Red]\\(#,##0\\);\\–"

COLUMNS = [
    # (title, width, kind)
    ("MCC", 21, "text"),
    ("MAIT name", 28, "text"),
    ("Vendor code", 17, "text"),
    ("AI performed", 13, "count"),
    ("Conventional", 13, "count"),
    ("Sex sorted", 11, "count"),
    ("Unsettled AI", 12, "count"),
    ("Gross incentive (₹)", 18, "money"),
    ("Material deduction (₹)", 18, "money"),
    ("Unsettled recovery (₹)", 18, "money"),
    ("Net payable (₹)", 17, "money"),
    ("Finance paid (₹)", 16, "money"),
    ("TDS (₹)", 14, "money"),
    ("TDS % of net", 12, "percent"),
    ("Payment record", 23, "text"),
    ("Settled since", 12, "count"),
    ("Credit due (₹)", 15, "money"),
]
LAST_COL = get_column_letter(len(COLUMNS))
HEADER_ROW = 5


def month_label(run: MaitPaymentRun) -> str:
    return run.month.strftime("%B %Y").upper()


def _summary_sheet(sheet, run, rows, totals) -> None:
    sheet.title = "MAIT Summary"
    sheet.sheet_view.showGridLines = False

    sheet.merge_cells(f"A1:{LAST_COL}1")
    title = sheet["A1"]
    title.value = f"{month_label(run)} | MAIT PAYMENT RECONCILIATION"
    title.font, title.fill = TITLE_FONT, BAND_FILL
    title.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    for col in range(2, len(COLUMNS) + 1):
        sheet.cell(row=1, column=col).fill = BAND_FILL
    sheet.row_dimensions[1].height = 26

    first, last = HEADER_ROW + 1, HEADER_ROW + len(rows)
    kpis = [
        ("A2", "AI performed", "B2", f"=SUM(D{first}:D{last})" if rows else 0),
        ("D2", "Finance AI count", "E2", totals["finance_ai_count"]),
        ("G2", "AI gap", "H2", '=IF(E2="","",B2-E2)'),
        ("J2", "Settled since payment", "K2", f"=SUM(P{first}:P{last})" if rows else 0),
    ]
    for label_ref, label, value_ref, value in kpis:
        sheet[label_ref].value, sheet[label_ref].font = label, KPI_LABEL
        sheet[value_ref].value, sheet[value_ref].font = value, KPI_VALUE
        sheet[value_ref].number_format = "#,##0"
        sheet[value_ref].alignment = Alignment(horizontal="left")

    sheet.merge_cells(f"A3:{LAST_COL}3")
    note = sheet["A3"]
    paid_on = timezone.localtime(run.updated_at).strftime("%d %b %Y")
    note.value = (
        f"Finance paid from {run.source_filename or 'the Finance payment sheet'}, recorded "
        f"{paid_on}. Unsettled AI frozen at payment; 'Settled since' counts those members have "
        "settled after it, and 'Credit due' is the recovery now owed back to the MAIT."
    )
    note.font = NOTE_FONT
    note.alignment = Alignment(wrap_text=True, vertical="top")
    sheet.row_dimensions[3].height = 28

    for index, (heading, width, _kind) in enumerate(COLUMNS, start=1):
        cell = sheet.cell(row=HEADER_ROW, column=index, value=heading)
        cell.font, cell.fill, cell.border = BAND_FONT, BAND_FILL, GRID
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.row_dimensions[HEADER_ROW].height = 32

    for offset, row in enumerate(rows):
        r = HEADER_ROW + 1 + offset
        line = row.line
        values = [
            line.mcc_name,
            line.mait_name,
            line.vendor_code,
            line.ai_performed,
            line.conventional_ai,
            line.sexed_ai,
            line.unsettled_ai,
            line.gross_incentive,
            line.material_deduction,
            line.unsettled_recovery,
            line.net_payable,
            line.finance_paid if line.has_payment_record else None,
            f'=IF(AND(ISNUMBER(L{r}),K{r}>0),K{r}-L{r},"")',
            f'=IF(ISNUMBER(M{r}),M{r}/K{r},"")',
            row.payment_record,
            row.settled_since,
            row.credit_due,
        ]
        for index, value in enumerate(values, start=1):
            kind = COLUMNS[index - 1][2]
            cell = sheet.cell(row=r, column=index, value=value)
            cell.border = GRID
            if kind == "money":
                cell.number_format = MONEY
            elif kind == "count":
                cell.number_format = COUNT
            elif kind == "percent":
                cell.number_format = "0.0%"
            else:
                # Vendor codes as text, so Excel keeps every digit.
                cell.number_format = "@"
        if row.credit_due:
            for col in (16, 17):
                sheet.cell(row=r, column=col).fill = CREDIT_FILL

    total_row = HEADER_ROW + len(rows) + 1
    sheet.cell(row=total_row, column=1, value="TOTAL")
    for index, (_heading, _width, kind) in enumerate(COLUMNS, start=1):
        cell = sheet.cell(row=total_row, column=index)
        cell.font, cell.fill, cell.border = BAND_FONT, BAND_FILL, GRID
        if kind in ("money", "count") and rows:
            letter = get_column_letter(index)
            cell.value = f"=SUM({letter}{first}:{letter}{last})"
            cell.number_format = MONEY if kind == "money" else COUNT
        elif kind == "percent" and rows:
            # The month's TDS over the net payable it was taken from (paid rows only).
            paid_base = f"SUMPRODUCT(--ISNUMBER(M{first}:M{last}),K{first}:K{last})"
            cell.value = f'=IFERROR(M{total_row}/{paid_base},"")'
            cell.number_format = "0.0%"
    if rows:
        sheet.cell(row=total_row, column=15, value=f"{totals['no_payment_record']} without record")

    sheet.freeze_panes = f"C{HEADER_ROW + 1}"
    sheet.auto_filter.ref = f"A{HEADER_ROW}:{LAST_COL}{max(last, HEADER_ROW)}"
    sheet.print_options.horizontalCentered = True
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True


def _notes_sheet(sheet, run, totals) -> None:
    sheet.title = "Notes"
    sheet.column_dimensions["A"].width = 28
    sheet.column_dimensions["B"].width = 110
    for index, heading in enumerate(("Source / interpretation", "Detail"), start=1):
        cell = sheet.cell(row=1, column=index, value=heading)
        cell.font, cell.fill = BAND_FONT, BAND_FILL
    unmatched = ", ".join(
        f"{entry['vendor_code']} (₹{float(entry['paid']):,.0f})" for entry in run.unmatched
    )
    notes = [
        (
            "Operational source",
            "Mait AI payout for the month: completed AI events, straws and consumables "
            "issued, and the payout scheme, frozen when Finance's payment was recorded.",
        ),
        ("Finance source", run.source_filename or "Finance payment sheet uploaded in Mait AI."),
        (
            "Matching",
            "By vendor code. A MAIT with no row in Finance's sheet shows 'No payment "
            "record' and zero paid; that is not a bank confirmation.",
        ),
        (
            "Material deduction",
            "Semen straws (conventional and sex-sorted), LN2, sheaths, gloves "
            "and tagging issued or added by admin in the month, at the rates in force.",
        ),
        (
            "Unsettled AI",
            "The MAIT's AI in the month whose member charge was not yet recovered "
            "from milk when the payment was recorded. The per-AI commission is held back for each "
            "(Unsettled recovery).",
        ),
        (
            "Settled since",
            "Of those, how many members have settled since (read live on every "
            "download). Credit due is the commission held back for them, owed back to the MAIT.",
        ),
        (
            "TDS",
            "TDS = Net payable - Finance paid, for MAITs Finance paid. TDS % is that "
            "amount as a share of net payable (e.g. 20% where Finance deducted at the "
            "higher rate). Blank where there is no payment record.",
        ),
        (
            "Finance AI count",
            (
                f"{totals['finance_ai_count']:,} as entered with Finance's sheet."
                if totals["finance_ai_count"] is not None
                else "Not entered."
            ),
        ),
        ("Unmatched Finance rows", unmatched or "None: every Finance row matched a MAIT."),
        ("Generated", timezone.localtime().strftime("%d %b %Y %H:%M") + " from Mait AI."),
    ]
    for offset, (label, detail) in enumerate(notes, start=2):
        sheet.cell(row=offset, column=1, value=label).font = Font(bold=True)
        cell = sheet.cell(row=offset, column=2, value=detail)
        cell.alignment = Alignment(wrap_text=True, vertical="top")


def build_summary_workbook(run: MaitPaymentRun) -> tuple[Workbook, list, dict]:
    rows = summary_rows(run)
    totals = summary_totals(run, rows)
    workbook = Workbook()
    _summary_sheet(workbook.active, run, rows, totals)
    _notes_sheet(workbook.create_sheet(), run, totals)
    workbook.properties.title = f"MAIT payment reconciliation {run.month:%B %Y}"
    workbook.properties.creator = "Mait AI"
    return workbook, rows, totals


def summary_workbook_response(run: MaitPaymentRun) -> tuple[HttpResponse, dict]:
    workbook, _rows, totals = build_summary_workbook(run)
    buffer = BytesIO()
    workbook.save(buffer)
    response = HttpResponse(
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    filename = f"MAIT_{run.month:%B_%Y}_Payment_Summary.xlsx"
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response, totals
