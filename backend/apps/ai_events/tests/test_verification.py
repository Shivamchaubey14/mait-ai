"""
Evidence verification — perceptual hashing, duplicate detection and risk scoring.

The hashing helpers are tested as pure functions (no DB); the risk orchestration is tested
against real rows; and one end-to-end test proves the capture endpoint wires it all together —
a photo PATCH leaves a fingerprint and a processed result behind, off the request's own path.
"""

from __future__ import annotations

import io
import math
import uuid

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.ai_events import verification
from apps.ai_events.bktree import BKTree
from apps.ai_events.models import (
    AIEvent,
    DuplicateMatch,
    EvidenceFingerprint,
    VerificationResult,
)
from apps.ai_events.verification import hamming_hex, reconcile_near_duplicates, run_verification
from apps.animals.models import Animal, AnimalType

pytestmark = pytest.mark.django_db

BASE = "/api/v1/ai-events"


# --- image helpers ---------------------------------------------------------------------------
def wavy(size=(64, 64), freq=7.0, phase=0.0) -> Image.Image:
    """
    A smooth 2-D wave. Its perceptual hash is well-distributed — unlike a flat or monotonic image,
    which hashes to all-zero and would make every comparison meaningless — and the low frequency
    survives JPEG re-encoding, so "the same picture, re-saved" really does stay near. ``phase`` and
    ``freq`` give deterministic, visibly different images.
    """
    img = Image.new("RGB", size)
    px = img.load()
    for y in range(size[1]):
        for x in range(size[0]):
            val = int(127 + 120 * math.sin(x / freq + phase) * math.cos(y / freq))
            px[x, y] = (val, (val + 60) % 256, 255 - val)
    return img


def wavy_jpeg(name="g.jpg", **kwargs) -> SimpleUploadedFile:
    buf = io.BytesIO()
    wavy(**kwargs).save(buf, format="JPEG", quality=85)
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/jpeg")


def auth(user):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")
    return client


# --- row helpers -----------------------------------------------------------------------------
def make_event(
    mait,
    mpp,
    member,
    animal,
    *,
    sha256="",
    ahash="",
    dhash="",
    photo_source=AIEvent.PhotoSource.CAMERA,
    gps=True,
    gps_source=AIEvent.GpsSource.DEVICE,
):
    """A photo_captured event with a fingerprint, built directly for the risk tests."""
    event = AIEvent.objects.create(
        client_uuid=uuid.uuid4(),
        mait=mait,
        mpp=mpp,
        owner_type=AIEvent.OwnerType.MEMBER,
        member=member,
        animal=animal,
        status=AIEvent.Status.PHOTO_CAPTURED,
        photo_source=photo_source,
        ai_photo_url="ai-photos/x.jpg",
        ai_photo_checksum=sha256,
        gps_lat="28.3670000" if gps else None,
        gps_lng="79.4304000" if gps else None,
        gps_source=gps_source,
    )
    EvidenceFingerprint.objects.create(event=event, sha256=sha256, ahash=ahash, dhash=dhash)
    return event


@pytest.fixture
def second_animal(member):
    """Another animal for the same member — for the reuse-across-animals case."""
    return Animal.objects.create(
        owner_type=Animal.OwnerType.MEMBER,
        member=member,
        animal_type=AnimalType.COW,
        breed="GIR",
    )


# --- hashing ---------------------------------------------------------------------------------
class TestHashing:
    def test_hashes_are_deterministic_and_sized(self):
        a1, d1 = verification.perceptual_hashes(wavy(phase=0.3))
        a2, d2 = verification.perceptual_hashes(wavy(phase=0.3))
        assert (a1, d1) == (a2, d2)
        assert len(d1) == 16 and len(a1) == 16  # 64 bits → 16 hex chars
        assert d1 != "0" * 16  # a real image, not the degenerate all-zero hash

    def test_the_same_picture_hashes_identically(self):
        _, d1 = verification.perceptual_hashes(wavy(phase=0.7))
        _, d2 = verification.perceptual_hashes(wavy(phase=0.7))
        assert verification.hamming_hex(d1, d2) == 0

    def test_a_resave_stays_within_the_near_threshold(self):
        """Encoding the same picture as JPEG should not push it past the near-duplicate bar."""
        original = wavy()
        buf = io.BytesIO()
        original.save(buf, format="JPEG", quality=70)
        buf.seek(0)
        resaved = Image.open(buf)

        _, d_orig = verification.perceptual_hashes(original)
        _, d_resaved = verification.perceptual_hashes(resaved)
        distance = verification.hamming_hex(d_orig, d_resaved)
        assert 0 <= distance <= verification.NEAR_DUPLICATE_MAX_DISTANCE

    def test_different_pictures_are_far_apart(self):
        _, d1 = verification.perceptual_hashes(wavy(freq=7.0))
        _, d2 = verification.perceptual_hashes(wavy(freq=2.3))
        assert verification.hamming_hex(d1, d2) > verification.NEAR_DUPLICATE_MAX_DISTANCE

    def test_hamming_rejects_incomparable_hashes(self):
        assert verification.hamming_hex("", "abc") == -1
        assert verification.hamming_hex("ff", "ffff") == -1


# --- risk orchestration ----------------------------------------------------------------------
class TestRunVerification:
    def test_a_clean_live_capture_is_low_risk(self, mait, mpp, member, animal):
        event = make_event(mait, mpp, member, animal, sha256="a" * 64, dhash="0123456789abcdef")
        result = run_verification(event.id)

        assert result.status == VerificationResult.Status.PROCESSED
        assert result.risk_level == VerificationResult.Risk.LOW
        assert not DuplicateMatch.objects.filter(event=event).exists()
        # Honest about the checks this build does not run.
        assert result.checks["object_detection"]["status"] == "not_run"

    def test_the_same_file_on_a_different_animal_is_critical(
        self, mait, mpp, member, animal, second_animal
    ):
        sha = "b" * 64
        make_event(mait, mpp, member, animal, sha256=sha, dhash="ffff0000ffff0000")
        suspect = make_event(
            mait, mpp, member, second_animal, sha256=sha, dhash="ffff0000ffff0000"
        )

        result = run_verification(suspect.id)
        assert result.risk_level == VerificationResult.Risk.CRITICAL
        match = DuplicateMatch.objects.get(event=suspect)
        assert match.kind == DuplicateMatch.Kind.EXACT and match.distance == 0

    def test_the_same_file_on_the_same_animal_is_high_not_critical(
        self, mait, mpp, member, animal
    ):
        sha = "c" * 64
        make_event(mait, mpp, member, animal, sha256=sha, dhash="aaaabbbbccccdddd")
        suspect = make_event(mait, mpp, member, animal, sha256=sha, dhash="aaaabbbbccccdddd")

        result = run_verification(suspect.id)
        assert result.risk_level == VerificationResult.Risk.HIGH

    def test_the_instant_path_does_not_flag_a_near_duplicate(self, mait, mpp, member, animal):
        """Near-duplicate detection belongs to the sweep, not the per-capture path — so the instant
        verdict on a near (but not exact) duplicate is still low until the sweep runs."""
        make_event(mait, mpp, member, animal, sha256="d" * 64, dhash="ffffffffffffffff")
        suspect = make_event(mait, mpp, member, animal, sha256="e" * 64, dhash="fffffffffffffffe")

        result = run_verification(suspect.id)
        assert result.risk_level == VerificationResult.Risk.LOW
        assert not DuplicateMatch.objects.filter(event=suspect).exists()

    def test_a_gallery_photo_raises_the_band(self, mait, mpp, member, animal):
        event = make_event(
            mait,
            mpp,
            member,
            animal,
            sha256="f" * 64,
            dhash="1111222233334444",
            photo_source=AIEvent.PhotoSource.GALLERY,
        )
        result = run_verification(event.id)
        assert result.risk_level == VerificationResult.Risk.MEDIUM
        assert any("gallery" in r.lower() for r in result.reasons)

    def test_a_rerun_does_not_pile_up_findings(
        self, mait, mpp, member, animal, second_animal
    ):
        sha = "1" * 64
        make_event(mait, mpp, member, animal, sha256=sha, dhash="0f0f0f0f0f0f0f0f")
        suspect = make_event(
            mait, mpp, member, second_animal, sha256=sha, dhash="0f0f0f0f0f0f0f0f"
        )

        run_verification(suspect.id)
        run_verification(suspect.id)

        assert VerificationResult.objects.filter(event=suspect).count() == 1
        assert DuplicateMatch.objects.filter(event=suspect).count() == 1


# --- BK-tree ---------------------------------------------------------------------------------
class TestBKTree:
    def test_finds_only_values_within_radius(self):
        tree = BKTree(hamming_hex)
        tree.add("ffffffffffffffff", 1)
        tree.add("fffffffffffffffe", 2)  # 1 bit from #1
        tree.add("0000000000000000", 3)  # 64 bits from #1
        found = {payload for _, payload in tree.query("ffffffffffffffff", 2)}
        assert found == {1, 2}

    def test_keeps_several_records_on_one_identical_value(self):
        tree = BKTree(hamming_hex)
        tree.add("abcdabcdabcdabcd", 1)
        tree.add("abcdabcdabcdabcd", 2)
        found = {payload for _, payload in tree.query("abcdabcdabcdabcd", 0)}
        assert found == {1, 2}


# --- near-duplicate reconciliation sweep -----------------------------------------------------
class TestReconcileSweep:
    def test_a_near_duplicate_across_animals_is_critical(
        self, mait, mpp, member, animal, second_animal
    ):
        make_event(mait, mpp, member, animal, sha256="a" * 64, dhash="ffffffffffffffff")
        suspect = make_event(
            mait, mpp, member, second_animal, sha256="b" * 64, dhash="fffffffffffffffe"
        )
        run_verification(suspect.id)  # instant verdict: still low
        reconcile_near_duplicates()

        result = VerificationResult.objects.get(event=suspect)
        assert result.risk_level == VerificationResult.Risk.CRITICAL
        assert DuplicateMatch.objects.filter(
            event=suspect, kind=DuplicateMatch.Kind.NEAR, distance=1
        ).exists()

    def test_a_near_duplicate_on_the_same_animal_is_medium(self, mait, mpp, member, animal):
        make_event(mait, mpp, member, animal, sha256="1" * 64, dhash="ffffffffffffffff")
        suspect = make_event(mait, mpp, member, animal, sha256="2" * 64, dhash="fffffffffffffffe")
        reconcile_near_duplicates()

        result = VerificationResult.objects.get(event=suspect)
        assert result.risk_level == VerificationResult.Risk.MEDIUM

    def test_a_vanished_match_drops_the_flag_on_the_next_sweep(self, mait, mpp, member, animal):
        other = make_event(mait, mpp, member, animal, sha256="3" * 64, dhash="ffffffffffffffff")
        suspect = make_event(mait, mpp, member, animal, sha256="4" * 64, dhash="fffffffffffffffe")
        reconcile_near_duplicates()
        before = VerificationResult.objects.get(event=suspect)
        assert before.risk_level == VerificationResult.Risk.MEDIUM

        other.delete()  # its fingerprint cascades away, so suspect has no neighbour left
        reconcile_near_duplicates()

        result = VerificationResult.objects.get(event=suspect)
        assert result.risk_level == VerificationResult.Risk.LOW
        assert not DuplicateMatch.objects.filter(
            event=suspect, kind=DuplicateMatch.Kind.NEAR
        ).exists()


# --- end-to-end wiring -----------------------------------------------------------------------
class TestCaptureWiresVerification:
    def test_a_photo_capture_leaves_a_fingerprint_and_a_processed_result(
        self, mait, mpp, member, animal, stocked_mait
    ):
        client = auth(mait.user)
        straw = stocked_mait(1)[0]
        event = client.post(
            f"{BASE}/",
            {
                "client_uuid": str(uuid.uuid4()),
                "mpp_code": mpp.mpp_code,
                "member_code": member.member_code,
                "animal_id": animal.id,
                "straw_unique_no": straw.unique_straw_no,
            },
            format="json",
        ).json()

        response = client.patch(
            f"{BASE}/{event['id']}/photo/",
            {"photo": wavy_jpeg(), "gps_lat": "28.3670000", "gps_lng": "79.4304000"},
            format="multipart",
        )
        assert response.status_code == 200, response.json()

        fingerprint = EvidenceFingerprint.objects.get(event_id=event["id"])
        assert fingerprint.sha256 and fingerprint.dhash  # a live JPEG fingerprints cleanly

        result = VerificationResult.objects.get(event_id=event["id"])
        assert result.status == VerificationResult.Status.PROCESSED
        assert result.risk_level == VerificationResult.Risk.LOW
