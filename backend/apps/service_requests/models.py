"""
AI service requests — the "a member called, her cattle is in heat, send a Mait" record.

This is a **phase-1, additive** domain: a request is raised by the CRM desk (through the
KSTS ticket system, which authenticates here as a back-office account) and read by the
Mait who covers the member's MPP. It does not touch the AI-event pipeline, inventory or
payments — completing the insemination is still the ordinary capture flow in the field
app. A request is only the standing instruction that there is work waiting; the Mait app
(phase 2) will list a Mait's open requests and open the capture flow pre-seeded to the
member (step 3 of SRS §6.3).

Everything here is new tables. No existing model, migration or endpoint is changed, so a
running server on the old code is unaffected until it is restarted on the new.
"""

from __future__ import annotations

from django.db import models

from apps.core.models import TimeStampedModel


class AIServiceRequest(TimeStampedModel):
    """
    A request for an AI (artificial insemination) service against a known member.

    Resolved at creation time to the member's MPP and the Mait mapped to that MPP, so the
    field app can filter "my requests" by Mait without a join back through MPP, and so the
    record still names who it was for even if the MPP→Mait mapping later changes. The Mait
    may be null when the member's MPP has no Mait mapped yet — the request is still raised
    (the desk should see it is unassigned) but no handset will pick it up until an admin
    maps a Mait to that MPP.
    """

    class Reason(models.TextChoices):
        HEAT = "heat", "Cattle in heat — AI service"
        REPEAT = "repeat", "Repeat breeding"
        FOLLOW_UP = "follow_up", "Follow-up visit"
        OTHER = "other", "Other"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACKNOWLEDGED = "acknowledged", "Acknowledged by Mait"
        IN_PROGRESS = "in_progress", "In progress"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"
        EXPIRED = "expired", "Expired"

    # "Open" = raised but not yet seen through to an insemination. Acknowledged and in-progress are
    # still open — acknowledging is a promise, not the work — so the handset's home bell keeps
    # counting them until the AI is captured (which completes the request) or it is cancelled or
    # expires. One definition, shared by the `?open=true` list filter and the auto-close on capture.
    OPEN_STATUSES = (Status.PENDING, Status.ACKNOWLEDGED, Status.IN_PROGRESS)

    class Priority(models.TextChoices):
        LOW = "low", "Low"
        NORMAL = "normal", "Normal"
        HIGH = "high", "High"
        URGENT = "urgent", "Urgent"

    # Who it is for. A member is required for a phase-1 request (the CRM desk looks a member
    # up before raising it); MPP and Mait are resolved from her and snapshotted.
    member = models.ForeignKey(
        "masterdata.Member",
        on_delete=models.PROTECT,
        related_name="ai_service_requests",
    )
    mpp = models.ForeignKey(
        "masterdata.MPP",
        on_delete=models.PROTECT,
        related_name="ai_service_requests",
    )
    mait = models.ForeignKey(
        "masterdata.Mait",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ai_service_requests",
        help_text="The Mait mapped to the member's MPP when the request was raised. "
        "Null when the MPP had no Mait mapped — the request is unassigned.",
    )

    reason = models.CharField(
        max_length=20, choices=Reason.choices, default=Reason.HEAT, db_index=True
    )
    priority = models.CharField(
        max_length=10, choices=Priority.choices, default=Priority.NORMAL, db_index=True
    )
    status = models.CharField(
        max_length=15, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    note = models.TextField(blank=True, help_text="Free text from the CRM desk / caller.")

    # The actual caller (may be the member, or a relative calling on her behalf).
    caller_name = models.CharField(max_length=150, blank=True)
    caller_mobile = models.CharField(max_length=15, blank=True)

    # Provenance. `source` says which system raised it; `external_ref` is that system's own
    # id for it (the KSTS ticket id, e.g. TKT-2026-000123), kept so the two systems can be
    # reconciled without a shared key. `created_by_name` is the human CRM agent behind the
    # service account, passed through for the audit trail (the DB actor is the service user).
    class Source(models.TextChoices):
        CRM_TICKET = "crm_ticket", "CRM ticket system"
        PORTAL = "portal", "Admin portal"
        OTHER = "other", "Other"

    source = models.CharField(
        max_length=20, choices=Source.choices, default=Source.CRM_TICKET, db_index=True
    )
    external_ref = models.CharField(
        max_length=50,
        blank=True,
        db_index=True,
        help_text="The raising system's own id (e.g. the KSTS ticket id).",
    )
    created_by_name = models.CharField(
        max_length=150,
        blank=True,
        help_text="The CRM agent who raised it, behind the service account.",
    )

    # Set when the Mait actually captures the insemination (phase 2), so a request can be
    # closed against the real event. Nullable and SET_NULL — deleting an event never deletes
    # the request's history of having been raised.
    ai_event = models.ForeignKey(
        "ai_events.AIEvent",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="service_requests",
    )

    acknowledged_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    cancelled_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["mait", "status"], name="asr_mait_status_idx"),
            models.Index(fields=["status", "-created_at"], name="asr_status_time_idx"),
        ]
        verbose_name = "AI service request"
        verbose_name_plural = "AI service requests"

    def __str__(self) -> str:
        return f"AI request #{self.pk} · {self.member_id} · {self.status}"


class PushDevice(TimeStampedModel):
    """
    A handset registered to receive push notifications (its Expo push token).

    Keyed by the token, which the Expo client mints per install: one row per device, upserted
    on every launch so a reinstalled app replaces its old token rather than accumulating dead
    ones. Attached to the signed-in ``User`` — a Mait's push for an AI service request goes to
    every active device of the user behind that Mait's profile.

    Additive and self-contained: a new table no existing model or flow depends on. Sending is
    best-effort (see ``apps.service_requests.push``); a device that Expo reports as unusable is
    marked inactive rather than deleted, so the history of having registered is kept.
    """

    class Platform(models.TextChoices):
        ANDROID = "android", "Android"
        IOS = "ios", "iOS"
        OTHER = "other", "Other"

    user = models.ForeignKey(
        "accounts.User",
        on_delete=models.CASCADE,
        related_name="push_devices",
    )
    token = models.CharField(
        max_length=255,
        unique=True,
        db_index=True,
        help_text="The Expo push token for this install.",
    )
    platform = models.CharField(
        max_length=10, choices=Platform.choices, default=Platform.ANDROID, blank=True
    )
    is_active = models.BooleanField(default=True, db_index=True)
    last_seen_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "push_device"
        ordering = ["-last_seen_at"]
        indexes = [models.Index(fields=["user", "is_active"], name="pushdev_user_active_idx")]
        verbose_name = "push device"
        verbose_name_plural = "push devices"

    def __str__(self) -> str:
        return f"PushDevice #{self.pk} · user={self.user_id} · {self.platform}"
