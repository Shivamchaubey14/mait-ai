"""
The "settled from MAIT payment" endpoints: upload Finance's sheet of settled AI, and list what has
been uploaded. The downloadable workbook of settled rows lives with the other exports
(``dashboard.reports.settled_export``); see ``mait_settlement`` for what a settlement is and why it
never touches the milk carry-forward.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.cache import cache
from django.db.models import Count, Max, Sum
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
from apps.payments.mait_settlement import (
    FinanceSheetError,
    parse_settlement_sheet,
    record_settlement,
)
from apps.payments.models import MaitAISettlement

#: The dashboard's Unsettled AI panel is cached; a new settlement changes who is on it, so the
#: cache is dropped on upload. Kept in step with ``dashboard.views._CARRY_FORWARD_CACHE_KEY``.
_CARRY_FORWARD_CACHE_KEY = "dashboard:carry_forward:v1"

#: An upload is a spreadsheet of a few hundred rows; anything this big is the wrong file.
MAX_UPLOAD_BYTES = 5 * 1024 * 1024


@extend_schema(
    tags=["reports"],
    summary="Settled from MAIT payment: list uploaded settlement sheets, or upload one",
    description=(
        "GET returns a summary of what has been settled from the MAITs' payment — the running "
        "total and member count, and one entry per uploaded sheet.\n\n"
        "POST (multipart) uploads one: `file` is Finance's sheet — the Unsettled AI export with "
        "the balances it recovered from the MAITs (the member code and Outstanding balance "
        "column). Re-uploading a sheet of the same filename replaces it rather than doubling the "
        "credit. The response says how many rows matched a member and which codes did not."
    ),
    responses={200: dict, 201: dict},
)
@api_view(["GET", "POST"])
@parser_classes([MultiPartParser, FormParser])
@permission_classes([IsAdmin, in_section(PortalSection.REPORTS, PortalSection.EXCEPTIONS)])
def settlements(request):
    if request.method == "GET":
        totals = MaitAISettlement.objects.filter(member__isnull=False).aggregate(
            total=Sum("amount"), members=Count("member_id", distinct=True)
        )
        sheets = [
            {
                "source_filename": row["source_filename"],
                "rows": row["rows"],
                "matched": row["matched"],
                "total": str(row["total"] or Decimal("0")),
                "recorded_at": row["recorded_at"].isoformat() if row["recorded_at"] else None,
            }
            for row in MaitAISettlement.objects.values("source_filename")
            .annotate(
                rows=Count("id"),
                matched=Count("member_id"),
                total=Sum("amount"),
                recorded_at=Max("created_at"),
            )
            .order_by("-recorded_at")
        ]
        return Response(
            {
                "total": str(totals["total"] or Decimal("0")),
                "members": totals["members"] or 0,
                "sheets": sheets,
            }
        )

    upload = request.FILES.get("file")
    if upload is None:
        raise ValidationError({"file": "Attach Finance's settled-from-MAIT sheet (.xlsx)."})
    if upload.size > MAX_UPLOAD_BYTES:
        raise ValidationError({"file": "That file is larger than 5 MB: is it the right one?"})

    try:
        rows = parse_settlement_sheet(upload)
    except FinanceSheetError as exc:
        raise ValidationError({"file": str(exc)}) from exc

    existed = MaitAISettlement.objects.filter(source_filename=(upload.name or "")[:255]).exists()
    summary = record_settlement(rows, filename=upload.name or "", user=request.user)

    # The Unsettled AI panel and the shared office-ledgers read are both cached; a new settlement
    # moves who is on the list, so drop both at once — the panel summary and the dialog/export that
    # read the ledgers directly — so a just-settled member leaves the card immediately.
    from apps.dashboard.exception_details import forget_office_unsettled_ledgers

    cache.delete(_CARRY_FORWARD_CACHE_KEY)
    forget_office_unsettled_ledgers()

    record_audit(
        action=AuditLog.Action.UPDATE if existed else AuditLog.Action.CREATE,
        entity_type="mait_ai_settlement",
        entity_id=(upload.name or "")[:255],
        request=request,
        meta={
            "file": (upload.name or "")[:255],
            "rows": summary["rows"],
            "matched": summary["matched"],
            "unmatched": len(summary["unmatched"]),
            "total": str(summary["total"]),
        },
    )
    return Response(
        {
            "rows": summary["rows"],
            "matched": summary["matched"],
            "unmatched": summary["unmatched"],
            "total": str(summary["total"]),
        },
        status=status.HTTP_200_OK if existed else status.HTTP_201_CREATED,
    )
