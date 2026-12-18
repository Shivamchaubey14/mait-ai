"""
The proof-photo gate: no selfies, and the whole procedure in one frame.

Some Maits were closing an insemination with a selfie — their own face, close up, taken on the
front camera — rather than a photograph of the service. A selfie proves somebody held a phone; it
does not prove an animal was inseminated. The dairy's rule is that the proof photo shows **all
four** together:

* the Mait (the technician performing the AI — at least their arm at the animal),
* gloves on their hands,
* the AI gun (the insemination sheath / gun),
* the animal.

**Enforced on the server, so it works on every handset already in the field.** The photo upload
(`PATCH /ai-events/{id}/photo/`) and the one-step member close (`POST /ai-events/{id}/finalize/`)
ask a vision model to look at the photograph *before* it is stored as proof. The model runs in
Ollama on the dairy's own server (``PHOTO_GATE_MODEL``, by default ``qwen2.5vl:3b``): free, and the
photo never leaves the building. A photo that fails
is refused with a ``400`` whose ``detail`` is a Hindi sentence — "सेल्फ़ी न लें …" — naming what the
frame is missing. The installed app already shows a refusal's ``detail`` to the Mait (on the
waiting list for a queued close), so no app update is needed for the message to reach them; a
Hindi push notification is sent as well, so it is seen even with the app in the background.

A refused photo is **kept**, not discarded: it is filed under ``ai-photos/rejected/`` with the
model's verdict as a ``ProofPhotoCheck`` row, and the admin's AI Verification screen lists them
under *Selfie taken*. That is the record of who is trying it, which is the point of the exercise.

**What this will never do is strand a real insemination.** Three safety valves:

* *No model, no block.* With ``PHOTO_GATE_MODE=off``, or Ollama not running, or
  the vision model not pulled, every photo is accepted exactly as before.
* *A failed check is an accepted photo.* If the model cannot be reached, times out, or declines,
  the photo is accepted. A village connection or a model outage must not stop AI work; the
  background verification still runs on the photo as it always has.
* *A limit on refusals per capture.* After ``PHOTO_GATE_MAX_REJECTIONS`` refused photos for the
  same insemination (default 3), the next photo is accepted — and marked, so it lands in the
  review queue at high risk with the earlier attempts beside it. A genuine photo in a dark shed the
  model cannot read is let through for a person to judge; a Mait who keeps sending selfies is
  let through only into review, with every selfie on file.

**Flag is the default** (``PHOTO_GATE_MODE=flag``): nothing is ever refused. The photo is stored
and the AI is completed as usual; the check runs afterwards in the background
(``check_accepted_photo``). A failing photo is filed as ``FLAGGED``, the Mait gets a Hindi
reminder ("सेल्फ़ी न लें"), and the event is re-scored into the review queue. The office sees it
under *Selfie taken* and verifies it (approve / reject / recapture) there. ``block`` refuses at
upload instead, as described above.
"""

from __future__ import annotations

import base64
import io
import json
import logging
from dataclasses import asdict, dataclass, field

from django.conf import settings

from apps.core.exceptions import DomainError

logger = logging.getLogger(__name__)

MODE_OFF = "off"
MODE_FLAG = "flag"
MODE_BLOCK = "block"

#: The long edge the photo is shrunk to before the model sees it. Enough to make out a glove and
#: an AI gun; far fewer image tokens than a 12 MP original, which matters on a CPU-only server.
SEND_MAX_EDGE = 768
SEND_QUALITY = 85

#: The four things the frame must hold, in the order the Hindi message names them.
REQUIRED = ("technician", "gloves", "ai_gun", "animal")

#: How each missing item is named in Hindi.
MISSING_HI = {
    "technician": "आप (मैत)",
    "gloves": "दस्ताने पहने हाथ",
    "ai_gun": "AI गन",
    "animal": "पशु",
}

#: The four, in the sentence every refusal carries.
ALL_FOUR_HI = "दस्ताने पहने हाथ, AI गन, आप (मैत) और पशु"

SYSTEM_PROMPT = """\
You check proof photos for an Indian dairy's artificial insemination (AI) service. A field \
technician (a "Mait") inseminates a cow or buffalo and must photograph the procedure as proof. \
Some technicians cheat by sending a selfie instead.

A valid proof photo shows ALL FOUR of these together in one frame:
1. technician: the person performing the insemination. Their body, or at the very least their \
arm and hand at the animal's rear, counts. A face is not required.
2. gloves: a glove worn on the technician's hand or arm. The long plastic AI sleeve glove \
(often transparent, white, blue, pink or orange, reaching the shoulder) counts, as does an \
ordinary examination glove.
3. ai_gun: the insemination gun / straw applicator: a thin rod (usually steel or plastic, often \
with a sheath, 40-50 cm long) held by or near the technician's hand at the animal.
4. animal: a cow or buffalo (any breed, any colour). Part of the animal, such as its hindquarters, \
counts.

is_selfie is true when the photo is a self-portrait: the photographer's own face is the main \
subject, it is taken at arm's length or with a front camera, the person is posing toward the \
lens, and the procedure is not what the photo is of. A photo taken by a helper that shows the \
technician working at the animal is NOT a selfie, even if the technician's face is visible.

Field photos are often taken in the evening, in sheds, at night with a torch, blurred, or at odd \
angles. Judge what is actually visible. Mark an item visible when you can reasonably make it out, \
even if it is partly hidden or dim. Mark it not visible only when it is absent or genuinely \
impossible to make out. Set too_dark_or_blurry when the photo is too dark or blurred to judge \
at all.

Answer in JSON only, matching the schema. explanation: one short English sentence on what the \
photo shows."""

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "is_selfie": {"type": "boolean"},
        "technician_visible": {"type": "boolean"},
        "gloves_visible": {"type": "boolean"},
        "ai_gun_visible": {"type": "boolean"},
        "animal_visible": {"type": "boolean"},
        "too_dark_or_blurry": {"type": "boolean"},
        "explanation": {"type": "string"},
    },
    "required": [
        "is_selfie",
        "technician_visible",
        "gloves_visible",
        "ai_gun_visible",
        "animal_visible",
        "too_dark_or_blurry",
        "explanation",
    ],
    "additionalProperties": False,
}


@dataclass
class Verdict:
    """What the check concluded about one photo."""

    #: ``pass`` — all four present, not a selfie. ``fail`` — a selfie, or something missing.
    #: ``unchecked`` — no model ran (off, not configured, unreachable, declined); accepted.
    status: str
    is_selfie: bool = False
    present: dict = field(default_factory=dict)
    too_dark_or_blurry: bool = False
    explanation: str = ""
    model: str = ""
    note: str = ""

    @property
    def failed(self) -> bool:
        return self.status == "fail"

    @property
    def missing(self) -> list[str]:
        return [item for item in REQUIRED if not self.present.get(item, False)]

    def as_dict(self) -> dict:
        data = asdict(self)
        data["missing"] = self.missing if self.status != "unchecked" else []
        return data


# --------------------------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------------------------
def mode() -> str:
    value = (getattr(settings, "PHOTO_GATE_MODE", MODE_FLAG) or MODE_FLAG).strip().lower()
    return value if value in (MODE_OFF, MODE_FLAG, MODE_BLOCK) else MODE_FLAG


def base_url() -> str:
    return getattr(settings, "PHOTO_GATE_OLLAMA_URL", "") or settings.OLLAMA_BASE_URL


def model_name() -> str:
    return getattr(settings, "PHOTO_GATE_MODEL", "") or "qwen2.5vl:3b"


def keep_alive():
    """
    How long Ollama keeps the model in memory after a check. Default: always (-1).

    Loading the model from disk takes most of a minute on a CPU-only server; a Mait whose photo
    arrives while it is unloaded waits for that, past the timeout, and the photo is accepted
    unchecked. Kept loaded, a check takes 10–30 s.
    """
    value = getattr(settings, "PHOTO_GATE_KEEP_ALIVE", "-1")
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def is_configured() -> bool:
    """A model can be asked at all: the gate is on and names a vision model."""
    return mode() != MODE_OFF and bool(model_name())


def max_rejections() -> int:
    return max(int(getattr(settings, "PHOTO_GATE_MAX_REJECTIONS", 3) or 0), 0)


# --------------------------------------------------------------------------------------------
# The model call
# --------------------------------------------------------------------------------------------
def _jpeg_for_sending(raw: bytes) -> bytes:
    """Shrink and re-encode as JPEG. EXIF rotation is applied so the model sees it upright."""
    from PIL import Image, ImageOps

    image = Image.open(io.BytesIO(raw))
    image = ImageOps.exif_transpose(image).convert("RGB")
    image.thumbnail((SEND_MAX_EDGE, SEND_MAX_EDGE))
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=SEND_QUALITY)
    return out.getvalue()


def classify(raw: bytes) -> dict:
    """
    Ask the local vision model (Ollama) what the photo shows. Returns the parsed JSON verdict,
    or raises.

    Runs on the dairy's own server: the photo never leaves it, and nothing is paid per photo.
    Ollama's ``format`` takes the JSON schema, so the model can only answer in that shape.
    Separate from :func:`check` so tests replace this one function and never reach the network.
    """
    import requests

    image_b64 = base64.standard_b64encode(_jpeg_for_sending(raw)).decode("ascii")
    model = model_name()
    response = requests.post(
        base_url().rstrip("/") + "/api/chat",
        json={
            "model": model,
            "stream": False,
            "format": OUTPUT_SCHEMA,
            # Deterministic: the same photo gets the same verdict.
            "options": {"temperature": 0},
            # Keep the model loaded between captures; loading it again costs many seconds.
            "keep_alive": keep_alive(),
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": "Check this AI proof photo and answer in JSON.",
                    "images": [image_b64],
                },
            ],
        },
        # Connect fast (Ollama down = accepted at once); the answer may take a while on a CPU.
        timeout=(3.0, float(getattr(settings, "PHOTO_GATE_TIMEOUT_S", 60))),
    )
    response.raise_for_status()
    data = json.loads(response.json()["message"]["content"])
    data["_model"] = model
    return data


def _model_missing(exc: Exception) -> bool:
    """Ollama answered 404: it is running but the model has not been downloaded."""
    response = getattr(exc, "response", None)
    return getattr(response, "status_code", None) == 404


def check(raw: bytes) -> Verdict:
    """
    Judge one photo. Never raises: anything that goes wrong is ``unchecked``, i.e. accepted.
    """
    if not is_configured():
        return Verdict(status="unchecked", note="Photo check is not enabled on this server.")
    try:
        data = classify(raw)
    except Exception as exc:  # network, timeout, auth, refusal, bad JSON, undecodable image
        logger.warning("photo gate: check could not run; photo accepted", exc_info=True)
        if _model_missing(exc):
            ensure_model()
        return Verdict(status="unchecked", note=f"Check did not run: {type(exc).__name__}")

    present = {
        "technician": bool(data.get("technician_visible")),
        "gloves": bool(data.get("gloves_visible")),
        "ai_gun": bool(data.get("ai_gun_visible")),
        "animal": bool(data.get("animal_visible")),
    }
    is_selfie = bool(data.get("is_selfie"))
    verdict = Verdict(
        status="pass",
        is_selfie=is_selfie,
        present=present,
        too_dark_or_blurry=bool(data.get("too_dark_or_blurry")),
        explanation=str(data.get("explanation") or "")[:500],
        model=str(data.get("_model") or ""),
    )
    if is_selfie or verdict.missing:
        verdict.status = "fail"
    return verdict


# --------------------------------------------------------------------------------------------
# What the Mait reads
# --------------------------------------------------------------------------------------------
def hindi_message(verdict: Verdict) -> str:
    """
    The refusal, in Hindi, as the Mait sees it on the phone.

    Leads with the rule ("सेल्फ़ी न लें"), names what this photo is missing, and says how to get
    back to the camera on the app as it is installed: a queued close shows this on the waiting
    list, where *इस रिकॉर्ड को हटाएँ* clears it and the capture reappears under *अधूरे AI* to
    continue (*जारी रखें*) with a new photo.
    """
    parts = ["सेल्फ़ी न लें!"]
    if verdict.too_dark_or_blurry:
        parts.append("फ़ोटो बहुत अंधेरी या धुंधली है।")
    missing = [MISSING_HI[item] for item in verdict.missing]
    if missing:
        parts.append("इस फ़ोटो में नहीं दिखा: " + ", ".join(missing) + "।")
    parts.append(f"फ़ोटो में {ALL_FOUR_HI} — चारों एक साथ दिखने चाहिए।")
    parts.append(
        "कृपया दोबारा सही फ़ोटो लें। अगर यह रिकॉर्ड 'ऑफ़िस ने स्वीकार नहीं किया' में दिखे, तो "
        "'इस रिकॉर्ड को हटाएँ' दबाएँ, फिर 'अधूरे AI' में 'जारी रखें' से नई फ़ोटो लें।"
    )
    return " ".join(parts)


#: Shown when payment or completion is asked for a capture whose photo was refused.
PENDING_PHOTO_HI = (
    "सेल्फ़ी न लें! इस AI की फ़ोटो स्वीकार नहीं हुई, इसलिए भुगतान या पूरा नहीं हो सकता। "
    f"पीछे जाकर दोबारा फ़ोटो लें — फ़ोटो में {ALL_FOUR_HI} चारों एक साथ दिखने चाहिए।"
)

#: The push notification's title.
PUSH_TITLE_HI = "सेल्फ़ी न लें — फ़ोटो स्वीकार नहीं हुई"

#: Flag mode: the photo was accepted, the office will look at it. A reminder, not a refusal.
REMINDER_TITLE_HI = "सेल्फ़ी न लें — ऑफ़िस इस फ़ोटो की जाँच करेगा"


def reminder_message(verdict: Verdict) -> str:
    """The flag-mode notice: the AI is saved, but the photo goes to the office to verify."""
    parts = ["आपकी AI फ़ोटो जमा हो गई है, पर इसकी जाँच ऑफ़िस करेगा।"]
    if verdict.is_selfie:
        parts.append("यह फ़ोटो सेल्फ़ी जैसी दिखती है।")
    if verdict.too_dark_or_blurry:
        parts.append("फ़ोटो बहुत अंधेरी या धुंधली है।")
    missing = [MISSING_HI[item] for item in verdict.missing]
    if missing:
        parts.append("इस फ़ोटो में नहीं दिखा: " + ", ".join(missing) + "।")
    parts.append(f"अगली बार सेल्फ़ी न लें — फ़ोटो में {ALL_FOUR_HI} चारों एक साथ दिखें।")
    return " ".join(parts)


# --------------------------------------------------------------------------------------------
# Enforcement: what the upload endpoints call
# --------------------------------------------------------------------------------------------
REJECTED_PREFIX = "ai-photos/rejected"
REJECTED_THUMB_PREFIX = "ai-photos/rejected/thumbs"
THUMB_MAX_EDGE = 320


class SelfieRejected(DomainError):
    """The proof photo is refused. 400 — not 409, which the installed app retries forever."""

    error_code = "selfie-photo-rejected"
    default_detail = PENDING_PHOTO_HI


def _read(uploaded_file) -> bytes:
    uploaded_file.seek(0)
    try:
        return uploaded_file.read()
    finally:
        uploaded_file.seek(0)


def _store_refused(event, uploaded_file, raw: bytes) -> tuple[str, str, str]:
    """File the refused photo and a thumbnail. Never raises — the record matters more."""
    import hashlib

    from django.core.files.base import ContentFile
    from django.core.files.storage import default_storage

    from apps.core.storage import image_path, store_image

    checksum = hashlib.sha256(raw).hexdigest()
    url = thumb = ""
    try:
        url = store_image(
            uploaded_file, prefix=REJECTED_PREFIX, key=event.id, when=event.created_at
        )
    except Exception:
        logger.warning("photo gate: could not store refused photo", exc_info=True)
    try:
        from PIL import Image, ImageOps

        image = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
        image.thumbnail((THUMB_MAX_EDGE, THUMB_MAX_EDGE))
        out = io.BytesIO()
        image.save(out, format="JPEG", quality=80)
        name = image_path(REJECTED_THUMB_PREFIX, event.id, event.created_at, "thumb.jpg")
        thumb = default_storage.url(default_storage.save(name, ContentFile(out.getvalue())))
    except Exception:
        thumb = ""
    finally:
        uploaded_file.seek(0)
    return url, thumb, checksum


def send_push(
    event, message: str, title: str = PUSH_TITLE_HI, kind: str = "proof_photo_rejected"
) -> None:
    """A Hindi push on the Mait's handset. Best-effort; never raises or blocks."""
    try:
        from apps.service_requests import push

        if not push._enabled():
            return
        user = getattr(getattr(event, "mait", None), "user", None)
        if user is None:
            return
        from apps.service_requests.models import PushDevice

        tokens = list(
            PushDevice.objects.filter(user=user, is_active=True)
            .values_list("token", flat=True)
            .distinct()
        )
        if not tokens:
            return
        messages = [
            {
                "to": token,
                "title": title,
                "body": message,
                "sound": "default",
                "priority": "high",
                # The channel the app already registers; a tap on an unknown type is ignored.
                "channelId": "ai-service",
                "data": {"type": kind, "event_id": event.pk},
            }
            for token in tokens
        ]
        import threading

        threading.Thread(target=push._post, args=(messages,), daemon=True).start()
    except Exception:  # pragma: no cover — a notification must never break the upload
        logger.warning("photo gate: push could not be scheduled", exc_info=True)


def enforce(event, uploaded_file, *, request=None) -> Verdict | None:
    """
    Check the proof photo about to be attached to ``event``; refuse it if it fails.

    Returns the verdict when the photo may be stored as proof (it passed, the check could not
    run, or a safety valve let it through). Raises a 400 carrying the Hindi message when it is
    refused. Every failure — refused or let through — is filed as a ``ProofPhotoCheck``.
    """
    # Off: nothing. Flag: never in the Mait's way — the photo is stored at once and checked
    # afterwards, in the background (`check_accepted_photo`), for the office to verify.
    if mode() in (MODE_OFF, MODE_FLAG):
        return None

    from apps.core.models import AuditLog
    from apps.core.services import record_audit

    from .models import ProofPhotoCheck

    raw = _read(uploaded_file)
    verdict = check(raw)
    if not verdict.failed:
        return verdict

    limit = max_rejections()
    refused_before = ProofPhotoCheck.objects.filter(
        event=event, outcome=ProofPhotoCheck.Outcome.REJECTED
    ).count()
    if limit and refused_before >= limit:
        outcome = ProofPhotoCheck.Outcome.ACCEPTED_AFTER_LIMIT
    else:
        outcome = ProofPhotoCheck.Outcome.REJECTED

    message = hindi_message(verdict)
    url, thumb, checksum = _store_refused(event, uploaded_file, raw)
    ProofPhotoCheck.objects.create(
        event=event,
        mait_id=event.mait_id,
        photo_url=url,
        thumbnail_url=thumb,
        checksum=checksum,
        outcome=outcome,
        is_selfie=verdict.is_selfie,
        missing=verdict.missing,
        verdict=verdict.as_dict(),
        message=message,
    )
    record_audit(
        action=AuditLog.Action.UPDATE,
        entity_type="ai_event",
        entity_id=event.id,
        request=request,
        meta={
            "proof_photo_check": outcome,
            "is_selfie": verdict.is_selfie,
            "missing": verdict.missing,
            "refused_before": refused_before,
        },
    )

    if outcome != ProofPhotoCheck.Outcome.REJECTED:
        return verdict

    send_push(event, message)
    raise SelfieRejected(message)


def check_accepted_photo(event_id: int) -> str:
    """
    Flag mode: check a proof photo that is already attached, and file it for the office if it
    fails. Runs after the upload has been answered, so the Mait never waits on the model.

    A failing photo becomes a ``FLAGGED`` ``ProofPhotoCheck`` pointing at the event's own proof
    photo (no copy), the Mait gets a Hindi reminder (not a refusal), and the event is re-scored
    so it lands in the review queue. Returns ``pass``/``flagged``/``unchecked``/``skipped``.
    Idempotent per photo: the same photo is never filed twice. Never raises.
    """
    try:
        if mode() != MODE_FLAG:
            return "skipped"
        from django.core.files.storage import default_storage

        from .models import AIEvent, ProofPhotoCheck

        event = AIEvent.objects.select_related("mait__user").filter(pk=event_id).first()
        if event is None or not event.ai_photo_url:
            return "skipped"
        if ProofPhotoCheck.objects.filter(event=event, photo_url=event.ai_photo_url).exists():
            return "skipped"
        with default_storage.open(_storage_name(event.ai_photo_url), "rb") as handle:
            raw = handle.read()
        verdict = check(raw)
        if verdict.status != "fail":
            return verdict.status

        ProofPhotoCheck.objects.create(
            event=event,
            mait_id=event.mait_id,
            photo_url=event.ai_photo_url,
            thumbnail_url=getattr(event, "ai_photo_thumbnail_url", "") or "",
            checksum=getattr(event, "ai_photo_checksum", "") or "",
            outcome=ProofPhotoCheck.Outcome.FLAGGED,
            is_selfie=verdict.is_selfie,
            missing=verdict.missing,
            verdict=verdict.as_dict(),
            message=reminder_message(verdict),
        )
        if getattr(settings, "PHOTO_GATE_NOTIFY_FLAGGED", True):
            send_push(
                event,
                reminder_message(verdict),
                title=REMINDER_TITLE_HI,
                kind="proof_photo_flagged",
            )
        # Re-score now that the check is on file, so the event shows as high risk for review.
        from .tasks import verify_ai_event_evidence

        verify_ai_event_evidence(event.pk)
        return "flagged"
    except Exception:
        logger.warning("photo gate: background check of event %s failed", event_id, exc_info=True)
        return "unchecked"


def assert_photo_not_refused(event) -> None:
    """
    Stop payment or completion of a capture whose photo was refused and never replaced.

    The installed app moves a non-member's capture on to payment even when its photo upload was
    refused; without this, an authorisation code would go to the farmer for an insemination with
    no accepted proof. The Mait sees the Hindi reason on the payment screen and goes back for a
    new photo.
    """
    from .models import AIEvent, ProofPhotoCheck

    if event.status != AIEvent.Status.STRAW_VERIFIED or event.ai_photo_url:
        return
    if ProofPhotoCheck.objects.filter(
        event=event, outcome=ProofPhotoCheck.Outcome.REJECTED
    ).exists():
        raise SelfieRejected(PENDING_PHOTO_HI)


def status(auto_pull: bool = True) -> dict:
    """
    The gate's live state for the admin screen: is it on, is Ollama up, is the model pulled.

    Asked of Ollama at most once a minute (cached), with a short timeout, so the dashboard never
    waits on it.
    """
    from django.core.cache import cache

    current = {"mode": mode(), "model": model_name(), "online": False, "model_ready": False}
    if current["mode"] == MODE_OFF:
        return current
    key = f"photo_gate:status:{base_url()}:{current['model']}"
    cached = cache.get(key)
    if cached is not None:
        return {**current, **cached, "download": cache.get(PULL_STATE)}
    probe = {"online": False, "model_ready": False}
    try:
        import requests

        response = requests.get(base_url().rstrip("/") + "/api/tags", timeout=(1.0, 2.0))
        response.raise_for_status()
        names = {m.get("name", "") for m in response.json().get("models", [])}
        wanted = current["model"]
        probe["online"] = True
        probe["model_ready"] = wanted in names or f"{wanted}:latest" in names
    except Exception:
        logger.info("photo gate: Ollama status probe failed", exc_info=True)
    cache.set(key, probe, 60)
    # Ollama is up but the model is not there: fetch it, in the background, by itself.
    if auto_pull and probe["online"] and not probe["model_ready"]:
        ensure_model()
    elif auto_pull and probe["model_ready"]:
        warm_model()
    return {**current, **probe, "download": cache.get(PULL_STATE)}


# --------------------------------------------------------------------------------------------
# The model installs itself
# --------------------------------------------------------------------------------------------
PULL_LOCK = "photo_gate:pull:lock"
PULL_STATE = "photo_gate:pull:state"
PULL_LOCK_S = 3 * 60 * 60


def _set_pull_state(**state) -> None:
    from django.core.cache import cache

    cache.set(PULL_STATE, state, PULL_LOCK_S)


def pull_model(progress=None) -> bool:
    """
    Download ``PHOTO_GATE_MODEL`` into Ollama, blocking until it is done. Returns success.

    Streams Ollama's progress (``/api/pull``) into the cache, so the admin card can show
    "Downloading the AI model… 42%", and to ``progress`` when given (the management command
    prints it). Never raises.
    """
    import requests

    model = model_name()
    _set_pull_state(status="downloading", model=model, percent=0)
    try:
        with requests.post(
            base_url().rstrip("/") + "/api/pull",
            json={"model": model, "stream": True},
            stream=True,
            # Fast to connect; generous between chunks (a slow office line).
            timeout=(5.0, 600.0),
        ) as response:
            response.raise_for_status()
            last = -1
            for line in response.iter_lines():
                if not line:
                    continue
                event = json.loads(line)
                if event.get("error"):
                    raise RuntimeError(event["error"])
                total = event.get("total") or 0
                done = event.get("completed") or 0
                percent = int(done * 100 / total) if total else last if last >= 0 else 0
                if percent != last:
                    last = percent
                    _set_pull_state(status="downloading", model=model, percent=percent)
                    if progress:
                        progress(event.get("status", ""), percent)
        _set_pull_state(status="done", model=model, percent=100)
        logger.info("photo gate: model %s downloaded", model)
        load_model()
        return True
    except Exception as exc:
        logger.warning("photo gate: could not download model %s", model, exc_info=True)
        _set_pull_state(status="failed", model=model, error=str(exc)[:200])
        return False
    finally:
        from django.core.cache import cache

        # The next status probe looks again rather than trusting a minute-old "missing".
        cache.delete(f"photo_gate:status:{base_url()}:{model}")


WARM_LOCK = "photo_gate:warm:lock"


def load_model(timeout: float = 300.0) -> bool:
    """
    Load the model into Ollama's memory now (an empty /api/generate does only that), so the
    first real photo does not wait for it. Blocking; returns success; never raises.
    """
    import requests

    try:
        response = requests.post(
            base_url().rstrip("/") + "/api/generate",
            json={"model": model_name(), "keep_alive": keep_alive()},
            timeout=(3.0, timeout),
        )
        response.raise_for_status()
        return True
    except Exception:
        logger.info("photo gate: could not preload the model", exc_info=True)
        return False


def warm_model() -> bool:
    """
    Preload the model in the background if Ollama does not have it in memory. Cheap to call
    often: at most one attempt per ten minutes, and a quick /api/ps look first.
    """
    if mode() == MODE_OFF:
        return False
    import threading

    from django.core.cache import cache

    if not cache.add(WARM_LOCK, 1, 600):
        return False

    def run():
        import requests

        try:
            loaded = requests.get(base_url().rstrip("/") + "/api/ps", timeout=(1.0, 3.0)).json()
            names = {m.get("name", "") for m in loaded.get("models", [])}
            if model_name() in names or f"{model_name()}:latest" in names:
                return
        except Exception:
            logger.info("photo gate: /api/ps failed", exc_info=True)
        load_model()

    threading.Thread(target=run, name="photo-gate-model-warm", daemon=True).start()
    return True


def ensure_model() -> bool:
    """
    Start downloading the vision model in the background, once. Returns whether one started.

    Called when Ollama answers but does not have the model (the admin card's status probe, or a
    photo check that got "model not found"). A cache lock keeps it to one download at a time
    across threads and processes. ``PHOTO_GATE_AUTO_PULL=0`` turns this off.
    """
    if mode() == MODE_OFF or not getattr(settings, "PHOTO_GATE_AUTO_PULL", True):
        return False
    import threading

    from django.core.cache import cache

    if not cache.add(PULL_LOCK, 1, PULL_LOCK_S):
        return False

    def run():
        try:
            pull_model()
        finally:
            cache.delete(PULL_LOCK)

    threading.Thread(target=run, name="photo-gate-model-pull", daemon=True).start()
    return True


# --------------------------------------------------------------------------------------------
# Retention: refused photos are evidence for a while, not forever
# --------------------------------------------------------------------------------------------
def _storage_name(url: str) -> str:
    """The storage name behind a stored URL (as ``storage.open_stored_image`` recovers it)."""
    media_url = getattr(settings, "MEDIA_URL", "") or ""
    name = url[len(media_url) :] if media_url and url.startswith(media_url) else url
    return name.lstrip("/")


def purge_expired(days: int | None = None) -> int:
    """
    Delete refused photos (file, thumbnail and row) older than ``PHOTO_GATE_RETENTION_DAYS``.

    A refused selfie is a picture of a person's face. It is kept only as long as it is useful
    as a record of the attempt — 180 days by default — and then removed. ``0`` keeps them all.
    Returns how many rows were removed.
    """
    from datetime import timedelta

    from django.core.files.storage import default_storage
    from django.utils import timezone

    from .models import ProofPhotoCheck

    days = int(getattr(settings, "PHOTO_GATE_RETENTION_DAYS", 180) if days is None else days)
    if days <= 0:
        return 0
    cutoff = timezone.now() - timedelta(days=days)
    # Flagged photos are left alone: the photo is the event's own proof photo, kept with the
    # event, and the row is the office's record of what it verified.
    expired = ProofPhotoCheck.objects.filter(created_at__lt=cutoff).exclude(
        outcome=ProofPhotoCheck.Outcome.FLAGGED
    )
    removed = 0
    for check_row in expired.iterator():
        for url in (check_row.photo_url, check_row.thumbnail_url):
            path = _storage_name(url) if url else ""
            if path:
                try:
                    default_storage.delete(path)
                except Exception:
                    logger.warning("photo gate: could not delete %s", path, exc_info=True)
        check_row.delete()
        removed += 1
    return removed


# --------------------------------------------------------------------------------------------
# The admin's "Check a photo": the same check, on demand, nothing stored
# --------------------------------------------------------------------------------------------
ADMIN_CHECK_MAX_BYTES = 10 * 1024 * 1024
ADMIN_CHECK_FORMATS = {"JPEG", "PNG", "WEBP"}


def admin_check(raw: bytes) -> dict:
    """
    Run the proof-photo check on a photo an admin supplies, and say plainly what happened.

    Unlike :func:`check` in the upload path, an unreachable model is *not* quietly treated as
    a pass here: the answer is ``unavailable``, so the screen never shows a verified photo the
    model never looked at. Nothing is stored. The model's name stays on the server.
    """
    import time

    if mode() == MODE_OFF:
        return {
            "status": "unavailable",
            "reason": "The AI photo check is turned off on the server.",
        }
    started = time.monotonic()
    try:
        data = classify(raw)
    except Exception as exc:
        logger.warning("photo gate: admin check could not run", exc_info=True)
        if _model_missing(exc):
            ensure_model()
            return {
                "status": "unavailable",
                "reason": "The AI model is not on the server yet; it is being downloaded now. "
                "Try again in a few minutes.",
                "elapsed_ms": int((time.monotonic() - started) * 1000),
            }
        return {
            "status": "unavailable",
            "reason": "The AI model on the server could not be reached or did not answer in time.",
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }
    verdict = Verdict(
        status="pass",
        is_selfie=bool(data.get("is_selfie")),
        present={
            "technician": bool(data.get("technician_visible")),
            "gloves": bool(data.get("gloves_visible")),
            "ai_gun": bool(data.get("ai_gun_visible")),
            "animal": bool(data.get("animal_visible")),
        },
        too_dark_or_blurry=bool(data.get("too_dark_or_blurry")),
        explanation=str(data.get("explanation") or "")[:500],
    )
    if verdict.is_selfie or verdict.missing:
        verdict.status = "fail"
    return {
        "status": verdict.status,
        "is_selfie": verdict.is_selfie,
        "present": verdict.present,
        "missing": verdict.missing,
        "too_dark_or_blurry": verdict.too_dark_or_blurry,
        "explanation": verdict.explanation,
        "message": hindi_message(verdict) if verdict.failed else "",
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }
