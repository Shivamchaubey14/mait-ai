"""
The MAIT Payment Summary endpoints: record Finance's payment for a month, then view and
download the reconciliation month by month. See ``payment_summary`` for what is frozen and why.
"""

from __future__ import annotations

from datetime import date

from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from apps.accounts.models import PortalSection
from apps.core.models import AuditLog
from apps.core.permissions import IsAdmin, in_section
from apps.core.services import record_audit
from apps.payments.models import MaitPaymentRun
from apps.payments.payment_summary import (
    FinanceSheetError,
    parse_finance_sheet,
    record_payment,
    summary_rows,
    summary_totals,
)
from apps.payments.payment_summary_export import summary_workbook_response
from apps.payments.reports import EARLIEST

#: An upload is a spreadsheet of a few hundred rows; anything this big is the wrong file.
MAX_UPLOAD_BYTES = 5 * 1024 * 1024


def _paid_month(raw: str) -> date:
    """A finished month, as ``YYYY-MM``. The current month has not been paid yet."""
    try:
        year, month = (raw or "").strip().split("-")
        asked = date(int(year), int(month), 1)
    except (ValueError, TypeError) as exc:
        raise ValidationError({"month": "Expected YYYY-MM."}) from exc
    if asked < EARLIEST or asked >= timezone.localdate().replace(day=1):
        raise ValidationError({"month": "Choose a month that has finished."})
    return asked


def _money(value) -> str | None:
    return None if value is None else str(value)


def _totals(totals: dict) -> dict:
    return {key: (str(v) if hasattr(v, "quantize") else v) for key, v in totals.items()}


def _run_head(run: MaitPaymentRun, totals: dict) -> dict:
    return {
        "month": f"{run.month:%Y-%m}",
        "label": f"{run.month:%B %Y}",
        "source_filename": run.source_filename,
        "recorded_at": run.updated_at.isoformat(),
        "recorded_by": getattr(run.recorded_by, "username", "") if run.recorded_by else "",
        "unmatched": run.unmatched,
        "totals": _totals(totals),
    }


@extend_schema(
    tags=["reports"],
    summary="MAIT Payment Summary: list paid months, or record Finance's payment for one",
    description=(
        "GET lists every month whose Finance payment has been recorded, newest first, with its "
        "totals.\n\nPOST (multipart) records one: `month` (YYYY-MM, a finished month), `file` "
        "(Finance's payment .xlsx, matched to MAITs by vendor code), optional "
        "`finance_ai_count`. The first upload for a month freezes its payout and unsettled AI; "
        "a later upload replaces only the paid amounts."
    ),
    responses={200: dict, 201: dict},
)
@api_view(["GET", "POST"])
@parser_classes([MultiPartParser, FormParser])
@permission_classes([IsAdmin, in_section(PortalSection.MAIT_PAYMENT)])
def payment_summaries(request):
    if request.method == "GET":
        out = []
        for run in MaitPaymentRun.objects.select_related("recorded_by"):
            rows = summary_rows(run)
            out.append(_run_head(run, summary_totals(run, rows)))
        return Response({"results": out})

    month = _paid_month(request.data.get("month"))
    upload = request.FILES.get("file")
    if upload is None:
        raise ValidationError({"file": "Attach Finance's payment sheet (.xlsx)."})
    if upload.size > MAX_UPLOAD_BYTES:
        raise ValidationError({"file": "That file is larger than 5 MB: is it the right one?"})

    raw_count = (request.data.get("finance_ai_count") or "").strip()
    finance_ai_count = None
    if raw_count:
        if not raw_count.isdigit():
            raise ValidationError({"finance_ai_count": "A whole number, or leave it empty."})
        finance_ai_count = int(raw_count)

    try:
        paid = parse_finance_sheet(upload)
    except FinanceSheetError as exc:
        raise ValidationError({"file": str(exc)}) from exc

    existed = MaitPaymentRun.objects.filter(month=month).exists()
    run = record_payment(
        year=month.year,
        month=month.month,
        paid=paid,
        finance_ai_count=finance_ai_count,
        filename=upload.name or "",
        user=request.user,
    )
    rows = summary_rows(run)
    totals = summary_totals(run, rows)
    record_audit(
        action=AuditLog.Action.UPDATE if existed else AuditLog.Action.CREATE,
        entity_type="mait_payment_run",
        entity_id=run.pk,
        request=request,
        meta={
            "month": f"{month:%Y-%m}",
            "file": run.source_filename,
            "finance_rows": len(paid),
            "unmatched": len(run.unmatched),
            "finance_paid": str(totals["finance_paid"]),
        },
    )
    return Response(
        _run_head(run, totals), status=status.HTTP_200_OK if existed else status.HTTP_201_CREATED
    )


@extend_schema(
    tags=["reports"],
    summary="One month's MAIT Payment Summary",
    description="Every MAIT's frozen row, with Finance paid, the gap, and the unsettled AI "
    "members have settled since.",
    responses={200: dict},
)
@api_view(["GET"])
@permission_classes([IsAdmin, in_section(PortalSection.MAIT_PAYMENT)])
def payment_summary_detail(request, month: str):
    run = get_object_or_404(MaitPaymentRun, month=_parse_any(month))
    rows = summary_rows(run)
    totals = summary_totals(run, rows)
    data = _run_head(run, totals)
    data["rows"] = [
        {
            "mcc_name": r.line.mcc_name,
            "mait_name": r.line.mait_name,
            "vendor_code": r.line.vendor_code,
            "ai_performed": r.line.ai_performed,
            "conventional_ai": r.line.conventional_ai,
            "sexed_ai": r.line.sexed_ai,
            "unsettled_ai": r.line.unsettled_ai,
            "gross_incentive": str(r.line.gross_incentive),
            "material_deduction": str(r.line.material_deduction),
            "unsettled_recovery": str(r.line.unsettled_recovery),
            "net_payable": str(r.line.net_payable),
            "finance_paid": _money(r.line.finance_paid),
            "payable_less_paid": str(r.payable_less_paid),
            "unpaid_gap": str(r.unpaid_gap),
            "payment_record": r.payment_record,
            "settled_since": r.settled_since,
            "credit_due": str(r.credit_due),
        }
        for r in rows
    ]
    return Response(data)


@extend_schema(
    tags=["reports"],
    summary="Download one month's MAIT Payment Summary as a workbook",
    description="The office's MAIT PAYMENT RECONCILIATION sheet for the month, plus a Notes tab.",
    responses={200: bytes},
)
@api_view(["GET"])
@permission_classes([IsAdmin, in_section(PortalSection.MAIT_PAYMENT)])
def payment_summary_export(request, month: str):
    run = get_object_or_404(MaitPaymentRun, month=_parse_any(month))
    response, totals = summary_workbook_response(run)
    record_audit(
        action=AuditLog.Action.PII_ACCESS,
        entity_type="report",
        entity_id="mait_payment_summary_export",
        request=request,
        meta={"month": f"{run.month:%Y-%m}", "maits": totals["maits"]},
    )
    return response


def _parse_any(raw: str) -> date:
    try:
        year, month = raw.split("-")
        return date(int(year), int(month), 1)
    except (ValueError, TypeError) as exc:
        raise ValidationError({"month": "Expected YYYY-MM."}) from exc
