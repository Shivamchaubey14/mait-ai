"""
Lighting analysis and night-aware object detection.

The one rule that must not slip: AI is done in the evening and at night, so a dark photo is normal.
A subject the detector cannot confirm *in the dark* is inconclusive, never missing — darkness adds
no risk. Only a well-lit frame that plainly lacks a person or the animal earns a signal. The learned
model itself is not here, so detection is exercised with an injected fake detector; the brightness
measure and the scoring are what these tests pin down.
"""

from __future__ import annotations

import uuid

import pytest
from PIL import Image

from apps.ai_events import detection, verification
from apps.ai_events.models import AIEvent, EvidenceFingerprint, VerificationResult

pytestmark = pytest.mark.django_db


def solid(level: int, size=(32, 32)) -> Image.Image:
    """A flat grey image at a known brightness — for the luma/low-light tests."""
    return Image.new("RGB", size, (level, level, level))


def fake_detector(person: float, animal: float):
    """A detector stand-in returning fixed confidences — tests the plumbing with no weights."""
    return lambda image: {"person": person, "animal": animal}


# --- lighting ---------------------------------------------------------------------------------
class TestLighting:
    def test_mean_luma_tracks_brightness(self):
        assert detection.mean_luma(solid(0)) <= 2
        assert detection.mean_luma(solid(255)) >= 253

    def test_dark_frame_is_flagged_low_light(self):
        out = detection.analyse(solid(20), detector=None)
        assert out["low_light"] is True
        assert out["status"] == "unavailable"  # no detector configured

    def test_bright_frame_is_not_low_light(self):
        out = detection.analyse(solid(200), detector=None)
        assert out["low_light"] is False


# --- detector plumbing ------------------------------------------------------------------------
class TestAnalyse:
    def test_detector_confidences_become_detected_flags(self):
        out = detection.analyse(solid(200), detector=fake_detector(person=0.9, animal=0.1))
        assert out["status"] == "ok"
        assert out["person"]["detected"] is True
        assert out["animal"]["detected"] is False
        # AI-gun / gloves are honestly marked not run — no model for them.
        assert out["ai_gun"]["status"] == "not_run"

    def test_a_failing_detector_is_recorded_as_error_not_a_crash(self):
        def boom(image):
            raise RuntimeError("model blew up")

        out = detection.analyse(solid(200), detector=boom)
        assert out["status"] == "error"


# --- night-aware scoring (the core rule) ------------------------------------------------------
class TestDetectionSignal:
    def test_not_run_adds_no_risk(self):
        check, score, reasons = verification._detection_signal({"status": "unavailable"})
        assert check["status"] == "not_run"
        assert score == 0 and reasons == []

    def test_both_present_is_clean(self):
        det = {
            "status": "ok",
            "low_light": False,
            "person": {"detected": True, "confidence": 0.9},
            "animal": {"detected": True, "confidence": 0.8},
        }
        check, score, reasons = verification._detection_signal(det)
        assert score == 0 and reasons == []

    def test_dark_photo_missing_subject_is_inconclusive_not_missing(self):
        det = {
            "status": "ok",
            "low_light": True,
            "person": {"detected": False, "confidence": 0.1},
            "animal": {"detected": False, "confidence": 0.1},
        }
        check, score, reasons = verification._detection_signal(det)
        assert score == 0  # night AI is routine — darkness proves nothing
        assert reasons == []
        assert check["quality"] == "inconclusive_low_light"

    def test_well_lit_photo_missing_both_adds_a_signal(self):
        det = {
            "status": "ok",
            "low_light": False,
            "person": {"detected": False, "confidence": 0.05},
            "animal": {"detected": False, "confidence": 0.05},
        }
        check, score, reasons = verification._detection_signal(det)
        assert score == 15 and len(reasons) == 1

    def test_well_lit_photo_missing_only_the_animal(self):
        det = {
            "status": "ok",
            "low_light": False,
            "person": {"detected": True, "confidence": 0.9},
            "animal": {"detected": False, "confidence": 0.05},
        }
        check, score, reasons = verification._detection_signal(det)
        assert score == 10 and "animal" in reasons[0]


# --- end to end through score_event -----------------------------------------------------------
class TestScoreEventFoldsDetection:
    def _event(self, mait, mpp, member, animal):
        event = AIEvent.objects.create(
            client_uuid=uuid.uuid4(),
            mait=mait,
            mpp=mpp,
            owner_type=AIEvent.OwnerType.MEMBER,
            member=member,
            animal=animal,
            status=AIEvent.Status.PHOTO_CAPTURED,
            photo_source=AIEvent.PhotoSource.CAMERA,
            ai_photo_url="ai-photos/x.jpg",
            gps_lat="28.3",
            gps_lng="79.4",
            gps_source=AIEvent.GpsSource.DEVICE,
        )
        EvidenceFingerprint.objects.create(event=event, sha256="", ahash="", dhash="")
        return event

    def test_well_lit_missing_subject_raises_the_band_and_persists_detection(
        self, mait, mpp, member, animal
    ):
        event = self._event(mait, mpp, member, animal)
        det = {
            "status": "ok",
            "brightness": 180,
            "low_light": False,
            "person": {"detected": False, "confidence": 0.02},
            "animal": {"detected": False, "confidence": 0.02},
        }
        result = verification.score_event(event, detection=det)
        assert result.risk_score >= 15
        assert result.checks["object_detection"]["status"] == "run"
        # Detection persisted, and a later cheap re-score (no detection passed) keeps reading it.
        result.refresh_from_db()
        assert result.detection["brightness"] == 180
        again = verification.score_event(event)  # sweep-style re-score, no inference
        assert again.checks["object_detection"]["status"] == "run"

    def test_dark_capture_adds_no_detection_risk(self, mait, mpp, member, animal):
        event = self._event(mait, mpp, member, animal)
        det = {
            "status": "ok",
            "brightness": 18,
            "low_light": True,
            "person": {"detected": False, "confidence": 0.1},
            "animal": {"detected": False, "confidence": 0.1},
        }
        result = verification.score_event(event, detection=det)
        # Only the baseline signals (none here: live camera, device GPS) — detection added nothing.
        assert result.risk_score == 0
        assert result.risk_level == VerificationResult.Risk.LOW
