"""
The MAIT Payment Summary: a month's payout reconciled against what Finance actually paid.

The Mait payment sheet (``payout``) says what each MAIT is owed. This says what happened next:
Finance's own payment sheet is uploaded, matched to MAITs by vendor code, and the month is
**frozen** beside it, one ``MaitPaymentLine`` per MAIT:

* AI performed, conventional and sex-sorted, from the payout;
* **Unsettled AI**: the MAIT's AI in the month whose member charge was still not recovered
  from milk when the payment was recorded. The per-AI commission (₹220) is held back from the
  MAIT for each (``Unsettled recovery``), as the office's sheet does;
* gross incentive, material deduction (straws and consumables, tagging included) and
  ``net payable = gross - material deduction - unsettled recovery``;
* Finance paid, and whether Finance's sheet had a row for the MAIT at all.

Frozen because a paid month must not move. What changes afterwards is reported next to it:
``settled since`` counts the frozen unsettled AI that members have settled since, and the
commission held back for them is shown as a credit due to the MAIT.

Which AI is unsettled is read off the member's carry-forward ledger (``masterdata.procurement``):
a member with an outstanding balance still owes the charges of her **newest** milk-deducted AI
up to that balance, since milk recovers the oldest charge first.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import transaction

from apps.ai_events.models import AIEvent
from apps.core.timeframe import start_of_day
from apps.payments.models import MaitPaymentLine, MaitPaymentRun, MaitPayoutScheme, Payment
from apps.payments.payout import build_payout, month_bounds

ZERO = Decimal("0")


# --------------------------------------------------------------------------------------
# Unsettled AI
# --------------------------------------------------------------------------------------
def unsettled_event_ids() -> set[int]:
    """Every completed, milk-deducted AI whose member charge is not yet recovered, right now."""
    from apps.dashboard.exception_details import unsettled_ai_ledgers
    from apps.masterdata.procurement import outstanding_balance

    ledgers = unsettled_ai_ledgers()
    if not ledgers:
        return set()
    owed = {mid: outstanding_balance(ledger) for mid, ledger in ledgers.items()}

    events = (
        AIEvent.objects.filter(
            owner_type=AIEvent.OwnerType.MEMBER,
            member_id__in=owed.keys(),
            status=AIEvent.Status.COMPLETED,
            payment__mode=Payment.Mode.DEDUCTION,
        )
        .order_by("member_id", "-completed_at", "-id")
        .values_list("id", "member_id", "payment__amount")
    )
    unsettled: set[int] = set()
    remaining: dict[int, Decimal] = dict(owed)
    for event_id, member_id, amount in events:
        left = remaining.get(member_id, ZERO)
        if left <= 0:
            continue
        unsettled.add(event_id)
        remaining[member_id] = left - (amount or ZERO)
    return unsettled


def _unsettled_by_mait(first: date, last: date, scheme) -> dict[int, list[dict]]:
    """``{mait_id: [{"id", "recovery"}]}`` for the month's AI that are unsettled now."""
    ids = unsettled_event_ids()
    if not ids:
        return {}
    rate = str(scheme.commission_per_ai or ZERO)
    out: dict[int, list[dict]] = defaultdict(list)
    rows = AIEvent.objects.filter(
        id__in=ids,
        completed_at__gte=start_of_day(first),
        completed_at__lt=start_of_day(last),
    ).values_list("id", "mait_id")
    for event_id, mait_id in rows.order_by("id"):
        out[mait_id].append({"id": event_id, "recovery": rate})
    return dict(out)


# --------------------------------------------------------------------------------------
# Finance's payment sheet
# --------------------------------------------------------------------------------------
_VENDOR_HEADERS = ("vendor code", "vendor no", "vendor", "sahayak vendor code", "vendor id")
#: Paid-amount headings, best first. "Net payable" is the office's figure, not Finance's.
_PAID_HEADERS = (
    "finance paid",
    "paid amount",
    "amount paid",
    "paid",
    "net paid",
    "net amount",
    "payment amount",
    "transfer amount",
    "amount",
)


class FinanceSheetError(ValueError):
    """Finance's sheet could not be read: the message says what to fix."""


def normalise_vendor_code(value) -> str:
    """``9900000016``, ``9900000016.0`` and ``' 9900000016 '`` are the same vendor."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    if re.fullmatch(r"\d+\.0+", text):
        text = text.split(".")[0]
    return text


def _to_money(value) -> Decimal | None:
    if value is None or value == "":
        return None
    if isinstance(value, int | float | Decimal):
        return Decimal(str(value))
    text = re.sub(r"[₹,\s]", "", str(value))
    if text in ("", "-", "–"):
        return None
    negative = text.startswith("(") and text.endswith(")")
    try:
        amount = Decimal(text.strip("()"))
    except InvalidOperation:
        return None
    return -amount if negative else amount


def _match_header(cells: list, wanted: tuple[str, ...]) -> int | None:
    """The column whose heading best matches ``wanted`` (earlier names win)."""
    names = [re.sub(r"[^a-z ]", " ", str(c or "").lower()) for c in cells]
    names = [" ".join(n.split()) for n in names]
    for want in wanted:
        for index, name in enumerate(names):
            if name == want:
                return index
    for want in wanted:
        for index, name in enumerate(names):
            if want in name and "payable" not in name:
                return index
    return None


def parse_finance_sheet(file) -> dict[str, Decimal]:
    """
    ``{vendor_code: paid}`` from Finance's payment workbook.

    Reads the first sheet, finds the heading row (within the first 20 rows) by a vendor-code
    column and a paid-amount column, and sums the amount per vendor (Finance may split a
    payment over two lines). Rows without a vendor code (totals, blanks) are skipped.
    """
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(file, read_only=True, data_only=True)
    except Exception as exc:  # not an xlsx, or a damaged one
        raise FinanceSheetError("That file is not an Excel workbook (.xlsx).") from exc
    sheet = workbook.worksheets[0]
    rows = list(sheet.iter_rows(values_only=True))
    workbook.close()

    header_at = vendor_col = paid_col = None
    for index, cells in enumerate(rows[:20]):
        vendor_col = _match_header(list(cells), _VENDOR_HEADERS)
        paid_col = _match_header(list(cells), _PAID_HEADERS)
        if vendor_col is not None and paid_col is not None and vendor_col != paid_col:
            header_at = index
            break
    if header_at is None:
        raise FinanceSheetError(
            "Could not find a vendor code column and a paid amount column in the first sheet. "
            "Expected headings like 'Vendor code' and 'Paid amount'."
        )

    paid: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for cells in rows[header_at + 1 :]:
        if not cells or max(vendor_col, paid_col) >= len(cells):
            continue
        code = normalise_vendor_code(cells[vendor_col])
        if not code or not re.search(r"\d", code):
            continue
        amount = _to_money(cells[paid_col])
        if amount is None:
            continue
        paid[code] += amount
    if not paid:
        raise FinanceSheetError("The sheet has the right headings but no payment rows under them.")
    return dict(paid)


# --------------------------------------------------------------------------------------
# Recording a month
# --------------------------------------------------------------------------------------
@transaction.atomic
def record_payment(
    *,
    year: int,
    month: int,
    paid: dict[str, Decimal],
    finance_ai_count=None,
    filename: str = "",
    user=None,
) -> MaitPaymentRun:
    """
    Record Finance's payment for a month.

    First time: freezes the month's payout and unsettled AI into lines, then sets each line's
    Finance paid. Again: only the paid amounts (and the Finance AI count) are replaced.
    """
    first, last = month_bounds(year, month)
    run, created = MaitPaymentRun.objects.select_for_update().get_or_create(month=first)

    if created:
        report = build_payout(year, month)
        unsettled = _unsettled_by_mait(first, last, report["scheme"])
        lines = []
        for row in report["rows"]:
            events = unsettled.get(row.mait_id, [])
            recovery = sum((Decimal(e["recovery"]) for e in events), ZERO)
            material = row.deduction + row.tagging
            lines.append(
                MaitPaymentLine(
                    run=run,
                    mait_id=row.mait_id,
                    mcc_name=row.mcc_name,
                    mait_name=row.mait_name,
                    vendor_code=normalise_vendor_code(row.vendor_code),
                    ai_performed=row.ai_performed,
                    conventional_ai=row.conventional_ai_performed,
                    sexed_ai=row.sexed_ai_performed,
                    unsettled_ai=len(events),
                    unsettled_events=events,
                    gross_incentive=row.gross,
                    material_deduction=material,
                    unsettled_recovery=recovery,
                    net_payable=row.gross - material - recovery,
                )
            )
        MaitPaymentLine.objects.bulk_create(lines)

    lines = list(run.lines.all())
    by_code = {line.vendor_code: line for line in lines if line.vendor_code}
    for line in lines:
        line.finance_paid = paid.get(line.vendor_code) if line.vendor_code else None
    MaitPaymentLine.objects.bulk_update(lines, ["finance_paid"])

    run.unmatched = [
        {"vendor_code": code, "paid": str(amount)}
        for code, amount in sorted(paid.items())
        if code not in by_code
    ]
    run.finance_ai_count = finance_ai_count
    run.source_filename = filename[:255]
    run.recorded_by = user
    run.save()
    return run


# --------------------------------------------------------------------------------------
# Reading a month
# --------------------------------------------------------------------------------------
@dataclass
class SummaryRow:
    line: MaitPaymentLine
    settled_since: int
    credit_due: Decimal

    @property
    def tds(self) -> Decimal | None:
        """
        TDS Finance deducted: net payable less what Finance paid.

        ``None`` when Finance's sheet has no row for the MAIT (nothing was paid, so nothing
        was deducted) or when nothing was payable.
        """
        if not self.line.has_payment_record or self.line.net_payable <= 0:
            return None
        return self.line.net_payable - self.line.finance_paid

    @property
    def tds_rate(self) -> Decimal | None:
        """TDS as a share of net payable, e.g. ``0.01`` for 1%."""
        if self.tds is None:
            return None
        return (self.tds / self.line.net_payable).quantize(Decimal("0.0001"))

    @property
    def payment_record(self) -> str:
        return "Matched" if self.line.has_payment_record else "No payment record"


def summary_rows(run: MaitPaymentRun) -> list[SummaryRow]:
    """The run's frozen lines, with what has been settled since they were frozen."""
    still_unsettled = unsettled_event_ids()
    out = []
    for line in run.lines.all():
        settled = [e for e in line.unsettled_events if e["id"] not in still_unsettled]
        out.append(
            SummaryRow(
                line=line,
                settled_since=len(settled),
                credit_due=sum((Decimal(e["recovery"]) for e in settled), ZERO),
            )
        )
    out.sort(key=lambda r: (not r.line.mcc_name, r.line.mcc_name.upper(), r.line.mait_name.upper()))
    return out


def _rate(rows: list[SummaryRow]) -> Decimal | None:
    """TDS across the month, as a share of the net payable it was taken from."""
    base = sum((r.line.net_payable for r in rows if r.tds is not None), ZERO)
    if not base:
        return None
    return (sum((r.tds for r in rows if r.tds is not None), ZERO) / base).quantize(
        Decimal("0.0001")
    )


def summary_totals(run: MaitPaymentRun, rows: list[SummaryRow]) -> dict:
    ai = sum(r.line.ai_performed for r in rows)
    return {
        "maits": len(rows),
        "ai_performed": ai,
        "conventional_ai": sum(r.line.conventional_ai for r in rows),
        "sexed_ai": sum(r.line.sexed_ai for r in rows),
        "unsettled_ai": sum(r.line.unsettled_ai for r in rows),
        "settled_since": sum(r.settled_since for r in rows),
        "gross_incentive": sum((r.line.gross_incentive for r in rows), ZERO),
        "material_deduction": sum((r.line.material_deduction for r in rows), ZERO),
        "unsettled_recovery": sum((r.line.unsettled_recovery for r in rows), ZERO),
        "net_payable": sum((r.line.net_payable for r in rows), ZERO),
        "finance_paid": sum((r.line.finance_paid or ZERO for r in rows), ZERO),
        "tds": sum((r.tds for r in rows if r.tds is not None), ZERO),
        "credit_due": sum((r.credit_due for r in rows), ZERO),
        "no_payment_record": sum(1 for r in rows if not r.line.has_payment_record),
        "tds_rate": _rate(rows),
        "finance_ai_count": run.finance_ai_count,
        "ai_gap": (ai - run.finance_ai_count) if run.finance_ai_count is not None else None,
    }


def current_scheme() -> MaitPayoutScheme:
    return MaitPayoutScheme.current()
