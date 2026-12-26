"""
AI event state transitions (SRS §11).

Every transition lives here. Views translate HTTP into a call on one of these functions and
translate the result back; they hold no business rules of their own. That keeps the state
machine testable in isolation and reusable from Celery tasks and management commands.

``complete_ai_event`` is the most consequential function in the codebase — it is the only
place stock is deducted for an insemination.
"""

from __future__ import annotations

import logging

from django.db import transaction
from django.utils import timezone

from apps.core.exceptions import (
    DomainError,
    InsufficientStock,
    InvalidStateTransition,
    MPPNotAssigned,
    PaymentNotVerified,
    StrawAlreadyConsumed,
)
from apps.core.services import record_audit
from apps.inventory.services import (
    consume_straw,
    consume_supply,
    get_straw_for_mait,
    take_straw_of_breed,
)

from .models import AIEvent, AIEventConsumable, AIEventStraw, AIEventTimeline

logger = logging.getLogger(__name__)


def _transition(event: AIEvent, to_status: str, *, actor=None, note: str = "") -> None:
    """Validate and record a status change. Does not save the event — the caller does."""
    if not event.can_transition_to(to_status):
        raise InvalidStateTransition(
            f"Cannot move an AI event from '{event.status}' to '{to_status}'."
        )
    AIEventTimeline.objects.create(
        ai_event=event,
        from_status=event.status,
        to_status=to_status,
        note=note,
        actor=actor,
    )
    event.status = to_status


def assert_mait_assigned_to_mpp(mait, mpp) -> None:
    """
    Guard against cross-Mait tampering (SRS §16).

    Checked on every write that names an MPP, not only at event creation — an event's MPP
    is fixed at draft time, but a later request could still carry a different one.
    """
    if not mpp.mpp_code:
        raise MPPNotAssigned()
    if mpp.mait_id != mait.id:
        raise MPPNotAssigned(f"You are not assigned to MPP {mpp.mpp_code}.")


@transaction.atomic
def start_ai_event(
    *,
    mait,
    mpp,
    owner_type: str,
    owner,
    animal,
    client_uuid,
    straw_unique_no: str = "",
    semen_breed: str = "",
    doses: int = 1,
    consumables=None,
    actor=None,
    synced_from_offline: bool = False,
) -> AIEvent:
    """
    Open a capture and, when a straw is named, validate it in the same transaction.

    The two are one call because they are one moment in the field: the Mait scans the straw
    at the animal's side. Splitting them would leave a draft behind every time a scan failed,
    and the Mait would have no way to tell those drafts from ones they meant to keep.

    Nothing is deducted here. Stock moves only at completion (SRS §6.4.3), so an abandoned
    capture costs the Mait nothing — which is correct, because no insemination happened.
    """
    assert_mait_assigned_to_mpp(mait, mpp)

    event = AIEvent.objects.create(
        client_uuid=client_uuid,
        mait=mait,
        mpp=mpp,
        owner_type=owner_type,
        member=owner if owner_type == AIEvent.OwnerType.MEMBER else None,
        non_member=owner if owner_type == AIEvent.OwnerType.NON_MEMBER else None,
        animal=animal,
        synced_from_offline=synced_from_offline,
    )
    AIEventTimeline.objects.create(
        ai_event=event,
        from_status="",
        to_status=AIEvent.Status.DRAFT,
        note="Capture started",
        actor=actor,
    )

    if straw_unique_no:
        # Raises on a straw the Mait does not hold or has already used, which rolls the
        # draft back with it — a failed scan must not leave a half-started event behind.
        verify_straw(event, straw_unique_no, semen_breed=semen_breed, actor=actor)
    elif semen_breed:
        reserve_straw_by_breed(event, semen_breed, doses=doses, actor=actor)

    # What the visit took besides semen. Recorded here, deducted at completion, exactly like
    # the straws: a capture abandoned halfway costs a Mait no gloves.
    for consumable, qty in consumables or []:
        AIEventConsumable.objects.create(ai_event=event, consumable=consumable, qty=qty)

    return event


@transaction.atomic
def reserve_straw_by_breed(
    event: AIEvent, semen_breed: str, *, doses: int = 1, actor=None
) -> AIEvent:
    """
    Hold one straw of a breed against this event, with no number read (SRS §6.3 step 4).

    The capture flow no longer asks for a straw number. Reading one means lifting the goblet
    clear of the liquid nitrogen, which warms every straw in it — the app was asking a Mait to
    damage the semen in order to record it. The breed is asked instead, at the step before,
    and the count is what gates the work: ten straws of a breed complete ten inseminations of
    it, and the eleventh is refused for want of stock.

    Nothing is deducted here, exactly as with a scanned number. Stock moves at completion
    (SRS §6.4.3), so a capture the Mait abandons costs them nothing — no insemination
    happened.
    """
    # One at a time, and each one is held the moment it is picked — so the second dose cannot
    # be handed the straw the first has already taken.
    held = []
    for _ in range(max(1, doses)):
        straw = take_straw_of_breed(event.mait, semen_breed)
        AIEventStraw.objects.create(ai_event=event, semen_batch=straw)
        held.append(straw)

    code = semen_breed.strip().upper()
    _transition(
        event,
        AIEvent.Status.STRAW_VERIFIED,
        actor=actor,
        note=(
            f"{code} straw held from stock"
            if len(held) == 1
            else f"{len(held)} {code} straws held from stock"
        ),
    )
    event.semen_batch = held[0]
    event.doses = len(held)
    # Carried when the depot issued numbered stock, and left blank when it did not. An
    # unnumbered row's placeholder is a bookkeeping artefact, not a number anyone read off a
    # straw, and writing it here would look like a scan that never happened.
    event.straw_unique_no = "" if held[0].is_unnumbered else held[0].unique_straw_no
    event.save(update_fields=["semen_batch", "doses", "straw_unique_no", "status", "updated_at"])
    return event


@transaction.atomic
def verify_straw(
    event: AIEvent, straw_unique_no: str, *, semen_breed: str = "", actor=None
) -> AIEvent:
    """
    Validate the scanned straw and advance ``draft`` → ``straw_verified`` (SRS §6.3 step 4).

    This only checks and reserves nothing — stock is not deducted until completion. A Mait
    who abandons the flow here leaves their inventory untouched, which is correct: no
    insemination happened.

    ``claim=True`` because this is the moment a number becomes real. Stock issued as a
    quantity of a breed carries no numbers, and the Mait reading one off the straw in their
    hand is what names it — written here, inside the event's own transaction, so a number and
    the event that used it commit together or not at all.
    """
    straw = get_straw_for_mait(event.mait, straw_unique_no, breed=semen_breed or None, claim=True)

    _transition(
        event,
        AIEvent.Status.STRAW_VERIFIED,
        actor=actor,
        note=f"Straw {straw_unique_no} validated against stock",
    )
    event.semen_batch = straw
    event.straw_unique_no = straw.unique_straw_no
    AIEventStraw.objects.get_or_create(ai_event=event, semen_batch=straw)
    event.save(update_fields=["semen_batch", "straw_unique_no", "status", "updated_at"])
    return event


@transaction.atomic
def photo_already_attached(event: AIEvent) -> bool:
    """
    Whether this event's proof photo is already on file.

    The offline queue retries blindly: it cannot tell "the upload never arrived" from "the
    upload arrived and the response was lost on the way back" (ADR 0003). The second case is
    ordinary on a village connection, and it used to be fatal — the replay asked for a
    transition out of ``photo_captured``, the state machine refused it with a ``409``, and the
    app treats a 409 as retryable, so the job sat in the queue retrying a request that could
    never succeed and holding up everything behind it.

    So the same rule the completion has always had applies here: a photo attached to an event
    that already has one is a replay, and the honest answer is that it is done. Asked as a
    question rather than answered inside ``attach_photo`` because the view has to know
    *before* it writes the uploaded file — a replayed capture must not leave a second copy of
    the same photograph in storage.
    """
    return bool(event.ai_photo_url) and not event.can_transition_to(AIEvent.Status.PHOTO_CAPTURED)


@transaction.atomic
def attach_photo(
    event: AIEvent,
    *,
    photo_url: str,
    thumbnail_url: str = "",
    checksum: str = "",
    ahash: str = "",
    dhash: str = "",
    gps_lat=None,
    gps_lng=None,
    performed_at=None,
    photo_source: str = AIEvent.PhotoSource.CAMERA,
    gps_source: str = AIEvent.GpsSource.DEVICE,
    actor=None,
) -> AIEvent:
    """
    Record the proof photo and advance to ``photo_captured`` (SRS §6.3 step 5).

    ``performed_at`` comes from the device rather than the server clock, because an event
    captured offline may not reach us for hours and the report must show when the
    insemination actually happened.

    ``photo_source`` says whether the picture came through the app's own camera or out of the
    handset's gallery, and ``gps_source`` says whether the pin is where the handset was or
    what was written into the photograph. Both are recorded rather than assumed, and both go
    on the audit trail: a live capture is evidence that this animal was served at this place
    and time, and a chosen photograph is a photograph. The platform still accepts it — a Mait
    whose camera will not open has to be able to finish the round — but nobody reading the
    record later should have to guess which of the two they are holding.

    **Locked and re-read before it decides anything.** The view uploads the photo first —
    outside any transaction, over a connection that can take many seconds — working from the
    event as it was when the request began. By the time control reaches here the capture may
    have moved on: a duplicated or replayed upload, or simply one slower than the payment and
    completion that raced it. The decision has to be made against the row as it is *now*, under
    a lock, not against the stale instance the view loaded. Without this an old upload writes
    ``photo_captured`` over whatever the event has since become — and over ``completed`` that
    silently reopens a finished insemination, which is exactly how the stuck records that
    needed the office repair were made.
    """
    event = AIEvent.objects.select_for_update().get(pk=event.pk)

    # The authoritative replay check, against the freshly locked status. A photo already on
    # file, or an event that has reached or passed `photo_captured` (and so on to
    # payment_pending, completed, cancelled), is a no-op: there is nothing to write and, above
    # all, nothing to overwrite. This absorbs a lost-response retry and a duplicate or delayed
    # upload that began a step or more behind where the event now is — including one that lands
    # after completion, which is what used to reopen a finished insemination.
    moved_on = (
        AIEvent.Status.PHOTO_CAPTURED,
        AIEvent.Status.PAYMENT_PENDING,
        AIEvent.Status.COMPLETED,
        AIEvent.Status.CANCELLED,
    )
    if event.ai_photo_url or event.status in moved_on:
        return event

    # Anything still earlier than `straw_verified` — a draft with no checked straw — is a
    # genuine error rather than a replay, and `_transition` refuses it with the 409 the capture
    # flow expects: a photo without a verified straw is a photograph of an animal, not evidence
    # of an insemination.
    chosen = photo_source == AIEvent.PhotoSource.GALLERY
    _transition(
        event,
        AIEvent.Status.PHOTO_CAPTURED,
        actor=actor,
        note=("AI proof photo chosen from the gallery" if chosen else "AI proof photo captured"),
    )
    event.ai_photo_url = photo_url
    # Empty when generation failed or an older caller did not pass them: written anyway, which is
    # the same as leaving them blank, and keeps the save field-list stable rather than conditional.
    event.ai_photo_thumbnail_url = thumbnail_url
    event.ai_photo_checksum = checksum
    event.photo_source = photo_source
    event.gps_lat = gps_lat
    event.gps_lng = gps_lng
    event.gps_source = gps_source
    event.performed_at = performed_at or timezone.now()
    event.save(
        update_fields=[
            "ai_photo_url",
            "ai_photo_thumbnail_url",
            "ai_photo_checksum",
            "photo_source",
            "gps_lat",
            "gps_lng",
            "gps_source",
            "performed_at",
            "status",
            "updated_at",
        ]
    )

    # Persist the photo's fingerprints beside the event, in the same committed transaction, so the
    # record that answers "has this picture been sent before?" is durable the moment the capture
    # is. Written even when blank (an image Pillow could not decode): the row's presence marks an
    # event that has been through fingerprinting, and the duplicate scan simply skips empty hashes.
    # The actual cross-event comparison and risk scoring run later, off-request (see tasks.py).
    upsert_fingerprint(event, checksum=checksum, ahash=ahash, dhash=dhash)
    return event


def upsert_fingerprint(event: AIEvent, *, checksum: str, ahash: str, dhash: str) -> None:
    """Create or refresh the event's :class:`EvidenceFingerprint`. Separate so a backfill can
    reuse it. Imported lazily to keep the module's import graph flat."""
    from .models import EvidenceFingerprint

    EvidenceFingerprint.objects.update_or_create(
        event=event,
        defaults={"sha256": checksum, "ahash": ahash, "dhash": dhash},
    )


@transaction.atomic
def mark_payment_pending(event: AIEvent, *, actor=None) -> AIEvent:
    """
    Advance to ``payment_pending`` when payment is initiated (SRS §6.5).

    Locked and re-read like ``attach_photo``, and for the same reason: a payment-initiate that
    was duplicated or arrived late must decide against the row as it is now. If the event has
    already moved past this step — most of all if it has ``completed`` — this is a no-op rather
    than a write, because transitioning it here would reopen a finished insemination. Already at
    ``payment_pending`` is the ordinary replay, and also a no-op.
    """
    event = AIEvent.objects.select_for_update().get(pk=event.pk)
    if not event.can_transition_to(AIEvent.Status.PAYMENT_PENDING):
        # Already here or further along — nothing to do, and nothing to overwrite.
        return event
    _transition(
        event,
        AIEvent.Status.PAYMENT_PENDING,
        actor=actor,
        note="Payment initiated (Will be processed by Finance Department)",
    )
    event.save(update_fields=["status", "updated_at"])
    return event


def _deduct_the_stock(event: AIEvent, *, actor=None, without_stock: bool = False) -> None:
    """
    Take everything this insemination used out of the Mait's stock.

    Every straw held for it — one, or two on a difficult animal — and every consumable the
    Mait said they used. All of it inside the caller's transaction, so the deductions and the
    event's own status change commit together or not at all.

    A straw that cannot be deducted refuses the completion, and it has to: two events holding
    one straw arriving together is exactly the case where one straw would serve two animals,
    which is the thing this platform exists to prevent (ADR 0002).

    ``without_stock`` is the one exception, and it is never inferred — it comes from a person
    pressing *Close this off* on a record the app has already told them is stuck. Then a straw
    that has already gone stops being a refusal: the animal was served, that straw was inserted
    into it, and the flask is one short whatever the system does next. Deducting a *different*
    straw would charge the holding twice for one insemination, and could refuse the record all
    over again for want of a straw that was never this event's to spend. So the completion does
    the one thing actually outstanding — it closes the event — and the record carries
    ``stock_deducted=False`` and a line on the audit trail saying so.

    Even then the flag is a permission rather than an instruction: where the straw *is* still
    in stock it is deducted exactly as always. And what keeps the exception from becoming a
    hole is the picker, which no longer offers a straw an unfinished capture is holding
    (``take_straw_of_breed``) — two of a Mait's events can no longer come to share one straw in
    the first place. This path is for the records that already did.

    Consumables follow the straws rather than leading them: they are the smaller loss, and a
    record that closed without its sheath while the semen it used went unaccounted for would be
    the wrong way round.
    """
    # `semen_batch` is the first of them and stays on the event for every reader that wants the
    # breed; the rows are what says how many there were. An event recorded before the rows
    # existed has none, and its one straw is still on the event itself.
    held = [row.semen_batch for row in event.straws.select_related("semen_batch").all()]
    if not held and event.semen_batch_id:
        held = [event.semen_batch]

    for straw in held:
        try:
            consume_straw(mait=event.mait, straw=straw, ai_event_id=event.id, actor=actor)
        except (InsufficientStock, StrawAlreadyConsumed) as gone:
            if not without_stock:
                raise

            event.stock_deducted = False
            AIEventTimeline.objects.create(
                ai_event=event,
                from_status=event.status,
                to_status=event.status,
                note=f"Closed without a stock movement — {gone}"[:255],
                actor=actor,
            )
            logger.info(
                "AI event closed without a stock movement",
                extra={
                    "ai_event_id": event.id,
                    "mait_id": event.mait_id,
                    "straw": straw.unique_straw_no,
                },
            )

    for line in event.consumables.select_related("consumable").all():
        try:
            consume_supply(
                mait=event.mait,
                consumable=line.consumable,
                qty=line.qty,
                ai_event_id=event.id,
                actor=actor,
            )
        except InsufficientStock as short:
            if not without_stock:
                raise

            # Same rule, same reason: the sheath was opened whatever the count says.
            event.stock_deducted = False
            AIEventTimeline.objects.create(
                ai_event=event,
                from_status=event.status,
                to_status=event.status,
                note=f"Closed without a stock movement — {short}"[:255],
                actor=actor,
            )


@transaction.atomic
def complete_ai_event(event: AIEvent, *, actor=None, without_stock: bool = False) -> AIEvent:
    """
    Finalise an AI event: deduct the straw and close it, atomically (SRS §6.4.3).

    The whole thing runs in one transaction, and the inventory row is locked inside it, so
    two concurrent completions cannot both succeed against one straw (ADR 0002).

    Deliberately kept small and free of I/O. No S3 upload, no SMS, no outbound HTTP —
    anything slow inside this block would hold the row lock while it waited.
    """
    # Re-read the event under its own lock, not just the inventory row. The status is decided
    # against the row as it is now, so a completion racing a duplicate capture step reads the
    # committed truth rather than the instance its caller happened to load — the same stale-read
    # guard `attach_photo` and `mark_payment_pending` now carry.
    event = AIEvent.objects.select_for_update().get(pk=event.pk)

    if event.status == AIEvent.Status.COMPLETED:
        # Not an error. A retry whose original response was lost lands here, and the
        # honest answer is that the event is already complete.
        return event

    if not event.can_transition_to(AIEvent.Status.COMPLETED):
        raise InvalidStateTransition(f"Cannot complete an AI event in state '{event.status}'.")

    # SRS §6.5.3 — payment must be verified first. Checked inside the transaction so a
    # concurrent payment change cannot slip in between the check and the deduction.
    payment = getattr(event, "payment", None)
    if payment is None or not payment.is_verified:
        raise PaymentNotVerified()

    if event.semen_batch_id is None:
        raise InvalidStateTransition("This event has no verified straw to deduct.")

    consumables = list(event.consumables.select_related("consumable").all())

    _deduct_the_stock(event, actor=actor, without_stock=without_stock)

    used = [f"{event.doses} straw" if event.doses == 1 else f"{event.doses} straws"]
    used += [f"{line.qty} × {line.consumable.name}" for line in consumables]
    _transition(
        event,
        AIEvent.Status.COMPLETED,
        actor=actor,
        note=f"Payment initiated, {', '.join(used)} deducted"[:255],
    )
    event.completed_at = timezone.now()
    event.save(update_fields=["status", "completed_at", "stock_deducted", "updated_at"])

    record_audit(
        action="state_change",
        entity_type="ai_event",
        entity_id=event.id,
        actor=actor,
        meta={
            "to": AIEvent.Status.COMPLETED,
            "straw": event.straw_unique_no,
            "stock_deducted": event.stock_deducted,
            "mait_id": event.mait_id,
            "mpp_code": event.mpp.mpp_code,
        },
    )
    # The insemination is finished; the question it asked is not. Booked here rather than by
    # a sweep looking for events that were missed, so a check exists the moment the event
    # does — and imported locally, because the pregnancy services import this module's models
    # and naming them at the top would close the loop.
    from apps.pregnancy.services import schedule_check

    schedule_check(event, actor=actor)

    # The CRM request this insemination answered is now fulfilled, so it is closed here — the same
    # reasoning as the pregnancy check: booked the moment the event exists rather than by a later
    # sweep. This is what clears the Mait's home bell, which counts *open* requests; acknowledging
    # one never cleared it, and doing the AI is what should. Local import for the same reason.
    from apps.service_requests.services import close_request_for_event

    close_request_for_event(event, actor=actor)

    logger.info(
        "AI event completed",
        extra={"ai_event_id": event.id, "doses": event.doses},
    )
    return event


@transaction.atomic
def finalize_member_capture(event: AIEvent, *, amount, actor=None) -> AIEvent:
    """
    Record a member's verified deduction and complete the event, in one transaction.

    The back half of the one-step finish (``finalize``). Its front half — attaching the proof
    photo — has already run by the time this is called, so here the event is at
    ``photo_captured`` with its photo on file, and all that is left is the payment row and the
    completion the step-by-step close would have made as two more round trips.

    A member pays nothing in the yard: the ₹``amount`` (the administrator's breed rate) is a
    deduction against her milk payout, settled by finance in their own software. So the row is
    written ``VERIFIED`` on creation, exactly as ``payments.PaymentInitiateView`` does for the
    member case — there is no authorisation to wait on, and a pending status would hold the
    capture open forever. ``get_or_create`` keyed on the event makes a replay reuse the row
    rather than add a second.

    Then the ordinary completion runs: it re-reads the event under a lock, deducts exactly one
    straw, closes the event and books the pregnancy check — so the one-straw-per-completion and
    replay-is-a-no-op guarantees the completion suite defends hold here unchanged.
    """
    from apps.payments.models import Payment

    payment, created = Payment.objects.get_or_create(
        ai_event=event,
        defaults={
            "mode": Payment.Mode.DEDUCTION,
            "amount": amount,
            "status": Payment.Status.VERIFIED,
        },
    )
    if not created and not payment.is_verified:
        payment.mode = Payment.Mode.DEDUCTION
        payment.amount = amount
        payment.status = Payment.Status.VERIFIED
        payment.save(update_fields=["mode", "amount", "status", "updated_at"])

    # photo_captured → payment_pending, the step `complete_ai_event` requires. A no-op if the
    # event is already there (a replay, or a photo that raced ahead).
    if event.can_transition_to(AIEvent.Status.PAYMENT_PENDING):
        mark_payment_pending(event, actor=actor)

    return complete_ai_event(event, actor=actor)


@transaction.atomic
def office_force_complete(event: AIEvent, *, amount, actor=None, reason: str = "") -> AIEvent:
    """
    Close a member capture the office has decided to finish *without* its proof photo.

    The deliberate exception to the rule that an insemination needs its photo to complete. A
    capture the Mait left at ``straw_verified`` whose photo never reached the server — the
    handset lost it, or it was never taken — and that the office nonetheless accepts as done.
    It records the same verified deduction and deducts the same one straw the ordinary close
    does; it simply attaches no photo, so the record carries no proof, which the audit and the
    timeline both say plainly.

    ``straw_verified`` has nowhere to go but ``photo_captured``, so the event is stepped through
    that state with no photo and a note that says why — the proof is being waived on purpose and
    on the record, not skipped quietly. From there the ordinary member back-half runs: the
    verified deduction and the one-straw completion, with every guarantee ``complete_ai_event``
    makes intact. Member only, like ``office_complete`` (a non-member authorises her own payment
    with a code the office cannot enter); a replay of an already-completed event is a no-op.
    """
    event = AIEvent.objects.select_for_update().get(pk=event.pk)
    if event.status == AIEvent.Status.COMPLETED:
        return event
    if event.status == AIEvent.Status.STRAW_VERIFIED:
        _transition(
            event,
            AIEvent.Status.PHOTO_CAPTURED,
            actor=actor,
            note=reason or "Completed by the office without a proof photo",
        )
        event.save(update_fields=["status", "updated_at"])
    return finalize_member_capture(event, amount=amount, actor=actor)


@transaction.atomic
def office_attach_photo(
    event: AIEvent,
    *,
    photo_url: str,
    thumbnail_url: str = "",
    checksum: str = "",
    ahash: str = "",
    dhash: str = "",
    actor=None,
) -> AIEvent:
    """
    Attach the proof photo the office received for a capture the Mait left without one.

    The kinder sibling of ``office_force_complete``: rather than waive the evidence, the office
    supplies it — the Mait sent the picture another way (WhatsApp, a card reader, a colleague's
    phone) because the handset never got it to the server. The photo goes on the record exactly as
    the handset's would — same storage, thumbnail, checksum and fingerprints — and a capture still
    at ``straw_verified`` steps to ``photo_captured``, so it can then be completed normally.

    What it deliberately does **not** take from the upload:

    - ``performed_at`` stays as it is. The insemination happened when the Mait recorded it; the
      moment an operator uploads a file in the office is not when the animal was served.
    - No GPS. A file handed to the office carries no trustworthy handset fix, so the pin stays
      empty ("No location recorded") rather than inventing one.
    - ``photo_source`` is ``gallery``: a chosen picture, never passed off as a live capture.

    Locked and re-read like every other transition. Refused when a photo is already on file (the
    record's evidence is never overwritten), and on any event that is not unfinished — a draft
    has no checked straw, and a completed or cancelled record is closed.
    """
    event = AIEvent.objects.select_for_update().get(pk=event.pk)

    if event.ai_photo_url:
        raise DomainError("This capture already has its proof photo. It is never replaced.")
    unfinished = (
        AIEvent.Status.STRAW_VERIFIED,
        AIEvent.Status.PHOTO_CAPTURED,
        AIEvent.Status.PAYMENT_PENDING,
    )
    if event.status not in unfinished:
        raise InvalidStateTransition(
            "A proof photo can only be added to an unfinished capture whose straw has been "
            "checked — not to a draft, or to a completed or cancelled event."
        )

    note = "AI proof photo uploaded by the office"
    if event.status == AIEvent.Status.STRAW_VERIFIED:
        _transition(event, AIEvent.Status.PHOTO_CAPTURED, actor=actor, note=note)
    else:
        # Already past the photo step without one (a capture moved on with the photo lost): no
        # status change, but the trail still says the evidence arrived, when and from whom.
        AIEventTimeline.objects.create(
            ai_event=event,
            from_status=event.status,
            to_status=event.status,
            note=note,
            actor=actor,
        )

    event.ai_photo_url = photo_url
    event.ai_photo_thumbnail_url = thumbnail_url
    event.ai_photo_checksum = checksum
    event.photo_source = AIEvent.PhotoSource.GALLERY
    event.save(
        update_fields=[
            "ai_photo_url",
            "ai_photo_thumbnail_url",
            "ai_photo_checksum",
            "photo_source",
            "status",
            "updated_at",
        ]
    )
    # Fingerprinted in the same transaction, as on the handset's path, so the office's photo
    # takes part in duplicate detection like any other.
    upsert_fingerprint(event, checksum=checksum, ahash=ahash, dhash=dhash)
    return event


@transaction.atomic
def cancel_ai_event(event: AIEvent, *, reason: str = "", actor=None) -> AIEvent:
    """
    Abort a draft (SRS §11 `cancelled`).

    Terminal, and no straw is deducted — a cancelled event must never touch stock.

    Locked and re-read like the other transitions, so a cancel that loaded the event early can
    never overwrite a status that has since advanced — least of all cancel a capture that has
    already completed.
    """
    event = AIEvent.objects.select_for_update().get(pk=event.pk)
    if event.status == AIEvent.Status.COMPLETED:
        raise InvalidStateTransition("A completed AI event cannot be cancelled.")
    if event.status == AIEvent.Status.CANCELLED:
        return event

    _transition(event, AIEvent.Status.CANCELLED, actor=actor, note=reason or "Cancelled")
    event.cancelled_reason = reason
    event.save(update_fields=["status", "cancelled_reason", "updated_at"])
    return event
