"""
Service-request side effects of field work.

The one rule here: an insemination captured for a member *fulfils* the CRM request that asked for
it. The office has always described it that way ("a Mait closes one by doing the insemination"), and
this is where that closing actually happens — booked the moment an AI event completes, so the
handset's home bell (which counts *open* requests) clears on its own once the work is really done,
offline captures included (the close runs when the queued capture reaches the server).
"""

from __future__ import annotations

import logging

from django.utils import timezone

from apps.core.services import record_audit

from .models import AIServiceRequest

logger = logging.getLogger(__name__)


def close_request_for_event(event, *, actor=None) -> AIServiceRequest | None:
    """
    Complete the open CRM request this insemination fulfils, if any. Returns it, or ``None``.

    Matches on the member the event served: her oldest still-open request is the one this AI
    answers. A non-member capture fulfils nothing (requests are member-only). Idempotent — a
    request already completed is not re-matched, so a replay or a second insemination for the same
    member is a safe no-op. Best-effort: never raises into the completion that called it.
    """
    if getattr(event, "member_id", None) is None:
        return None

    try:
        request = (
            AIServiceRequest.objects.filter(
                member_id=event.member_id, status__in=AIServiceRequest.OPEN_STATUSES
            )
            .order_by("created_at")
            .first()
        )
        if request is None:
            return None

        request.status = AIServiceRequest.Status.COMPLETED
        if request.completed_at is None:
            request.completed_at = timezone.now()
        fields = ["status", "completed_at", "updated_at"]
        if request.ai_event_id is None:
            request.ai_event = event
            fields.append("ai_event")
        request.save(update_fields=fields)

        record_audit(
            action="state_change",
            entity_type="AIServiceRequest",
            entity_id=request.id,
            actor=actor,
            meta={"to": AIServiceRequest.Status.COMPLETED, "via_event": event.id},
        )
        return request
    except Exception:
        # The insemination is done and recorded; closing its request is bookkeeping and must never
        # undo or block the completion. A missed close is caught by the office view, not lost work.
        logger.warning(
            "Could not auto-close a service request for event %s",
            getattr(event, "id", "?"),
            exc_info=True,
        )
        return None
