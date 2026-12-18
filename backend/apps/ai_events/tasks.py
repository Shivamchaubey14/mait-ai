"""
Background jobs for AI events.

Evidence verification runs here, off the field user's critical path, after a proof photo has been
captured and committed. The view enqueues it with ``run_in_background`` once the capture's own
transaction has returned — never inside it — so the worker reads a row that is already on disk.

The task is a thin wrapper: all the thinking is in ``verification.run_verification`` (also
callable directly, which is how it is unit-tested). On any failure it records ``ERROR`` on the
result rather than crashing the worker, because a verification that could not run must be visible
to a reviewer, not silent.
"""

from __future__ import annotations

import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(name="apps.ai_events.tasks.verify_ai_event_evidence")
def verify_ai_event_evidence(event_id: int) -> dict:
    """Fingerprint-compare and risk-score one event's proof photo. Idempotent; see verification."""
    from .models import VerificationResult
    from .verification import run_verification

    try:
        result = run_verification(event_id)
    except Exception:
        logger.exception("Evidence verification failed for event %s", event_id)
        # Leave a visible marker so the dashboard shows the check did not complete.
        VerificationResult.objects.filter(event_id=event_id).update(
            status=VerificationResult.Status.ERROR
        )
        return {"event_id": event_id, "status": "error"}

    if result is None:
        return {"event_id": event_id, "status": "missing"}
    return {"event_id": event_id, "status": result.status, "risk": result.risk_level}


@shared_task(name="apps.ai_events.tasks.reconcile_near_duplicates")
def reconcile_near_duplicates() -> dict:
    """Rebuild near-duplicate matches across the whole corpus with a BK-tree (scheduled sweep)."""
    from .verification import reconcile_near_duplicates as _reconcile

    return _reconcile()


@shared_task(name="apps.ai_events.tasks.purge_refused_photos")
def purge_refused_photos() -> dict:
    """Delete refused selfie photos past ``PHOTO_GATE_RETENTION_DAYS``."""
    from .photo_gate import purge_expired

    return {"removed": purge_expired()}


@shared_task(name="apps.ai_events.tasks.check_proof_photo")
def check_proof_photo(event_id: int) -> dict:
    """Flag mode: AI-check an accepted proof photo and file it for the office if it fails."""
    from .photo_gate import check_accepted_photo

    return {"event_id": event_id, "result": check_accepted_photo(event_id)}
