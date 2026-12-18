"""
The AI event — the heart of the platform (SRS §8.2 `ai_event`, §11).

``status`` drives the mobile UI and gates every subsequent action. Transitions are decided
server-side; the client sends intent, never state. That is what makes the flow impossible to
skip or backdate from a compromised or buggy app.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import models

from apps.core.models import TimeStampedModel


class AIEvent(TimeStampedModel):
    """One artificial insemination, from draft to completion."""

    class FarmerCheck(models.TextChoices):
        OFFICE_CALL = "office_call", "Office code, checked with no signal"
        OFFICE_CALL_UNMATCHED = "office_call_unmatched", "Code the office never issued"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        STRAW_VERIFIED = "straw_verified", "Straw verified"
        PHOTO_CAPTURED = "photo_captured", "Photo captured"
        PAYMENT_PENDING = "payment_pending", "Payment pending"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    # The state machine from SRS §11, expressed once so every caller agrees on it.
    ALLOWED_TRANSITIONS: dict[str, tuple[str, ...]] = {
        Status.DRAFT: (Status.STRAW_VERIFIED, Status.CANCELLED),
        Status.STRAW_VERIFIED: (Status.PHOTO_CAPTURED, Status.CANCELLED),
        Status.PHOTO_CAPTURED: (Status.PAYMENT_PENDING, Status.CANCELLED),
        Status.PAYMENT_PENDING: (Status.COMPLETED, Status.CANCELLED),
        Status.COMPLETED: (),  # terminal
        Status.CANCELLED: (),  # terminal
    }

    # Everything that is not terminal. A capture in one of these is a Mait standing between an
    # animal that has been served and a record that says so — which is what the app's
    # Unfinished list is for, and why the set is defined here rather than retyped per screen.
    UNFINISHED_STATUSES = (
        Status.DRAFT,
        Status.STRAW_VERIFIED,
        Status.PHOTO_CAPTURED,
        Status.PAYMENT_PENDING,
    )

    class OwnerType(models.TextChoices):
        MEMBER = "member", "Member"
        NON_MEMBER = "non_member", "Non-member"

    class PhotoSource(models.TextChoices):
        CAMERA = "camera", "Taken on the handset"
        GALLERY = "gallery", "Chosen from the gallery"

    class GpsSource(models.TextChoices):
        DEVICE = "device", "The handset's own position"
        PHOTO = "photo", "Written into the photograph"

    # Client-generated UUID, also the Idempotency-Key for this event's writes (ADR 0003).
    client_uuid = models.UUIDField(
        unique=True,
        db_index=True,
        help_text="Generated on the device before the first sync attempt.",
    )

    mait = models.ForeignKey("masterdata.Mait", on_delete=models.PROTECT, related_name="ai_events")
    mpp = models.ForeignKey("masterdata.MPP", on_delete=models.PROTECT, related_name="ai_events")

    owner_type = models.CharField(max_length=12, choices=OwnerType.choices)
    member = models.ForeignKey(
        "masterdata.Member",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="ai_events",
    )
    non_member = models.ForeignKey(
        "masterdata.NonMember",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="ai_events",
    )

    animal = models.ForeignKey("animals.Animal", on_delete=models.PROTECT, related_name="ai_events")
    semen_batch = models.ForeignKey(
        "inventory.SemenBatch",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="ai_events",
    )
    straw_unique_no = models.CharField(
        max_length=30,
        blank=True,
        db_index=True,
        help_text="Denormalised from the batch so history survives any master-data cleanup.",
    )
    doses = models.PositiveSmallIntegerField(
        default=1,
        help_text=(
            "How many straws of the breed this insemination used. Two in one visit is "
            "ordinary practice on a difficult animal, and both come off the Mait's flask — "
            "so the count is the event's, not an assumption of one held anywhere else."
        ),
    )

    stock_deducted = models.BooleanField(
        default=True,
        help_text=(
            "False on a record closed without a stock movement, because the straw it holds "
            "had already left the Mait's holding — used by another event, or corrected away "
            "underneath it. The insemination happened and the straw is spent either way; "
            "what this says is that the count cannot account for this event, so a report "
            "comparing straws against completions has the answer on the record."
        ),
    )

    ai_photo_url = models.CharField(max_length=255, blank=True)
    ai_photo_thumbnail_url = models.CharField(
        max_length=255,
        blank=True,
        help_text=(
            "A small variant of the proof photo, generated server-side on upload, for lists and "
            "the portal to show without pulling the full image. Blank where generation failed — "
            "the full photo is the record; the thumbnail is only a convenience."
        ),
    )
    ai_photo_checksum = models.CharField(
        max_length=64,
        blank=True,
        help_text=(
            "SHA-256 of the uploaded photo bytes, so a stored image can be proved to be the one "
            "the handset sent. Blank on records uploaded before this was recorded."
        ),
    )
    photo_source = models.CharField(
        max_length=10,
        choices=PhotoSource.choices,
        default=PhotoSource.CAMERA,
        help_text=(
            "Whether the proof photo was taken through the app's own camera or chosen from "
            "the handset's gallery. A live capture is evidence that this animal was served "
            "at this place and time; a chosen one is a photograph of something, and the "
            "record has to be able to tell an auditor which it is holding."
        ),
    )
    gps_lat = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    gps_lng = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    gps_source = models.CharField(
        max_length=10,
        choices=GpsSource.choices,
        default=GpsSource.DEVICE,
        help_text=(
            "Where the pin came from: the handset's own position at the moment of capture, "
            "or the coordinates written into a chosen photograph's EXIF. The second can be "
            "anywhere and any time, so it is never quietly presented as the first."
        ),
    )

    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.DRAFT, db_index=True
    )
    performed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the AI was actually performed — set at photo capture, not at sync, "
        "so an offline event reports the real time.",
    )
    completed_at = models.DateTimeField(null=True, blank=True)
    cancelled_reason = models.CharField(max_length=255, blank=True)

    synced_from_offline = models.BooleanField(
        default=False, help_text="True when the event reached the server via the offline queue."
    )

    farmer_check = models.CharField(
        max_length=24,
        choices=FarmerCheck.choices,
        blank=True,
        help_text=(
            "How the farmer was checked, where the phone did it with no signal: against a code "
            "the office phoned her, proved on arrival against what the office issued. Blank "
            "for a check the server did itself, by SMS or the office's code."
        ),
    )
    farmer_check_otp = models.ForeignKey(
        "accounts.SuperOTP",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="The office's code the check was matched to.",
    )

    class Meta:
        db_table = "ai_event"
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(member__isnull=False, non_member__isnull=True)
                    | models.Q(member__isnull=True, non_member__isnull=False)
                ),
                name="ai_event_exactly_one_owner",
            ),
            # A completed event without a straw would mean an insemination with nothing
            # deducted — exactly the leakage this platform exists to stop.
            models.CheckConstraint(
                condition=(
                    ~models.Q(status="completed")
                    | models.Q(semen_batch__isnull=False, completed_at__isnull=False)
                ),
                name="ai_event_completed_requires_straw",
            ),
        ]
        indexes = [
            models.Index(fields=["mait", "-created_at"], name="aievent_mait_time_idx"),
            models.Index(fields=["mpp", "-created_at"], name="aievent_mpp_time_idx"),
            models.Index(fields=["status", "-created_at"], name="aievent_status_time_idx"),
            # Serves the dashboard's daily/monthly aggregation job.
            models.Index(fields=["completed_at"], name="aievent_completed_idx"),
        ]

    def __str__(self) -> str:
        return f"AI #{self.pk} {self.straw_unique_no or '(no straw)'} [{self.status}]"

    # -- state machine ------------------------------------------------------------------

    def can_transition_to(self, new_status: str) -> bool:
        return new_status in self.ALLOWED_TRANSITIONS.get(self.status, ())

    @property
    def is_terminal(self) -> bool:
        return self.status in (self.Status.COMPLETED, self.Status.CANCELLED)

    @property
    def owner(self):
        return self.member or self.non_member

    def clean(self) -> None:
        if bool(self.member_id) == bool(self.non_member_id):
            raise ValidationError(
                "An AI event must be for exactly one of a member or a non-member."
            )


class AIEventStraw(models.Model):
    """
    One straw held against one event.

    A `semen_batch` on the event itself could only ever name one, and an insemination may use
    two. These are the rows the completion deducts, and the rows the picker reads when it
    refuses to hand a straw already spoken for to a second capture — so the promise that ten
    straws complete ten doses survives an event that takes two of them.

    `AIEvent.semen_batch` stays, carrying the first of these. Every reader of it — the breed
    on a row, the reports, the portal — wants the breed rather than the identity, and they all
    keep working unchanged.
    """

    ai_event = models.ForeignKey(AIEvent, on_delete=models.CASCADE, related_name="straws")
    semen_batch = models.ForeignKey(
        "inventory.SemenBatch", on_delete=models.PROTECT, related_name="ai_event_straws"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "ai_event_straw"
        ordering = ["id"]
        constraints = [
            # One straw cannot be held twice by the same event; the picker keeps two events
            # off one straw.
            models.UniqueConstraint(fields=["ai_event", "semen_batch"], name="ai_event_straw_once"),
        ]

    def __str__(self) -> str:
        return f"{self.ai_event_id}: {self.semen_batch_id}"


class AIEventConsumable(models.Model):
    """
    A consumable used on one insemination — sheaths, gloves, whatever the visit took.

    Recorded rather than assumed. The dairy's own rule of thumb is one sheath per dose, and a
    rule of thumb is exactly what a stock count must not be built on: a Mait who used one
    sheath for two doses, or three because two tore, ends the month with a flask that
    disagrees with the ledger and no way to say where the difference went.

    Not charged to the farmer. Consumables come off the Mait's stock and are replaced by
    indent; what she pays for is the service and the semen.
    """

    ai_event = models.ForeignKey(AIEvent, on_delete=models.CASCADE, related_name="consumables")
    consumable = models.ForeignKey(
        "inventory.Consumable", on_delete=models.PROTECT, related_name="ai_event_uses"
    )
    qty = models.PositiveSmallIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "ai_event_consumable"
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["ai_event", "consumable"], name="ai_event_consumable_once"
            ),
            models.CheckConstraint(condition=models.Q(qty__gt=0), name="ai_event_consumable_qty"),
        ]

    def __str__(self) -> str:
        return f"{self.ai_event_id}: {self.consumable_id} × {self.qty}"


class EvidenceFingerprint(models.Model):
    """
    The fingerprints of one event's proof photo, kept for cross-event duplicate detection.

    Separate from ``AIEvent`` so the hash columns can be indexed and scanned without touching the
    hot event table, and so an event uploaded before this existed simply has no row rather than a
    column full of blanks. ``sha256`` is the same value as ``AIEvent.ai_photo_checksum`` — copied
    here so the one place that answers "has this picture been sent before?" holds every fingerprint
    together. The perceptual hashes are 64-bit, stored as 16 hex chars; blank where the image could
    not be decoded (the capture is still safe — fingerprints are evidence, never a gate).
    """

    event = models.OneToOneField(
        AIEvent, on_delete=models.CASCADE, related_name="fingerprint"
    )
    sha256 = models.CharField(
        max_length=64,
        blank=True,
        db_index=True,
        help_text="SHA-256 of the photo bytes — catches an exact re-submission of the same file.",
    )
    ahash = models.CharField(
        max_length=16, blank=True, help_text="Average perceptual hash (64-bit, hex)."
    )
    dhash = models.CharField(
        max_length=16,
        blank=True,
        db_index=True,
        help_text="Difference perceptual hash (64-bit, hex) — survives re-compression and resize.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "ai_evidence_fingerprint"

    def __str__(self) -> str:
        return f"fp#{self.event_id} {self.dhash or '(no dhash)'}"


class VerificationResult(TimeStampedModel):
    """
    The outcome of verifying one event's proof photo: a risk band, a score, the per-check detail
    and the plain-language reasons behind it.

    One row per event. Written by the background verification task after the capture is committed,
    and rewritten in full on every re-run, so it always reflects the latest evaluation. The
    per-check breakdown lives in ``checks`` (a dict) rather than a child table: the checks are read
    together, as one picture of an event, far more often than they are queried one kind at a time,
    and a JSON column keeps a new check from needing a migration. ``risk_level`` is its own indexed
    column because the dashboard filters and counts by band constantly.

    Nothing here changes the event, the payment or the Mait's pay. It is evidence for a reviewer.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSED = "processed", "Processed"
        ERROR = "error", "Error"

    class Risk(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"
        CRITICAL = "critical", "Critical"

    class Decision(models.TextChoices):
        """A reviewer's verdict on the evidence. Blank until someone has looked."""

        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        RECAPTURE = "recapture", "Recapture requested"
        ESCALATED = "escalated", "Escalated"
        INCONCLUSIVE = "inconclusive", "Inconclusive"

    event = models.OneToOneField(
        AIEvent, on_delete=models.CASCADE, related_name="verification"
    )
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    risk_level = models.CharField(
        max_length=10, choices=Risk.choices, default=Risk.LOW, db_index=True
    )
    risk_score = models.PositiveSmallIntegerField(
        default=0, help_text="0–100; the band is derived from it, with hard overrides."
    )
    checks = models.JSONField(
        default=dict,
        blank=True,
        help_text="Per-check detail, including checks recorded as not_run in this build.",
    )
    reasons = models.JSONField(
        default=list, blank=True, help_text="Human-readable reasons behind the band."
    )
    # Lighting + object-detection output, computed once when the photo lands and preserved across
    # the cheap re-scores the near-duplicate sweep triggers (which never re-run inference). Kept out
    # of `checks` for exactly that reason: `checks` is rewritten every score, this is not.
    detection = models.JSONField(
        default=dict,
        blank=True,
        help_text="Lighting measure and person/animal detection; empty until the photo is read.",
    )
    computed_at = models.DateTimeField(null=True, blank=True)

    # The latest human verdict, denormalised onto the result so the monitoring list can filter and
    # show "reviewed / not yet" without a join. The full history of verdicts lives in
    # :class:`VerificationReview`; this is only ever the most recent one. Blank means no one has
    # looked yet — which, combined with a raised band, is exactly the queue a reviewer works.
    review_decision = models.CharField(
        max_length=12, choices=Decision.choices, blank=True, db_index=True
    )
    reviewed_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)

    class Meta:
        db_table = "ai_verification_result"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["risk_level", "-created_at"], name="verif_risk_time_idx"),
            models.Index(fields=["status", "-created_at"], name="verif_status_time_idx"),
            models.Index(fields=["review_decision", "-created_at"], name="verif_decision_idx"),
        ]

    def __str__(self) -> str:
        return f"verify#{self.event_id} {self.risk_level} ({self.risk_score})"


class DuplicateMatch(models.Model):
    """
    One collision between this event's proof photo and another event's.

    ``event`` is the one being verified; ``matched_event`` is the other photo it collided with.
    ``kind`` is exact (identical bytes) or near (within the perceptual threshold), and ``distance``
    is the Hamming distance (0 for exact). These rows drive the dashboard's side-by-side comparison
    and let a reviewer see exactly which other captures a suspect photo lines up with. Rebuilt on
    every verification re-run; the unique constraint keeps a retry from doubling a row.
    """

    class Kind(models.TextChoices):
        EXACT = "exact", "Exact"
        NEAR = "near", "Near"

    event = models.ForeignKey(
        AIEvent, on_delete=models.CASCADE, related_name="duplicate_matches"
    )
    matched_event = models.ForeignKey(
        AIEvent, on_delete=models.CASCADE, related_name="duplicate_of"
    )
    kind = models.CharField(max_length=5, choices=Kind.choices)
    distance = models.PositiveSmallIntegerField(
        default=0, help_text="Hamming distance between the perceptual hashes; 0 for an exact match."
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "ai_duplicate_match"
        ordering = ["distance", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["event", "matched_event", "kind"], name="ai_duplicate_match_once"
            ),
        ]
        indexes = [
            models.Index(fields=["matched_event"], name="dupmatch_matched_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.event_id}~{self.matched_event_id} {self.kind}({self.distance})"


class ProofPhotoCheck(models.Model):
    """
    A proof photo that failed the selfie check (``apps.ai_events.photo_gate``).

    One row per failed photo: the picture itself (kept under ``ai-photos/rejected/`` — the proof
    on file is never replaced by it), what the model saw, and what was done with it. The admin's
    AI Verification screen lists these under *Selfie taken*: who keeps trying it, where, and how
    often. A photo that passes leaves no row; the table is the record of the attempts.
    """

    class Outcome(models.TextChoices):
        #: Refused: the Mait was told "सेल्फ़ी न लें" and asked for another photo.
        REJECTED = "rejected", "Refused"
        #: Accepted because the capture had already been refused the maximum number of times.
        #: Flagged high-risk for a reviewer instead of blocking a real insemination for good.
        ACCEPTED_AFTER_LIMIT = "accepted_after_limit", "Accepted after repeated refusals"
        #: Accepted because the gate is in ``flag`` mode (recording, not refusing).
        FLAGGED = "flagged", "Recorded only (flag mode)"

    event = models.ForeignKey(AIEvent, on_delete=models.CASCADE, related_name="photo_checks")
    mait = models.ForeignKey(
        "masterdata.Mait",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="proof_photo_checks",
    )
    photo_url = models.CharField(max_length=500, blank=True)
    thumbnail_url = models.CharField(max_length=500, blank=True)
    checksum = models.CharField(max_length=64, blank=True)
    outcome = models.CharField(max_length=24, choices=Outcome.choices, db_index=True)
    is_selfie = models.BooleanField(default=False)
    #: Which of ``photo_gate.REQUIRED`` the model could not see, e.g. ``["gloves", "ai_gun"]``.
    missing = models.JSONField(default=list, blank=True)
    #: The whole verdict as the model gave it, for a reviewer who wants the detail.
    verdict = models.JSONField(default=dict, blank=True)
    #: The Hindi sentence the Mait was shown, exactly.
    message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "ai_proof_photo_check"
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["event", "outcome"], name="photocheck_event_idx")]

    def __str__(self) -> str:
        return f"photo check #{self.pk} event {self.event_id} {self.outcome}"


class VerificationReview(models.Model):
    """
    One reviewer's verdict on an event's evidence — append-only, so the trail of who decided what,
    when and why survives a later change of mind.

    "Every decision must have a reason and an audit record": a review is refused without a note, and
    nothing here is ever edited or deleted. The latest row's verdict is mirrored onto
    :class:`VerificationResult` for the list to read, but this table is the history the detail view
    shows. A verdict is evidence for a person's action — a withheld payment, a recapture — never an
    action itself; nothing here moves money or reopens the event.
    """

    event = models.ForeignKey(
        AIEvent, on_delete=models.CASCADE, related_name="verification_reviews"
    )
    decision = models.CharField(max_length=12, choices=VerificationResult.Decision.choices)
    note = models.TextField(
        help_text="Why — required. The reason the reviewer reached this verdict."
    )
    actor = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="verification_reviews",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "ai_verification_review"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["event", "-created_at"], name="verif_review_event_idx"),
        ]

    def __str__(self) -> str:
        return f"review#{self.event_id} {self.decision}"


class AIEventTimeline(models.Model):
    """
    Step-by-step audit trail for one event, served by
    ``GET /ai-events/{id}/timeline/`` (SRS §9.6).

    Separate from the global ``AuditLog`` because this one is user-facing: a Mait or an
    admin resolving a dispute reads it directly, so it holds a human-readable narrative
    rather than raw before/after payloads.
    """

    ai_event = models.ForeignKey(AIEvent, on_delete=models.CASCADE, related_name="timeline_entries")
    from_status = models.CharField(max_length=20, blank=True)
    to_status = models.CharField(max_length=20)
    note = models.CharField(max_length=255, blank=True)
    actor = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="ai_event_transitions",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "ai_event_timeline"
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["ai_event", "created_at"], name="timeline_event_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.ai_event_id}: {self.from_status or '-'} → {self.to_status}"
