"""
Object detection and image-quality analysis for a proof photo.

Two things live here, and only the first always runs:

* **Lighting analysis (always on, pure Pillow).** AI in the field is done in the evening and often
  well into the night, so a dark frame is the *normal* case, not a suspicious one. This measures the
  photo's brightness so the scorer can tell "too dark to judge" apart from "well-lit and wrong".
  Darkness is never, on its own, evidence of anything — it only changes a *non-detection* from
  "missing" into "inconclusive".

* **Object detection (optional, off by default).** When — and only when — ``onnxruntime`` is
  installed and ``settings.AI_DETECTION_MODEL_PATH`` points at a model, a detector is loaded and
  asked for the confidence that a *person* and an *animal* (cow/buffalo) are present. Without both,
  this reports ``unavailable`` and the pipeline records the check as ``not_run`` — honestly, rather
  than pretending a check happened.

What is deliberately **not** attempted: AI-gun and glove detection. A general COCO model has no such
classes, and a bespoke model for them needs labelled field data this build does not have. They are
recorded as ``not_run`` rather than guessed.

The learned-model adapter (``_OnnxYoloDetector``) is a reference: it must be validated on site with
real weights before its output is trusted, which is why it ships disabled. Everything around it —
the lighting measure, the detector contract, and how a result folds into risk — is exercised by the
tests with an injected fake detector, so the pipeline is proven even though the weights are absent.

Nothing in this module runs on the field user's critical path: it is called from the background
verification task, and any failure degrades to ``unavailable``, never to a blocked capture.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from django.conf import settings

if TYPE_CHECKING:  # pragma: no cover
    from PIL.Image import Image as PILImage

logger = logging.getLogger(__name__)

# A frame whose mean luma (0–255) is below this is "low light". Evening and night captures land
# here routinely; it is the threshold below which a *failure* to detect a person or animal is
# treated as the camera not seeing rather than the subject not being there.
DARK_LUMA_MAX = 60

# A detector's confidence must reach this for the object to count as "detected". Below it the object
# is "not detected", which — in good light — is a mild signal, and in low light is inconclusive.
MIN_CONFIDENCE = 0.45

# A detector is any callable image -> {"person": float, "animal": float}, confidences in [0, 1].
Detector = Callable[["PILImage"], dict]

_detector_cache: Detector | None = None
_detector_loaded = False


def mean_luma(image: PILImage) -> int:
    """Average brightness of the image, 0 (black) – 255 (white). Cheap: a 16×16 greyscale mean."""
    small = image.convert("L").resize((16, 16))
    pixels = list(small.tobytes())
    return round(sum(pixels) / len(pixels)) if pixels else 0


def get_detector() -> Detector | None:
    """
    The configured detector, or ``None`` when object detection is not enabled here.

    Loaded once and cached. Returns ``None`` — never raises — when ``onnxruntime`` is not installed
    or ``AI_DETECTION_MODEL_PATH`` is unset or missing, so the caller treats detection as simply
    unavailable on this deployment.
    """
    global _detector_cache, _detector_loaded
    if _detector_loaded:
        return _detector_cache

    _detector_loaded = True
    model_path = getattr(settings, "AI_DETECTION_MODEL_PATH", "") or ""
    if not model_path:
        _detector_cache = None
        return None
    try:
        _detector_cache = _OnnxYoloDetector(model_path)
        logger.info("AI object-detection model loaded from %s", model_path)
    except Exception:
        # A missing file, no onnxruntime, a model that will not load: detection stays off and the
        # rest of verification is unaffected.
        logger.warning(
            "AI object-detection model could not be loaded; detection disabled", exc_info=True
        )
        _detector_cache = None
    return _detector_cache


def reset_detector_cache() -> None:
    """Forget the cached detector. For tests that swap ``AI_DETECTION_MODEL_PATH``."""
    global _detector_cache, _detector_loaded
    _detector_cache = None
    _detector_loaded = False


def analyse(image: PILImage, detector: Detector | None = None) -> dict:
    """
    Describe one proof photo's lighting and, if a detector is available, its person/animal content.

    Always returns a dict carrying ``brightness`` and ``low_light``. ``status`` is:

    * ``unavailable`` — no detector configured; only the lighting is known.
    * ``error``       — a detector was asked but failed; treated like unavailable downstream.
    * ``ok``          — detection ran; ``person`` and ``animal`` each carry ``detected`` + score.

    ``detector`` is injectable so tests (and a future alternative model) need not touch settings.
    """
    brightness = mean_luma(image)
    low_light = brightness < DARK_LUMA_MAX
    base = {"brightness": brightness, "low_light": low_light}

    det = detector if detector is not None else get_detector()
    if det is None:
        return {
            **base,
            "status": "unavailable",
            "note": "Object detection is not enabled on this deployment.",
        }

    try:
        raw = det(image) or {}
        person = float(raw.get("person", 0.0))
        animal = float(raw.get("animal", 0.0))
    except Exception:
        logger.warning("Object detection failed on an image; recorded as error", exc_info=True)
        return {**base, "status": "error", "note": "The detector raised while reading the photo."}

    return {
        **base,
        "status": "ok",
        "person": {"detected": person >= MIN_CONFIDENCE, "confidence": round(person, 3)},
        "animal": {"detected": animal >= MIN_CONFIDENCE, "confidence": round(animal, 3)},
        # Not attempted by a general model — said plainly rather than left to look missing.
        "ai_gun": {"status": "not_run", "note": "No model for AI-gun detection in this build."},
        "gloves": {"status": "not_run", "note": "No model for glove detection in this build."},
    }


class _OnnxYoloDetector:
    """
    Reference person/animal detector over a YOLO-family ONNX model on CPU (``onnxruntime``).

    **Unvalidated in this build.** It is written to the common Ultralytics YOLOv8 export contract —
    a single output ``(1, 84, N)`` of ``[cx, cy, w, h, <80 class scores>]`` over COCO, from which it
    takes the best score for ``person`` (class 0) and for the cattle classes ``cow`` (19). It ships
    disabled: drop a model at ``AI_DETECTION_MODEL_PATH``, install ``onnxruntime``, and confirm the
    output layout matches before trusting a figure. If the layout differs, this returns zero
    confidences rather than wrong ones — a false "not detected" in good light costs a reviewer a
    glance, a false "detected" would hide a bad capture.

    Buffalo is not a COCO class; a cow-class hit stands in for "a bovine is present" until a model
    trained on buffalo is available. That limitation is recorded, not hidden.
    """

    # COCO indices this cares about. "cow" is the nearest bovine class a stock model offers.
    PERSON_CLASS = 0
    ANIMAL_CLASSES = (19,)  # cow
    INPUT_EDGE = 640

    def __init__(self, model_path: str):
        import onnxruntime  # imported here so the dependency is optional

        self._session = onnxruntime.InferenceSession(
            model_path, providers=["CPUExecutionProvider"]
        )
        self._input_name = self._session.get_inputs()[0].name

    def __call__(self, image: PILImage) -> dict:
        import numpy as np

        resized = image.convert("RGB").resize((self.INPUT_EDGE, self.INPUT_EDGE))
        tensor = np.asarray(resized, dtype=np.float32) / 255.0
        tensor = tensor.transpose(2, 0, 1)[np.newaxis, ...]  # NCHW

        outputs = self._session.run(None, {self._input_name: tensor})
        preds = outputs[0]
        # Expected (1, 84, N) → (N, 84). Anything else: refuse to guess, return zeros.
        if preds.ndim != 3 or preds.shape[1] < 84:
            return {"person": 0.0, "animal": 0.0}
        preds = preds[0].transpose(1, 0)
        class_scores = preds[:, 4:84]

        person = float(class_scores[:, self.PERSON_CLASS].max()) if class_scores.size else 0.0
        animal = (
            float(class_scores[:, list(self.ANIMAL_CLASSES)].max())
            if class_scores.size
            else 0.0
        )
        return {"person": person, "animal": animal}
