"""
AI Service Verification & Fraud Monitoring — the admin surface over the verification results.

Six endpoints, all admin-only and behind the ``verification`` portal section:

* ``summary``  — the headline tiles: how many proofs, how many at each risk band, how many still
  unreviewed, duplicate/anomaly counts, and the recorded payment value sitting behind each band.
* ``list``     — the queue itself: flagged events, filterable by band, status, review state, Mait,
  MPP and date, newest first.
* ``duplicates`` — every event whose proof photo collides with another event's, each with the
  photos it collides with, so the duplicate tile opens onto the pictures rather than a number.
* ``selfies``  — every proof photo the selfie check failed (*Selfie taken*): the picture, what
  was missing, and whether it was refused or let through for review.
* ``detail``   — one event's whole evidence picture: both photos, the duplicate collisions, the
  GPS, the reasons, and the trail of review verdicts.
* ``review``   — record a reviewer's verdict (approve / reject / recapture / escalate /
  inconclusive) with a required reason. Appends to the audit trail; never moves money.

Everything is scoped to the plants the account may see (``apps.core.scoping``) and reads the
verification tables, never re-runs any image work. The money shown is recorded ``Payment`` amounts,
not an estimate — "do not fabricate financial numbers".
"""

from __future__ import annotations

import io
from datetime import date, timedelta

import django_filters
from django.db.models import Count, Prefetch, Q, Sum
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.generics import ListAPIView
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.accounts.models import PortalSection
from apps.core.models import AuditLog
from apps.core.permissions import IsAdmin, in_section
from apps.core.scoping import apply_scope
from apps.core.services import record_audit
from apps.core.timeframe import start_of_day

from . import photo_gate
from .models import (
    AIEvent,
    DuplicateMatch,
    ProofPhotoCheck,
    VerificationResult,
    VerificationReview,
)

VERIFICATION_PERMS = [IsAdmin, in_section(PortalSection.VERIFICATION)]

# The bands that make something worth a reviewer's time. Low is the ordinary, unremarkable capture.
FLAGGED_BANDS = (
    VerificationResult.Risk.MEDIUM,
    VerificationResult.Risk.HIGH,
    VerificationResult.Risk.CRITICAL,
)


def _scoped_results(request):
    """Verification results for the plants this account may see, newest first."""
    qs = VerificationResult.objects.select_related(
        "event",
        "event__mait",
        "event__mpp",
        "event__member",
        "event__non_member",
    )
    return apply_scope(qs, request, path="event__mpp__plant_code")


def _owner_name(event: AIEvent) -> str:
    if event.member_id:
        return event.member.member_name
    if event.non_member_id:
        return event.non_member.name
    return ""


def _scoped_selfies(request):
    """Photos that failed the selfie check, for the plants this account may see, newest first."""
    qs = ProofPhotoCheck.objects.select_related(
        "mait",
        "event",
        "event__mpp",
        "event__member",
        "event__non_member",
        "event__verification",
        "event__verification__reviewed_by",
    )
    return apply_scope(qs, request, path="event__mpp__plant_code")


#: Photos that were accepted (the AI went ahead) and so are the office's to verify. A refused
#: photo never reached the event; the Mait had to retake it.
ACCEPTED_OUTCOMES = (ProofPhotoCheck.Outcome.FLAGGED, ProofPhotoCheck.Outcome.ACCEPTED_AFTER_LIMIT)


def _review(event) -> dict:
    """The office's verdict on the event's evidence (AI Verification review), if any."""
    result = getattr(event, "verification", None)
    decision = getattr(result, "review_decision", "") or ""
    if not decision:
        return {"review_decision": "", "review_label": "", "reviewed_by": "", "reviewed_at": None}
    reviewer = result.reviewed_by
    return {
        "review_decision": decision,
        "review_label": result.get_review_decision_display(),
        "reviewed_by": (getattr(reviewer, "full_name", "") or str(reviewer)) if reviewer else "",
        "reviewed_at": result.reviewed_at,
    }


def _selfie_row(check: ProofPhotoCheck) -> dict:
    event = check.event
    return {
        **_review(event),
        # Accepted photos wait for the office; refused ones were retaken by the Mait.
        "needs_review": check.outcome in ACCEPTED_OUTCOMES
        and not getattr(getattr(event, "verification", None), "review_decision", ""),
        "id": check.id,
        "event_id": event.id,
        "created_at": check.created_at,
        "outcome": check.outcome,
        "outcome_label": check.get_outcome_display(),
        "is_selfie": check.is_selfie,
        "missing": check.missing,
        "explanation": (check.verdict or {}).get("explanation", ""),
        "message": check.message,
        "photo_url": check.photo_url,
        "thumbnail_url": check.thumbnail_url,
        "mait_name": check.mait.name if check.mait_id else "",
        "mait_code": check.mait.sahayak_vendor_code if check.mait_id else "",
        "mpp_code": event.mpp.mpp_code if event.mpp_id else "",
        "mpp_name": event.mpp.mpp_name if event.mpp_id else "",
        "owner_name": _owner_name(event),
        "event_status": event.status,
        # Whether the event has an evidence view to open (only once a photo was accepted).
        "has_evidence": bool(event.ai_photo_url),
    }


# --------------------------------------------------------------------------------------
# Summary
# --------------------------------------------------------------------------------------
@extend_schema(
    summary="AI verification summary tiles",
    description="Counts by risk band and review state, duplicate/anomaly totals, and the recorded "
    "payment value behind each band. Scoped to the account's plants.",
    responses={200: dict},
)
@api_view(["GET"])
@permission_classes(VERIFICATION_PERMS)
def summary(request):
    results = _scoped_results(request)

    by_risk = {
        row["risk_level"]: row["n"] for row in results.values("risk_level").annotate(n=Count("id"))
    }
    by_status = {
        row["status"]: row["n"] for row in results.values("status").annotate(n=Count("id"))
    }

    flagged = results.filter(risk_level__in=FLAGGED_BANDS)
    # Unreviewed work: flagged, and nobody has recorded a verdict yet.
    pending_review = flagged.filter(review_decision="").count()

    # Recorded money behind each band — the verified payment on each event, summed. Real figures,
    # not an estimate: this is what the dairy has actually paid out on evidence at this band.
    exposure_rows = (
        flagged.filter(event__payment__status="verified")
        .values("risk_level")
        .annotate(total=Sum("event__payment__amount"))
    )
    exposure = {row["risk_level"]: str(row["total"] or 0) for row in exposure_rows}

    # Duplicate alerts: events that collide with another's photo, exact or near.
    dup_events = (
        results.filter(event__duplicate_matches__isnull=False).values("event_id").distinct().count()
    )
    exact_dup_events = (
        results.filter(event__duplicate_matches__kind=DuplicateMatch.Kind.EXACT)
        .values("event_id")
        .distinct()
        .count()
    )
    gallery = flagged.filter(event__photo_source=AIEvent.PhotoSource.GALLERY).count()

    # The selfie gate: every photo that failed it, refused or let through, in scope.
    selfies = _scoped_selfies(request)
    selfie_counts = {
        row["outcome"]: row["n"] for row in selfies.values("outcome").annotate(n=Count("id"))
    }
    today = timezone.localdate()

    return Response(
        {
            "total": results.count(),
            "by_risk": {
                "low": by_risk.get("low", 0),
                "medium": by_risk.get("medium", 0),
                "high": by_risk.get("high", 0),
                "critical": by_risk.get("critical", 0),
            },
            "by_status": {
                "pending": by_status.get("pending", 0),
                "processed": by_status.get("processed", 0),
                "error": by_status.get("error", 0),
            },
            "flagged": flagged.count(),
            "pending_review": pending_review,
            "duplicate_events": dup_events,
            "exact_duplicate_events": exact_dup_events,
            "gallery_photos": gallery,
            "exposure": exposure,
            "selfies": {
                "total": sum(selfie_counts.values()),
                "refused": selfie_counts.get(ProofPhotoCheck.Outcome.REJECTED, 0),
                "accepted_after_limit": selfie_counts.get(
                    ProofPhotoCheck.Outcome.ACCEPTED_AFTER_LIMIT, 0
                ),
                "flagged": selfie_counts.get(ProofPhotoCheck.Outcome.FLAGGED, 0),
                # Accepted failing photos nobody in the office has verified yet.
                "to_verify": selfies.filter(outcome__in=ACCEPTED_OUTCOMES)
                .filter(
                    Q(event__verification__isnull=True) | Q(event__verification__review_decision="")
                )
                .count(),
                "maits": selfies.exclude(mait=None).values("mait_id").distinct().count(),
                # Instant bounds, not `created_at__date` (NULL on a MySQL without tz tables).
                "today": selfies.filter(
                    created_at__gte=start_of_day(today),
                    created_at__lt=start_of_day(today + timedelta(days=1)),
                ).count(),
                # Whether the check is actually running: mode, model, Ollama up, model pulled.
                "gate": photo_gate.status(),
            },
        }
    )


# --------------------------------------------------------------------------------------
# List
# --------------------------------------------------------------------------------------
class VerificationRowSerializer(serializers.Serializer):
    event_id = serializers.IntegerField()
    risk_level = serializers.CharField()
    risk_score = serializers.IntegerField()
    status = serializers.CharField()
    review_decision = serializers.CharField()
    reviewed = serializers.SerializerMethodField()
    performed_at = serializers.DateTimeField(source="event.performed_at")
    created_at = serializers.DateTimeField()
    mait_name = serializers.CharField(source="event.mait.name", default="")
    mpp_code = serializers.CharField(source="event.mpp.mpp_code", default="")
    mpp_name = serializers.CharField(source="event.mpp.mpp_name", default="")
    owner_name = serializers.SerializerMethodField()
    thumbnail_url = serializers.CharField(source="event.ai_photo_thumbnail_url", default="")
    duplicate_count = serializers.IntegerField(source="dup_count")
    reasons = serializers.JSONField()

    def get_reviewed(self, obj) -> bool:
        return bool(obj.review_decision)

    def get_owner_name(self, obj) -> str:
        return _owner_name(obj.event)


class VerificationFilter(django_filters.FilterSet):
    risk_level = django_filters.CharFilter(field_name="risk_level")
    status = django_filters.CharFilter(field_name="status")
    review_decision = django_filters.CharFilter(field_name="review_decision")
    reviewed = django_filters.BooleanFilter(method="filter_reviewed")
    flagged = django_filters.BooleanFilter(method="filter_flagged")
    mait = django_filters.NumberFilter(field_name="event__mait_id")
    mpp_code = django_filters.CharFilter(field_name="event__mpp__mpp_code")
    district_code = django_filters.CharFilter(field_name="event__mpp__district_code")
    village_code = django_filters.CharFilter(field_name="event__mpp__village_code")
    # On when the insemination happened, not when it was scored.
    from_date = django_filters.DateFilter(field_name="event__performed_at", lookup_expr="date__gte")
    to_date = django_filters.DateFilter(field_name="event__performed_at", lookup_expr="date__lte")
    search = django_filters.CharFilter(method="filter_search")

    class Meta:
        model = VerificationResult
        fields: list[str] = []

    def filter_reviewed(self, queryset, name, value):
        if value:
            return queryset.exclude(review_decision="")
        return queryset.filter(review_decision="")

    def filter_flagged(self, queryset, name, value):
        return queryset.filter(risk_level__in=FLAGGED_BANDS) if value else queryset

    def filter_search(self, queryset, name, value):
        return queryset.filter(
            Q(event__mait__name__icontains=value)
            | Q(event__mpp__mpp_name__icontains=value)
            | Q(event__member__member_name__icontains=value)
            | Q(event__non_member__name__icontains=value)
            | Q(event__straw_unique_no__icontains=value)
        )


class VerificationListView(ListAPIView):
    """The monitoring queue: flagged events, filterable, newest first."""

    permission_classes = VERIFICATION_PERMS
    serializer_class = VerificationRowSerializer
    filterset_class = VerificationFilter

    def get_queryset(self):
        return _scoped_results(self.request).annotate(
            dup_count=Count("event__duplicate_matches", distinct=True)
        )


# --------------------------------------------------------------------------------------
# Duplicates
# --------------------------------------------------------------------------------------
DUPLICATES_PAGE_MAX = 100


def _match_row(m: DuplicateMatch) -> dict:
    other = m.matched_event
    return {
        "matched_event_id": m.matched_event_id,
        "kind": m.kind,
        "distance": m.distance,
        "mait_name": other.mait.name if other.mait_id else "",
        "performed_at": other.performed_at,
        # Root-relative, like every proof photo here; the portal builds the URL.
        "thumbnail_url": other.ai_photo_thumbnail_url,
        "photo_url": other.ai_photo_url,
    }


@extend_schema(
    summary="Events whose proof photo matches another event's",
    description="The rows behind the duplicate tile: each event with a duplicate collision, newest "
    "first, with the photos it collides with. `kind=exact` keeps only events with an identical "
    "photo on file. Paged with `limit` (at most 100) and `offset`.",
    responses={200: dict},
)
@api_view(["GET"])
@permission_classes(VERIFICATION_PERMS)
def duplicates(request):
    kind = request.query_params.get("kind", "")
    if kind not in ("", DuplicateMatch.Kind.EXACT, DuplicateMatch.Kind.NEAR):
        raise ValidationError({"kind": "Use exact or near."})
    try:
        limit = min(max(int(request.query_params.get("limit", 50)), 1), DUPLICATES_PAGE_MAX)
        offset = max(int(request.query_params.get("offset", 0)), 0)
    except ValueError:
        raise ValidationError({"limit": "limit and offset must be whole numbers."}) from None

    results = _scoped_results(request).filter(event__duplicate_matches__isnull=False)
    if kind:
        results = results.filter(event__duplicate_matches__kind=kind)
    results = results.distinct().order_by("-event__performed_at", "-id")

    total = results.count()
    exact = (
        _scoped_results(request)
        .filter(event__duplicate_matches__kind=DuplicateMatch.Kind.EXACT)
        .values("event_id")
        .distinct()
        .count()
    )
    page = results.prefetch_related(
        Prefetch(
            "event__duplicate_matches",
            queryset=DuplicateMatch.objects.select_related(
                "matched_event", "matched_event__mait"
            ).order_by("distance", "id"),
        )
    )[offset : offset + limit]

    rows = []
    for result in page:
        event = result.event
        matches = [_match_row(m) for m in event.duplicate_matches.all()]
        rows.append(
            {
                "event_id": event.id,
                "risk_level": result.risk_level,
                "review_decision": result.review_decision,
                "performed_at": event.performed_at,
                "mait_name": event.mait.name if event.mait_id else "",
                "mpp_code": event.mpp.mpp_code if event.mpp_id else "",
                "mpp_name": event.mpp.mpp_name if event.mpp_id else "",
                "owner_name": _owner_name(event),
                "thumbnail_url": event.ai_photo_thumbnail_url,
                "photo_url": event.ai_photo_url,
                "exact_count": sum(1 for m in matches if m["kind"] == DuplicateMatch.Kind.EXACT),
                "matches": matches,
            }
        )
    return Response({"count": total, "exact_events": exact, "results": rows})


# --------------------------------------------------------------------------------------
# Selfie taken
# --------------------------------------------------------------------------------------
SELFIES_PAGE_MAX = 100


@extend_schema(
    summary="Proof photos that failed the selfie check",
    description="Every proof photo that failed the selfie check — a selfie, or a frame missing the "
    "Mait, gloves, the AI gun or the animal — newest first, with what was missing, what was "
    "done with it (`flagged`: accepted for the office to verify; `rejected`; "
    "`accepted_after_limit`) and the office's review verdict (`review_decision`, `needs_review`). "
    "Filter with `outcome`, `review` (`pending` = accepted and not yet verified, `done`), "
    "`search` (Mait name or code, MPP, farmer), `from_date` and `to_date`. Paged with `limit` "
    "(at most 100) and `offset`. Scoped to the account's plants.",
    responses={200: dict},
)
@api_view(["GET"])
@permission_classes(VERIFICATION_PERMS)
def selfies(request):
    params = request.query_params
    try:
        limit = min(max(int(params.get("limit", 50)), 1), SELFIES_PAGE_MAX)
        offset = max(int(params.get("offset", 0)), 0)
    except ValueError:
        raise ValidationError({"limit": "limit and offset must be whole numbers."}) from None

    qs = _scoped_selfies(request)
    outcome = params.get("outcome", "")
    if outcome:
        if outcome not in ProofPhotoCheck.Outcome.values:
            raise ValidationError({"outcome": "Unknown outcome."})
        qs = qs.filter(outcome=outcome)
    review = params.get("review", "")
    if review == "pending":
        qs = qs.filter(outcome__in=ACCEPTED_OUTCOMES).filter(
            Q(event__verification__isnull=True) | Q(event__verification__review_decision="")
        )
    elif review == "done":
        qs = qs.filter(event__verification__isnull=False).exclude(
            event__verification__review_decision=""
        )
    elif review:
        raise ValidationError({"review": "Use pending or done."})
    search = (params.get("search") or "").strip()
    if search:
        qs = qs.filter(
            Q(mait__name__icontains=search)
            | Q(mait__sahayak_vendor_code__icontains=search)
            | Q(event__mpp__mpp_code__icontains=search)
            | Q(event__mpp__mpp_name__icontains=search)
            | Q(event__member__member_name__icontains=search)
            | Q(event__non_member__name__icontains=search)
        )
    # Instant bounds, not `created_at__date` (NULL on a MySQL without tz tables).
    try:
        if params.get("from_date"):
            qs = qs.filter(created_at__gte=start_of_day(date.fromisoformat(params["from_date"])))
        if params.get("to_date"):
            day_after = date.fromisoformat(params["to_date"]) + timedelta(days=1)
            qs = qs.filter(created_at__lt=start_of_day(day_after))
    except ValueError:
        raise ValidationError({"from_date": "Dates are YYYY-MM-DD."}) from None

    total = qs.count()
    rows = [_selfie_row(check) for check in qs[offset : offset + limit]]
    return Response({"count": total, "results": rows})


@extend_schema(
    summary="Check a photo with the AI proof-photo check",
    description="Runs the same server-side check the Mait's upload goes through (a selfie, or a "
    "frame missing the Mait, gloves, the AI gun or the animal) on a photo sent as multipart "
    "`photo` (JPEG, PNG or WebP, at most 10 MB). Nothing is stored. `status` is `pass`, `fail` "
    "or `unavailable` — the last when the model is off or cannot be reached; it is never "
    "reported as a pass.",
    request={
        "multipart/form-data": {
            "type": "object",
            "properties": {"photo": {"type": "string", "format": "binary"}},
            "required": ["photo"],
        }
    },
    responses={200: dict},
)
@api_view(["POST"])
@parser_classes([MultiPartParser])
@permission_classes(VERIFICATION_PERMS)
def photo_check(request):
    upload = request.FILES.get("photo")
    if upload is None:
        raise ValidationError({"photo": "Attach a photo."})
    if upload.size > photo_gate.ADMIN_CHECK_MAX_BYTES:
        raise ValidationError({"photo": "The photo is larger than 10 MB."})
    raw = upload.read()
    try:
        from PIL import Image

        with Image.open(io.BytesIO(raw)) as image:
            kind = image.format
            image.verify()
    except Exception:
        raise ValidationError({"photo": "This file is not a photo that can be read."}) from None
    if kind not in photo_gate.ADMIN_CHECK_FORMATS:
        raise ValidationError({"photo": "Use a JPEG, PNG or WebP photo."})
    return Response(photo_gate.admin_check(raw))


# --------------------------------------------------------------------------------------
# Detail
# --------------------------------------------------------------------------------------
@extend_schema(
    summary="One event's verification evidence",
    description="Both photos, duplicate collisions, GPS, reasons and the review history for one "
    "AI event. 404 if the event is outside the account's scope or has no verification yet.",
    responses={200: dict},
)
@api_view(["GET"])
@permission_classes(VERIFICATION_PERMS)
def detail(request, event_id: int):
    result = _scoped_results(request).filter(event_id=event_id).first()
    if result is None:
        raise NotFound("No verification on file for this event.")
    event = result.event

    matches = (
        DuplicateMatch.objects.filter(event=event)
        .select_related("matched_event", "matched_event__mait")
        .order_by("distance", "id")
    )
    duplicates = [_match_row(m) for m in matches]

    reviews = [
        {
            "decision": r.decision,
            "note": r.note,
            "actor": r.actor.get_full_name() or r.actor.username if r.actor_id else "",
            "created_at": r.created_at,
        }
        for r in event.verification_reviews.select_related("actor").all()
    ]

    return Response(
        {
            "event_id": event.id,
            "status": result.status,
            "risk_level": result.risk_level,
            "risk_score": result.risk_score,
            "reasons": result.reasons,
            "checks": result.checks,
            "computed_at": result.computed_at,
            "review": {
                "decision": result.review_decision,
                "note": result.review_note,
                "reviewed_by": (
                    result.reviewed_by.get_full_name() or result.reviewed_by.username
                    if result.reviewed_by_id
                    else ""
                ),
                "reviewed_at": result.reviewed_at,
            },
            "event": {
                "straw_unique_no": event.straw_unique_no,
                "performed_at": event.performed_at,
                "created_at": event.created_at,
                "photo_source": event.photo_source,
                "gps_source": event.gps_source,
                "gps_lat": str(event.gps_lat) if event.gps_lat is not None else None,
                "gps_lng": str(event.gps_lng) if event.gps_lng is not None else None,
                "mait_name": event.mait.name if event.mait_id else "",
                "mpp_code": event.mpp.mpp_code if event.mpp_id else "",
                "mpp_name": event.mpp.mpp_name if event.mpp_id else "",
                "owner_name": _owner_name(event),
                "owner_type": event.owner_type,
                # The proof photo, and the animal's registration portrait — the pair a reviewer
                # compares to judge whether the same animal was served. Root-relative; the portal
                # builds the URL with api.mediaUrl().
                "proof_photo_url": event.ai_photo_url,
                "proof_thumbnail_url": event.ai_photo_thumbnail_url,
                "animal_photo_url": event.animal.photo_url if event.animal_id else "",
            },
            "duplicates": duplicates,
            "reviews": reviews,
            # Every photo the selfie check failed for this capture, oldest first.
            "photo_checks": [
                _selfie_row(c)
                for c in event.photo_checks.select_related(
                    "mait", "event__mpp", "event__member", "event__non_member"
                ).order_by("created_at", "id")
            ],
        }
    )


# --------------------------------------------------------------------------------------
# Review
# --------------------------------------------------------------------------------------
class ReviewSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=VerificationResult.Decision.choices)
    note = serializers.CharField(max_length=2000)

    def validate_note(self, value: str) -> str:
        if not value.strip():
            raise ValidationError("A reason is required for every review decision.")
        return value.strip()


@extend_schema(
    summary="Record a review verdict on an event's evidence",
    description="Appends a verdict (approve / reject / recapture / escalate / inconclusive) with a "
    "required reason, and mirrors the latest verdict onto the result. Audited. Changes no payment "
    "and does not reopen the event — the verdict is evidence for a decision, not the action.",
    request=ReviewSerializer,
    responses={200: dict},
)
@api_view(["POST"])
@permission_classes(VERIFICATION_PERMS)
def review(request, event_id: int):
    result = _scoped_results(request).filter(event_id=event_id).first()
    if result is None:
        raise NotFound("No verification on file for this event.")

    payload = ReviewSerializer(data=request.data)
    payload.is_valid(raise_exception=True)
    decision = payload.validated_data["decision"]
    note = payload.validated_data["note"]

    VerificationReview.objects.create(
        event=result.event, decision=decision, note=note, actor=request.user
    )
    result.review_decision = decision
    result.review_note = note
    result.reviewed_by = request.user
    result.reviewed_at = timezone.now()
    result.save(
        update_fields=["review_decision", "review_note", "reviewed_by", "reviewed_at", "updated_at"]
    )

    # STATE_CHANGE: the verdict changes the evidence's review state. The decision and band go in
    # meta so the trail says what was decided and against what risk, without a new action verb.
    record_audit(
        action=AuditLog.Action.STATE_CHANGE,
        entity_type="ai_event",
        entity_id=result.event_id,
        actor=request.user,
        meta={"ai_verification_review": decision, "risk_level": result.risk_level},
        request=request,
    )

    return Response(
        {
            "event_id": result.event_id,
            "review_decision": result.review_decision,
            "reviewed_at": result.reviewed_at,
        }
    )
