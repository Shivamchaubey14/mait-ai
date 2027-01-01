"""
"Settled from MAIT payment": the unsettled AI that Finance recovered by docking the MAITs.

The office downloads the Unsettled AI list (``dashboard.reports.unsettled_export``); Finance marks
which members' balances it settled out of the MAITs' payment — the MAIT then collects the cash from
the member directly — and uploads the sheet back here. Each row is one member and the rupees
settled for her (the Unsettled export's **Outstanding balance** column).

Two things this is careful *not* to do:

* It never touches the milk carry-forward ledger (``masterdata.procurement``). The SUGAM demand and
  the MAIT Payment Summary still read the raw milk balance — the summary *must*, or it would credit
  a commission held back from a MAIT back to the very MAIT that covered the charge.
* It does not permanently exempt a member. The credit is applied against her *current* milk balance
  (``procurement.apply_settlement_credit``), so fresh AI she takes after a settlement surfaces again
  as the new shortfall, exactly as a new unsettled AI would.

See ``MaitAISettlement`` for the storage and why a re-upload of the same sheet replaces rather than
doubles.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from apps.masterdata.models import Member
from apps.payments.models import MaitAISettlement

# The parser shares Finance-sheet reading with the Payment Summary: the same money/header helpers,
# so a rupee column is read the same way whichever sheet it is on.
from apps.payments.payment_summary import FinanceSheetError, _match_header, _to_money

ZERO = Decimal("0")

#: Header names we will treat as the member code column, best first.
_CODE_HEADERS = ("member code", "member tr code", "member", "code")
#: The settled amount. "Outstanding balance" is what the Unsettled export calls it; the others let
#: Finance hand us a sheet that names the column their own way. "payable" is excluded in
#: ``_match_header`` already, which keeps this off the payout sheet's "net payable".
_AMOUNT_HEADERS = (
    "outstanding balance",
    "settled amount",
    "settled",
    "balance",
    "outstanding",
    "amount",
)
_NAME_HEADERS = ("member name", "name")
_VENDOR_HEADERS = ("sap vendor", "vendor", "sap vendor code")
_MPP_CODE_HEADERS = ("mpp code",)
_MPP_NAME_HEADERS = ("mpp name",)
_MAIT_HEADERS = ("ai done by mait", "ai done by", "mait", "mait name")


def _code(value) -> str:
    """A member code as text, keeping its leading zeros.

    Our own export writes the code as a text cell, so it round-trips whole. If Finance re-saved the
    sheet and Excel turned the column numeric, a leading zero is already lost in the file — there is
    nothing to recover here, so the row simply will not match a member and is reported back.
    """
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def parse_settlement_sheet(file) -> list[dict]:
    """Rows of ``{member_code, member_name, sap_vendor, mpp_code, mpp_name, mait_name, amount}``.

    Finds the heading row (within the first 20) by a member-code column and an amount column, then
    reads the rest of that row's columns by best-effort name. Skips rows with no code or no positive
    amount — a zero or blank balance settles nothing. Raises ``FinanceSheetError`` with a message
    that says what to fix when the sheet cannot be read.
    """
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(file, read_only=True, data_only=True)
    except Exception as exc:  # not an xlsx, or a damaged one
        raise FinanceSheetError("That file is not an Excel workbook (.xlsx).") from exc
    sheet = workbook.worksheets[0]
    rows = list(sheet.iter_rows(values_only=True))
    workbook.close()

    header_at = code_col = amount_col = None
    cols: dict[str, int | None] = {}
    for index, cells in enumerate(rows[:20]):
        cell_list = list(cells)
        code_col = _match_header(cell_list, _CODE_HEADERS)
        amount_col = _match_header(cell_list, _AMOUNT_HEADERS)
        if code_col is not None and amount_col is not None and code_col != amount_col:
            header_at = index
            cols = {
                "name": _match_header(cell_list, _NAME_HEADERS),
                "vendor": _match_header(cell_list, _VENDOR_HEADERS),
                "mpp_code": _match_header(cell_list, _MPP_CODE_HEADERS),
                "mpp_name": _match_header(cell_list, _MPP_NAME_HEADERS),
                "mait": _match_header(cell_list, _MAIT_HEADERS),
            }
            break
    if header_at is None:
        raise FinanceSheetError(
            "Could not find a member code column and a settled amount column in the first sheet. "
            "Expected the Unsettled AI export's own headings, e.g. 'Member code' and "
            "'Outstanding balance'."
        )

    def _cell(cells, key):
        col = cols.get(key)
        if col is None or col >= len(cells):
            return ""
        value = cells[col]
        return "" if value is None else str(value).strip()

    out: list[dict] = []
    for cells in rows[header_at + 1 :]:
        if not cells or max(code_col, amount_col) >= len(cells):
            continue
        code = _code(cells[code_col])
        if not code:
            continue
        amount = _to_money(cells[amount_col])
        if amount is None or amount <= ZERO:
            continue
        out.append(
            {
                "member_code": code,
                "member_name": _cell(cells, "name"),
                "sap_vendor": _cell(cells, "vendor"),
                "mpp_code": _cell(cells, "mpp_code"),
                "mpp_name": _cell(cells, "mpp_name"),
                "mait_name": _cell(cells, "mait"),
                "amount": amount,
            }
        )
    if not out:
        raise FinanceSheetError(
            "The sheet has the right headings but no rows with a member code and a settled amount."
        )
    return out


@transaction.atomic
def record_settlement(rows: list[dict], *, filename: str, user=None) -> dict:
    """Store a parsed settlement sheet, replacing any prior upload of the same filename.

    Resolves each member code to a member (an unresolved code is still stored, so the settled list
    is complete, but credits nobody). Returns a summary for the upload response.
    """
    filename = (filename or "")[:255]
    codes = [row["member_code"] for row in rows]
    members = {m.member_code: m for m in Member.objects.filter(member_code__in=codes)}

    # Same filename replaces: re-uploading the identical sheet must not double the credit.
    MaitAISettlement.objects.filter(source_filename=filename).delete()

    objects = []
    unmatched: list[str] = []
    for row in rows:
        member = members.get(row["member_code"])
        if member is None:
            unmatched.append(row["member_code"])
        objects.append(
            MaitAISettlement(
                member=member,
                member_code=row["member_code"],
                member_name=row.get("member_name", "") or (member.member_name if member else ""),
                sap_vendor=row.get("sap_vendor", "") or (member.sap_vendor_code if member else ""),
                mpp_code=row.get("mpp_code", "")
                or (member.mpp.mpp_code if member and member.mpp_id else ""),
                mpp_name=row.get("mpp_name", "")
                or (member.mpp.mpp_name if member and member.mpp_id else ""),
                mait_name=row.get("mait_name", ""),
                amount=row["amount"],
                source_filename=filename,
                recorded_by=user,
            )
        )
    MaitAISettlement.objects.bulk_create(objects)

    total = sum((obj.amount for obj in objects), ZERO)
    return {
        "rows": len(objects),
        "matched": len(objects) - len(unmatched),
        "unmatched": unmatched,
        "total": total,
    }


def settled_credit_by_member(member_ids=None) -> dict[int, Decimal]:
    """``{member_id: ₹ settled from MAIT payment}`` — the running credit per member.

    Summed across every uploaded sheet, so successive periods accumulate. Only matched rows (those
    tied to a member) count; an unmatched code credits nobody. ``member_ids`` narrows the query to a
    known set (the members currently carrying a raw balance), so the office view pays for one small
    query whatever the history.
    """
    query = MaitAISettlement.objects.filter(member__isnull=False)
    if member_ids is not None:
        ids = [mid for mid in member_ids if mid]
        if not ids:
            return {}
        query = query.filter(member_id__in=ids)
    return {
        row["member_id"]: row["total"] or ZERO
        for row in query.values("member_id").annotate(total=Sum("amount"))
    }
