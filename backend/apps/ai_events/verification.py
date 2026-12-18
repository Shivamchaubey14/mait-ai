"""
Evidence verification — duplicate-photo detection and fraud-risk scoring.

This is the server-side half of the proof-photo check. The handset captures a live photo of the
Mait beside the served animal; this module asks, once the photo has reached us, whether that
photo is genuine evidence or something reused. It runs *after* the capture has been accepted and
committed — never on the field user's critical path (SRS: "do not make the field employee wait
for a cloud model"). A capture is never blocked or reopened by anything here.

What it does today, all on CPU with no model weights and no extra dependency beyond the Pillow
the thumbnail path already uses:

* **Exact-duplicate detection** — SHA-256 of the photo bytes, already recorded on the event, is
  compared across every other event's evidence. The same file submitted twice is caught however
  it is relabelled.
* **Near-duplicate detection** — a perceptual hash (difference hash + average hash) survives
  re-compression, resizing and a screenshot of a screen, which an exact checksum does not. Two
  photos that are "the same picture" land within a small Hamming distance of each other.
* **Signal-based risk** — a chosen (gallery) photo, a missing or EXIF-sourced GPS pin, and any
  duplicate hit are combined into a Low/Medium/High/Critical band with the reasons recorded.

* **Lighting + object detection** (``detection`` module). Brightness is always measured — AI is
  routinely done in the evening and at night, so a dark frame is normal and never, on its own, a
  risk. When a detector is configured (optional, off by default) the person and animal are looked
  for, folded into the band *night-aware*: a subject unconfirmed in low light is inconclusive, not
  missing. Computed once per capture and preserved across the cheap near-duplicate re-scores.

What it deliberately does *not* do, and says so in the stored result rather than pretending
otherwise: AI-gun / glove detection (no model for those classes here) and registration-vs-proof
animal re-identification. Those need learned models and labelled field data; this build records
them as ``not_run`` so the dashboard shows an honest picture and the pipeline has a slot to fill.

A failed check never proves a service did not happen — it flags evidence for a human to look at
(SRS §7.5, §7.7). Nothing here withholds pay or changes a payment; it produces evidence and a
band, and an authorised reviewer decides.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from django.utils import timezone

if TYPE_CHECKING:  # pragma: no cover
    from PIL.Image import Image as PILImage

logger = logging.getLogger(__name__)

# --- tuning knobs ----------------------------------------------------------------------------
# Two 64-bit perceptual hashes within this Hamming distance are treated as the same picture. 0
# is identical; ~10 still catches a re-save or a light crop while staying clear of two genuinely
# different photos of the same cow (which typically differ by 20+). Deliberately conservative: a
# near-duplicate is a flag for review, and a false flag costs a reviewer's minute, so the bar is
# set to avoid them rather than to catch every last edit.
NEAR_DUPLICATE_MAX_DISTANCE = 10

# Risk bands. Score is 0–100; the band is the first threshold the score meets, but a hard rule
# (an exact duplicate against a *different animal*) overrides straight to Critical.
RISK_THRESHOLDS = (
    ("critical", 80),
    ("high", 55),
    ("medium", 25),
    ("low", 0),
)


# --- perceptual hashing (pure Pillow, no numpy) ----------------------------------------------
def _bits_to_hex(bits: list[int]) -> str:
    """64 bits (MSB first) → 16 lowercase hex chars, zero-padded."""
    value = 0
    for bit in bits:
        value = (value << 1) | (1 if bit else 0)
    return f"{value:0{len(bits) // 4}x}"


def average_hash(image: PILImage) -> str:
    """
    aHash: shrink to 8×8 greyscale, then 1 where a pixel is at or above the mean.

    Cheap and stable against brightness and scale. Complements dHash: the two miss different
    edits, so a hit on either is worth a look.
    """
    small = image.convert("L").resize((8, 8))
    # tobytes() rather than getdata(): for an 8-bit greyscale image it is the 64 pixel values in
    # row-major order, and getdata() is deprecated in Pillow 12.
    pixels = list(small.tobytes())
    mean = sum(pixels) / len(pixels)
    return _bits_to_hex([1 if p >= mean else 0 for p in pixels])


def difference_hash(image: PILImage) -> str:
    """
    dHash: shrink to 9×8 greyscale, then 1 where each pixel is brighter than its right neighbour.

    Encodes gradients rather than absolute values, so it shrugs off gamma and compression — the
    workhorse for "the same photo, re-saved or screenshotted".
    """
    small = image.convert("L").resize((9, 8))
    px = small.load()
    bits: list[int] = []
    for row in range(8):
        for col in range(8):
            bits.append(1 if px[col, row] > px[col + 1, row] else 0)
    return _bits_to_hex(bits)


def perceptual_hashes(image: PILImage) -> tuple[str, str]:
    """Return ``(ahash, dhash)`` for a decoded image. Raises if the image cannot be processed."""
    return average_hash(image), difference_hash(image)


def hamming_hex(a: str, b: str) -> int:
    """Number of differing bits between two equal-length hex hashes. ``-1`` if not comparable."""
    if not a or not b or len(a) != len(b):
        return -1
    try:
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except ValueError:
        return -1


# --- orchestration ---------------------------------------------------------------------------
# Detection is split in two so each half can run where it belongs:
#
# * ``run_verification`` is the instant, per-capture path. It does the *exact*-duplicate check — a
#   keyed SHA-256 lookup that stays O(1)-ish however large the table — plus the source/GPS signals,
#   and scores the event immediately. The field user has long since moved on; this just writes a
#   first verdict the moment the photo lands.
# * Near-duplicate detection needs to compare one photo against the *whole* corpus, which does not
#   scale as a per-capture scan. It runs in ``tasks.reconcile_near_duplicates`` on a BK-tree, and
#   writes ``DuplicateMatch`` rows of kind ``near``. A newly captured event therefore gets its
#   near-duplicate verdict on the next sweep, not instantly — acceptable for a background fraud
#   check, and the reason the two kinds of match are owned by two different code paths.
#
# ``score_event`` is the shared tail: it reads whatever ``DuplicateMatch`` rows exist (exact and
# near) plus the event's own signals and (re)writes the ``VerificationResult``. Both paths call it,
# so a result always reflects every match currently on record.


def run_verification(event_id: int):
    """
    Exact-duplicate + signal check for one event, scored immediately. Returns its
    ``VerificationResult`` (or ``None`` if the event has gone). Idempotent: it rewrites only the
    event's *exact* matches and re-scores, leaving near matches (owned by the sweep) untouched.
    """
    # Imported here, not at module top, so importing this module (e.g. for the hash helpers in a
    # migration or a shell) never drags in the app registry before it is ready.
    from .models import AIEvent, DuplicateMatch, EvidenceFingerprint

    event = AIEvent.objects.select_related("animal", "mait").filter(pk=event_id).first()
    if event is None:
        return None

    fingerprint = EvidenceFingerprint.objects.filter(event=event).first()

    # Rewrite this event's exact matches from scratch (a re-run is a true recompute). Near matches
    # are left alone — the sweep owns them.
    DuplicateMatch.objects.filter(event=event, kind=DuplicateMatch.Kind.EXACT).delete()
    if fingerprint and fingerprint.sha256:
        others = (
            EvidenceFingerprint.objects.exclude(event_id=event.id)
            .filter(sha256=fingerprint.sha256)
            .select_related("event")
        )
        for other in others:
            _record_match(DuplicateMatch, event, other.event, DuplicateMatch.Kind.EXACT, 0)

    # Lighting + object detection, computed once here (the per-capture path), off the field user's
    # critical path. Best-effort: if the photo cannot be re-opened the analyser is handed nothing
    # and records detection as unavailable, just as a deployment with no model does. Never raises.
    detection = _analyse_photo(event)
    return score_event(event, detection=detection)


def _analyse_photo(event) -> dict:
    """Re-open this event's proof photo and run lighting + object analysis. Never raises."""
    from . import detection as detection_mod
    from .storage import open_stored_image

    try:
        image = open_stored_image(event.ai_photo_url)
        if image is None:
            return {"status": "unavailable", "note": "The proof photo could not be re-opened."}
        return detection_mod.analyse(image)
    except Exception:  # pragma: no cover - defensive; analyse is already guarded
        logger.warning("Photo analysis failed for event %s", event.pk, exc_info=True)
        return {"status": "unavailable", "note": "Photo analysis failed."}


def score_event(event, detection=None):
    """
    (Re)compute one event's ``VerificationResult`` from the ``DuplicateMatch`` rows on record plus
    its own source/GPS signals and photo analysis. The single place risk is decided, so exact and
    near detection agree on how a match becomes a band.

    ``detection`` is the lighting/object-detection dict from :func:`analyse`, passed on the
    per-capture path where it was just computed. On the near-duplicate sweep it is ``None`` and the
    stored detection is reused — the sweep re-scores cheaply and never re-runs inference.
    """
    from .models import AIEvent, DuplicateMatch, ProofPhotoCheck, VerificationResult

    result, _ = VerificationResult.objects.get_or_create(event=event)
    if detection is not None:
        result.detection = detection
    matches = list(DuplicateMatch.objects.filter(event=event).select_related("matched_event"))
    exact = [m for m in matches if m.kind == DuplicateMatch.Kind.EXACT]
    near = [m for m in matches if m.kind == DuplicateMatch.Kind.NEAR]

    reasons: list[str] = []
    score = 0
    force_critical = False

    if exact:
        score += 60
        reasons.append(
            f"The exact same image is on file for {len(exact)} other "
            f"event{'s' if len(exact) != 1 else ''}."
        )
        if any(m.matched_event.animal_id != event.animal_id for m in exact):
            force_critical = True

    min_near_distance: int | None = None
    if near:
        score += 35
        min_near_distance = min(m.distance for m in near)
        reasons.append(
            f"A near-identical image is on file for {len(near)} other "
            f"event{'s' if len(near) != 1 else ''} (closest {min_near_distance} bits apart)."
        )
        if any(m.matched_event.animal_id != event.animal_id for m in near):
            force_critical = True

    if event.photo_source == AIEvent.PhotoSource.GALLERY:
        score += 25
        reasons.append("The proof photo was chosen from the gallery, not taken live in the app.")

    gps_present = event.gps_lat is not None and event.gps_lng is not None
    if not gps_present:
        score += 15
        reasons.append("No GPS pin was recorded with the capture.")
    elif event.gps_source == AIEvent.GpsSource.PHOTO:
        score += 10
        reasons.append("The GPS pin came from the photo's EXIF, which can be anywhere.")

    # Object detection folds in here. Night-aware by design: AI is routinely done after dark, so a
    # photo too dim to read never adds risk — a non-detection in low light is inconclusive, not a
    # missing person or animal. Only a *well-lit* photo that plainly lacks one adds a mild signal.
    object_check, det_score, det_reasons = _detection_signal(result.detection or {})
    score += det_score
    reasons.extend(det_reasons)

    # The selfie gate (photo_gate). A photo let through despite failing — the refusal limit was
    # reached, or the gate is only recording — is the strongest signal it gives; refused attempts
    # before an accepted photo are a milder one: the Mait did retake it, but tried a selfie first.
    gate_outcomes = list(
        ProofPhotoCheck.objects.filter(event=event).values_list("outcome", flat=True)
    )
    refused = sum(1 for o in gate_outcomes if o == ProofPhotoCheck.Outcome.REJECTED)
    accepted_failing = any(o != ProofPhotoCheck.Outcome.REJECTED for o in gate_outcomes)
    if accepted_failing:
        score += 45
        reasons.append(
            "The accepted proof photo failed the selfie check: it does not show the Mait, gloves, "
            "the AI gun and the animal together."
        )
    if refused:
        score += 20
        reasons.append(
            f"{refused} selfie or incomplete photo{'s were' if refused != 1 else ' was'} refused "
            "for this capture before the photo on file."
        )

    score = min(score, 100)
    level = _band(score)
    if force_critical:
        level = VerificationResult.Risk.CRITICAL
        reasons.insert(
            0, "The same photo appears on an event for a different animal — likely reuse."
        )

    result.status = VerificationResult.Status.PROCESSED
    result.risk_level = level
    result.risk_score = score
    result.checks = {
        "duplicate": {
            "exact": len(exact),
            "near": len(near),
            "min_near_distance": min_near_distance,
            "threshold": NEAR_DUPLICATE_MAX_DISTANCE,
        },
        "photo_source": event.photo_source,
        "gps": {"present": gps_present, "source": event.gps_source},
        "object_detection": object_check,
        "photo_gate": {"refused": refused, "accepted_failing": accepted_failing},
        # Still honest about what no model in this build does: registration-vs-proof animal
        # re-identification has not run.
        "animal_match": {
            "status": "not_run",
            "note": "Registration-vs-proof animal re-identification is not enabled in this build.",
        },
    }
    result.reasons = reasons
    result.computed_at = timezone.now()
    fields = [
        "status", "risk_level", "risk_score", "checks", "reasons", "computed_at", "updated_at"
    ]
    if detection is not None:
        fields.append("detection")
    result.save(update_fields=fields)
    return result


def _detection_signal(detection: dict) -> tuple[dict, int, list[str]]:
    """
    Turn a stored detection dict into the ``object_detection`` check, a risk delta and any reasons.

    The night rule lives here. ``low_light`` set and the subject not confirmed → the check is
    "inconclusive" and the delta is zero: darkness is expected and proves nothing. Only a well-lit
    frame that confidently lacks a person or the animal earns a modest delta.
    """
    status = detection.get("status")
    brightness = detection.get("brightness")
    low_light = detection.get("low_light")

    if status not in ("ok",):
        # Not run (no model) or errored — recorded plainly, no risk either way.
        note = detection.get(
            "note", "Person / animal detection is not enabled in this build."
        )
        return (
            {"status": "not_run", "note": note, "brightness": brightness, "low_light": low_light},
            0,
            [],
        )

    person = detection.get("person", {})
    animal = detection.get("animal", {})
    person_ok = bool(person.get("detected"))
    animal_ok = bool(animal.get("detected"))

    check = {
        "status": "run",
        "brightness": brightness,
        "low_light": low_light,
        "person": person,
        "animal": animal,
        "ai_gun": detection.get("ai_gun", {"status": "not_run"}),
        "gloves": detection.get("gloves", {"status": "not_run"}),
    }

    if person_ok and animal_ok:
        return check, 0, []

    if low_light:
        # The camera, not the field — do not penalise an evening or night capture.
        check["quality"] = "inconclusive_low_light"
        check["note"] = (
            "Low light (evening/night AI is routine) — person/animal could not be confirmed. "
            "Treated as inconclusive, not missing."
        )
        return check, 0, []

    if not person_ok and not animal_ok:
        return (
            check,
            15,
            ["A well-lit proof photo with neither a person nor the animal clearly visible."],
        )
    if not animal_ok:
        return check, 10, ["The served animal is not clearly visible in a well-lit proof photo."]
    return check, 10, ["No person is clearly visible beside the animal in a well-lit proof photo."]


def reconcile_near_duplicates() -> dict:
    """
    Rebuild every event's *near*-duplicate matches from the whole fingerprint corpus, using a
    BK-tree, and re-score the events whose matches changed.

    This is the scalable half of duplicate detection. It is a full recompute of near matches: it
    builds one BK-tree over all perceptual hashes, queries each within the threshold, and rewrites
    the ``near`` ``DuplicateMatch`` rows in one pass — correct however many workers uploaded in the
    meantime, with no per-worker cached tree to drift out of step. Meant to run on a schedule (see
    ``tasks.reconcile_near_duplicates``); cheap enough for a nightly job well past a million rows.
    """
    from django.db import transaction

    from .bktree import BKTree
    from .models import AIEvent, DuplicateMatch, EvidenceFingerprint, VerificationResult

    fingerprints = list(
        EvidenceFingerprint.objects.exclude(dhash="").values("event_id", "dhash")
    )

    tree = BKTree(hamming_hex)
    for fp in fingerprints:
        tree.add(fp["dhash"], fp["event_id"])

    # Every event currently carrying a raised band, read from the result table rather than from the
    # near rows. A near match only ever vanishes when the event it pointed at is deleted — and that
    # delete cascades the near row away before this runs, so reading "who had a near match" from
    # DuplicateMatch would miss exactly the survivor that now needs re-scoring down. The result
    # table is not cascaded, and a near match always lifts the band above low, so this is a safe
    # superset of the events whose near finding may have gone stale. It is small (flags are rare).
    previously_flagged = set(
        VerificationResult.objects.exclude(risk_level=VerificationResult.Risk.LOW).values_list(
            "event_id", flat=True
        )
    )

    new_rows: list = []
    now_near: set[int] = set()
    for fp in fingerprints:
        event_id = fp["event_id"]
        for distance, other_event_id in tree.query(fp["dhash"], NEAR_DUPLICATE_MAX_DISTANCE):
            if other_event_id == event_id:
                continue
            new_rows.append(
                DuplicateMatch(
                    event_id=event_id,
                    matched_event_id=other_event_id,
                    kind=DuplicateMatch.Kind.NEAR,
                    distance=distance,
                )
            )
            now_near.add(event_id)

    with transaction.atomic():
        DuplicateMatch.objects.filter(kind=DuplicateMatch.Kind.NEAR).delete()
        DuplicateMatch.objects.bulk_create(new_rows, ignore_conflicts=True)

    # Re-score everyone whose near set appeared, changed or vanished.
    affected = now_near | previously_flagged
    events = AIEvent.objects.select_related("animal").filter(pk__in=affected)
    for event in events:
        score_event(event)

    return {
        "fingerprints": len(fingerprints),
        "near_rows": len(new_rows),
        "rescored": len(affected),
    }


def _band(score: int) -> str:
    for level, floor in RISK_THRESHOLDS:
        if score >= floor:
            return level
    return "low"


def _record_match(DuplicateMatch, event, matched_event, kind: str, distance: int) -> None:
    """Create a duplicate-match row, tolerating a re-run (unique constraint makes it a no-op)."""
    DuplicateMatch.objects.update_or_create(
        event=event,
        matched_event=matched_event,
        kind=kind,
        defaults={"distance": distance},
    )
