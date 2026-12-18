"""
The selfie gate ("सेल्फ़ी न लें") on the proof photo (``apps.ai_events.photo_gate``).

The vision model is never called here: ``photo_gate.classify`` is replaced with a fake that
returns the verdict each test needs (the Ollama call itself is tested with a faked HTTP
response), and the push sender with a recorder. What is under test is
everything the server does with a verdict: refusing with the Hindi message, never attaching a
refused photo, keeping it for the *Selfie taken* list, the safety valves that keep a real
insemination from being stranded, and the payment guard for the installed app's non-member path.
"""

from __future__ import annotations

import base64
import io
import json
import uuid
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import PortalSection, Role
from apps.ai_events import photo_gate
from apps.ai_events.models import AIEvent, ProofPhotoCheck, VerificationResult
from apps.animals.models import AnimalType, BreedConfig

pytestmark = pytest.mark.django_db

API = "/api/v1"

SELFIE = {
    "is_selfie": True,
    "technician_visible": True,
    "gloves_visible": False,
    "ai_gun_visible": False,
    "animal_visible": False,
    "too_dark_or_blurry": False,
    "explanation": "A close-up of a man's face.",
}
GOOD = {
    "is_selfie": False,
    "technician_visible": True,
    "gloves_visible": True,
    "ai_gun_visible": True,
    "animal_visible": True,
    "too_dark_or_blurry": False,
    "explanation": "A gloved technician inseminating a cow.",
}
NO_GUN = {**GOOD, "ai_gun_visible": False, "explanation": "Gloved hand at a cow, no gun seen."}


def auth(user) -> APIClient:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")
    return client


def a_photo(name="proof.jpg"):
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), (120, 90, 60)).save(buffer, format="JPEG")
    buffer.seek(0)
    buffer.name = name
    return buffer


@pytest.fixture(autouse=True)
def media_in_tmp(settings, tmp_path):
    """Refused photos are written to a throwaway folder, never the real media root."""
    settings.MEDIA_ROOT = str(tmp_path)


@pytest.fixture
def gate(settings, monkeypatch):
    """Turn the gate on with a fake model. Set ``gate.verdict`` (or ``gate.error``) per test."""
    settings.PHOTO_GATE_MODE = "block"
    settings.PHOTO_GATE_MAX_REJECTIONS = 3

    class Fake:
        verdict = SELFIE
        error: Exception | None = None
        calls = 0
        pushes: list = []

    fake = Fake()
    fake.pushes = []

    def classify(raw):
        fake.calls += 1
        if fake.error:
            raise fake.error
        return dict(fake.verdict)

    monkeypatch.setattr(photo_gate, "classify", classify)
    monkeypatch.setattr(
        photo_gate, "send_push", lambda event, msg, **kw: fake.pushes.append((msg, kw))
    )
    return fake


@pytest.fixture
def priced_gir(db):
    return BreedConfig.objects.create(
        animal_type=AnimalType.COW,
        code="GIR",
        name="Gir",
        rate=Decimal("100.00"),
        non_member_rate=Decimal("150.00"),
        is_active=True,
    )


@pytest.fixture
def event(db, mait, mpp, member, animal, stocked_mait):
    straw = stocked_mait(1)[0]
    return AIEvent.objects.create(
        client_uuid=uuid.uuid4(),
        mait=mait,
        mpp=mpp,
        owner_type=AIEvent.OwnerType.MEMBER,
        member=member,
        animal=animal,
        semen_batch=straw,
        straw_unique_no=straw.unique_straw_no,
        status=AIEvent.Status.STRAW_VERIFIED,
    )


@pytest.fixture
def mait_client(mait):
    return auth(mait.user)


def upload(client, event):
    return client.patch(
        f"{API}/ai-events/{event.id}/photo/",
        {"photo": a_photo(), "gps_lat": "26.8467", "gps_lng": "80.9462"},
        format="multipart",
    )


def finalize(client, event):
    return client.post(
        f"{API}/ai-events/{event.id}/finalize/",
        {"photo": a_photo(), "gps_lat": "26.8467", "gps_lng": "80.9462"},
        format="multipart",
        HTTP_IDEMPOTENCY_KEY=str(event.client_uuid),
    )


class TestASelfieIsRefused:
    def test_the_upload_is_refused_in_hindi_and_nothing_is_attached(self, gate, mait_client, event):
        response = upload(mait_client, event)

        assert response.status_code == 400, response.content
        detail = response.json()["detail"]
        assert detail.startswith("सेल्फ़ी न लें")
        assert "दस्ताने पहने हाथ" in detail and "AI गन" in detail and "पशु" in detail
        event.refresh_from_db()
        assert event.status == AIEvent.Status.STRAW_VERIFIED
        assert event.ai_photo_url == ""

    def test_the_refused_photo_is_kept_for_the_selfie_list(self, gate, mait_client, event):
        upload(mait_client, event)

        check = ProofPhotoCheck.objects.get(event=event)
        assert check.outcome == ProofPhotoCheck.Outcome.REJECTED
        assert check.is_selfie is True
        assert check.mait_id == event.mait_id
        assert check.missing == ["gloves", "ai_gun", "animal"]
        assert check.photo_url and "ai-photos/rejected" in check.photo_url
        assert check.message.startswith("सेल्फ़ी न लें")

    def test_the_mait_gets_a_hindi_push(self, gate, mait_client, event):
        upload(mait_client, event)
        assert len(gate.pushes) == 1
        assert gate.pushes[0][0].startswith("सेल्फ़ी न लें")

    def test_a_frame_missing_only_the_gun_names_the_gun(self, gate, mait_client, event):
        gate.verdict = NO_GUN
        response = upload(mait_client, event)

        assert response.status_code == 400
        assert "इस फ़ोटो में नहीं दिखा: AI गन।" in response.json()["detail"]

    def test_the_queued_member_close_is_refused_and_nothing_moves(
        self, gate, mait_client, event, priced_gir, mait
    ):
        from apps.inventory.services import available_straw_count

        response = finalize(mait_client, event)

        assert response.status_code == 400
        assert response.json()["detail"].startswith("सेल्फ़ी न लें")
        event.refresh_from_db()
        assert event.status == AIEvent.Status.STRAW_VERIFIED
        assert available_straw_count(mait) == 1, "no straw is spent on a refused close"

    def test_a_retake_with_the_same_idempotency_key_goes_through(
        self, gate, mait_client, event, priced_gir
    ):
        """A refusal is never pinned to the key: the Mait's next photo must be judged afresh."""
        assert finalize(mait_client, event).status_code == 400

        gate.verdict = GOOD
        response = finalize(mait_client, event)

        assert response.status_code == 200, response.content
        assert response.json()["status"] == "completed"


class TestAGoodPhotoPasses:
    def test_all_four_in_frame_is_attached_and_leaves_no_row(self, gate, mait_client, event):
        gate.verdict = GOOD
        response = upload(mait_client, event)

        assert response.status_code == 200, response.content
        event.refresh_from_db()
        assert event.status == AIEvent.Status.PHOTO_CAPTURED
        assert event.ai_photo_url
        assert not ProofPhotoCheck.objects.exists()
        assert gate.pushes == []


class TestTheSafetyValves:
    def test_mode_off_never_asks_the_model(self, gate, settings, mait_client, event):
        settings.PHOTO_GATE_MODE = "off"
        assert upload(mait_client, event).status_code == 200
        assert gate.calls == 0

    def test_a_model_outage_accepts_the_photo(self, gate, mait_client, event):
        gate.error = TimeoutError("api down")
        response = upload(mait_client, event)

        assert response.status_code == 200
        assert not ProofPhotoCheck.objects.exists()

    def test_flag_mode_records_but_does_not_refuse(self, gate, settings, mait_client, event):
        settings.PHOTO_GATE_MODE = "flag"
        response = upload(mait_client, event)

        assert response.status_code == 200
        event.refresh_from_db()
        assert event.ai_photo_url, "the photo is attached: the AI goes ahead"
        check = ProofPhotoCheck.objects.get()
        assert check.outcome == ProofPhotoCheck.Outcome.FLAGGED
        # No copy: the flagged row points at the event's own proof photo.
        assert check.photo_url == event.ai_photo_url
        # A reminder, not a refusal.
        ((message, kw),) = gate.pushes
        assert "सेल्फ़ी न लें" in message and "ऑफ़िस" in message
        assert kw["kind"] == "proof_photo_flagged"

    def test_after_the_refusal_limit_the_next_photo_is_accepted_and_marked(
        self, gate, mait_client, event
    ):
        for _ in range(3):
            assert upload(mait_client, event).status_code == 400

        response = upload(mait_client, event)

        assert response.status_code == 200, response.content
        outcomes = list(
            ProofPhotoCheck.objects.filter(event=event)
            .order_by("id")
            .values_list("outcome", flat=True)
        )
        assert outcomes == ["rejected"] * 3 + ["accepted_after_limit"]

    def test_an_accepted_failing_photo_is_high_risk_for_review(
        self, gate, settings, mait_client, event
    ):
        from apps.ai_events.verification import score_event

        settings.PHOTO_GATE_MAX_REJECTIONS = 1
        assert upload(mait_client, event).status_code == 400
        assert upload(mait_client, event).status_code == 200

        event.refresh_from_db()
        result = score_event(event)
        assert result.risk_level in ("high", "critical")
        assert result.checks["photo_gate"] == {"refused": 1, "accepted_failing": True}
        assert any("selfie check" in reason for reason in result.reasons)


class TestThePaymentGuard:
    def test_no_payment_on_a_capture_whose_photo_was_refused(
        self, gate, mait_client, event, priced_gir
    ):
        """The installed app goes on to payment after a refused photo; the server stops it."""
        upload(mait_client, event)

        response = mait_client.post(
            f"{API}/payments/{event.id}/initiate/", {"mode": "COD"}, format="json"
        )

        assert response.status_code == 400
        assert response.json()["detail"].startswith("सेल्फ़ी न लें")

    def test_no_completion_either(self, gate, mait_client, event):
        upload(mait_client, event)

        response = mait_client.post(
            f"{API}/ai-events/{event.id}/complete/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        )

        assert response.status_code == 400
        assert response.json()["detail"].startswith("सेल्फ़ी न लें")


class TestTheSelfieTakenSection:
    @pytest.fixture
    def reviewer_client(self):
        reviewer = get_user_model().objects.create_user(
            username="fraud-desk",
            password="pw-for-tests-only",
            full_name="Fraud Desk",
            role=Role.ADMIN,
            portal_sections=[PortalSection.VERIFICATION],
        )
        return auth(reviewer)

    def test_the_list_shows_who_where_and_what_was_missing(
        self, gate, mait_client, event, reviewer_client, mait
    ):
        upload(mait_client, event)
        gate.verdict = NO_GUN
        upload(mait_client, event)

        body = reviewer_client.get(f"{API}/admin/ai-verification/selfies/").json()

        assert body["count"] == 2
        newest = body["results"][0]
        assert newest["mait_name"] == mait.name
        assert newest["missing"] == ["ai_gun"]
        assert newest["outcome"] == "rejected"
        assert newest["thumbnail_url"] or newest["photo_url"]
        assert newest["has_evidence"] is False

    def test_the_list_filters_by_outcome_and_search(
        self, gate, mait_client, event, reviewer_client, mait
    ):
        upload(mait_client, event)
        url = f"{API}/admin/ai-verification/selfies/"

        assert reviewer_client.get(f"{url}?outcome=flagged").json()["count"] == 0
        assert reviewer_client.get(f"{url}?outcome=rejected").json()["count"] == 1
        assert reviewer_client.get(f"{url}?search={mait.name[:4]}").json()["count"] == 1
        assert reviewer_client.get(f"{url}?search=nobody-like-this").json()["count"] == 0
        assert reviewer_client.get(f"{url}?outcome=bogus").status_code == 400

    def test_the_summary_counts_them(self, gate, mait_client, event, reviewer_client):
        upload(mait_client, event)
        upload(mait_client, event)

        selfies = reviewer_client.get(f"{API}/admin/ai-verification/summary/").json()["selfies"]

        assert selfies["total"] == 2
        assert selfies["refused"] == 2
        assert selfies["maits"] == 1
        assert selfies["today"] == 2
        gate_state = selfies["gate"]
        assert gate_state["mode"] == "block" and gate_state["model"]
        assert selfies["to_verify"] == 0, "refused photos were retaken, nothing to verify"
        assert set(gate_state) == {"mode", "model", "online", "model_ready", "download"}

    def test_a_mait_cannot_read_the_list(self, gate, mait_client):
        assert mait_client.get(f"{API}/admin/ai-verification/selfies/").status_code == 403


class TestTheMessage:
    def test_a_dark_photo_says_so(self):
        verdict = photo_gate.Verdict(
            status="fail",
            present={"technician": True, "gloves": False, "ai_gun": False, "animal": True},
            too_dark_or_blurry=True,
        )
        message = photo_gate.hindi_message(verdict)
        assert "अंधेरी या धुंधली" in message
        assert "इस फ़ोटो में नहीं दिखा: दस्ताने पहने हाथ, AI गन।" in message
        assert "इस रिकॉर्ड को हटाएँ" in message and "जारी रखें" in message

    def test_the_request_sent_to_ollama_is_well_formed(self, settings, monkeypatch):
        """`classify` sends one image + the JSON schema to the local Ollama; no network here."""
        import requests

        settings.PHOTO_GATE_MODE = "block"
        settings.PHOTO_GATE_MODEL = "qwen2.5vl:3b"
        settings.PHOTO_GATE_OLLAMA_URL = "http://ollama.local:11434/"
        captured = {}

        class FakeResponse:
            def raise_for_status(self):
                return None

            def json(self):
                return {"message": {"content": json.dumps(GOOD)}}

        def fake_post(url, json=None, timeout=None):
            captured.update(url=url, body=json, timeout=timeout)
            return FakeResponse()

        monkeypatch.setattr(requests, "post", fake_post)

        verdict = photo_gate.check(a_photo().getvalue())

        assert verdict.status == "pass"
        assert verdict.model == "qwen2.5vl:3b"
        assert captured["url"] == "http://ollama.local:11434/api/chat"
        body = captured["body"]
        assert body["model"] == "qwen2.5vl:3b" and body["stream"] is False
        assert body["format"] == photo_gate.OUTPUT_SCHEMA
        assert body["options"]["temperature"] == 0
        image = body["messages"][-1]["images"][0]
        assert base64.b64decode(image)[:2] == b"\xff\xd8", "a JPEG goes to the model"
        assert captured["timeout"][0] <= 5, "a dead Ollama must fail fast"

    def test_a_garbled_answer_is_unchecked_not_a_block(self, settings, monkeypatch):
        import requests

        settings.PHOTO_GATE_MODE = "block"

        class FakeResponse:
            def raise_for_status(self):
                return None

            def json(self):
                return {"message": {"content": "I think it is a cow?"}}

        monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResponse())
        assert photo_gate.check(a_photo().getvalue()).status == "unchecked"

    def test_ollama_not_running_is_unchecked(self, settings, monkeypatch):
        import requests

        settings.PHOTO_GATE_MODE = "block"

        def refused(*a, **k):
            raise requests.ConnectionError("connection refused")

        monkeypatch.setattr(requests, "post", refused)
        assert photo_gate.check(a_photo().getvalue()).status == "unchecked"


class TestCheckAPhoto:
    """The admin's on-demand check: same model, nothing stored, never a fake pass."""

    URL = f"{API}/admin/ai-verification/photo-check/"

    @pytest.fixture
    def reviewer_client(self):
        reviewer = get_user_model().objects.create_user(
            username="fraud-desk-2",
            password="pw-for-tests-only",
            full_name="Fraud Desk",
            role=Role.ADMIN,
            portal_sections=[PortalSection.VERIFICATION],
        )
        return auth(reviewer)

    def post(self, client, photo=None):
        return client.post(self.URL, {"photo": photo or a_photo()}, format="multipart")

    def test_a_selfie_is_reported_as_a_fail_with_the_hindi_message(self, gate, reviewer_client):
        body = self.post(reviewer_client).json()

        assert body["status"] == "fail"
        assert body["is_selfie"] is True
        assert body["missing"] == ["gloves", "ai_gun", "animal"]
        assert body["message"].startswith("सेल्फ़ी न लें")
        assert "model" not in body, "the model's identity stays on the server"
        assert not ProofPhotoCheck.objects.exists(), "nothing is stored"

    def test_a_good_photo_passes(self, gate, reviewer_client):
        gate.verdict = GOOD
        assert self.post(reviewer_client).json()["status"] == "pass"

    def test_a_dead_model_is_unavailable_never_a_pass(self, gate, reviewer_client):
        gate.error = TimeoutError("ollama down")
        body = self.post(reviewer_client).json()
        assert body["status"] == "unavailable"
        assert body["reason"]

    def test_mode_off_is_unavailable(self, gate, settings, reviewer_client):
        settings.PHOTO_GATE_MODE = "off"
        assert self.post(reviewer_client).json()["status"] == "unavailable"

    def test_not_an_image_is_refused(self, gate, reviewer_client):
        junk = io.BytesIO(b"not an image at all")
        junk.name = "x.jpg"
        assert self.post(reviewer_client, junk).status_code == 400

    def test_a_gif_is_refused(self, gate, reviewer_client):
        from PIL import Image

        buffer = io.BytesIO()
        Image.new("RGB", (4, 4)).save(buffer, format="GIF")
        buffer.seek(0)
        buffer.name = "x.gif"
        assert self.post(reviewer_client, buffer).status_code == 400

    def test_a_mait_cannot_use_it(self, gate, mait_client):
        assert self.post(mait_client).status_code == 403


class TestRetention:
    def test_old_refused_photos_are_deleted_with_their_files(
        self, gate, settings, mait_client, event
    ):
        from datetime import timedelta

        from django.core.files.storage import default_storage
        from django.core.management import call_command
        from django.utils import timezone

        upload(mait_client, event)
        upload(mait_client, event)
        old, recent = ProofPhotoCheck.objects.order_by("id")
        ProofPhotoCheck.objects.filter(pk=old.pk).update(
            created_at=timezone.now() - timedelta(days=200)
        )
        old_name = photo_gate._storage_name(old.photo_url)
        assert default_storage.exists(old_name)

        settings.PHOTO_GATE_RETENTION_DAYS = 180
        call_command("purge_refused_photos")

        assert list(ProofPhotoCheck.objects.values_list("pk", flat=True)) == [recent.pk]
        assert not default_storage.exists(old_name)

    def test_zero_keeps_everything(self, gate, settings, mait_client, event):
        from datetime import timedelta

        from django.utils import timezone

        upload(mait_client, event)
        ProofPhotoCheck.objects.update(created_at=timezone.now() - timedelta(days=999))
        settings.PHOTO_GATE_RETENTION_DAYS = 0
        assert photo_gate.purge_expired() == 0
        assert ProofPhotoCheck.objects.count() == 1


class TestTheModelInstallsItself:
    """Ollama up, model missing: the server fetches it by itself, once, and reports progress."""

    @pytest.fixture(autouse=True)
    def on(self, settings):
        settings.PHOTO_GATE_MODE = "block"
        settings.PHOTO_GATE_AUTO_PULL = True
        settings.PHOTO_GATE_MODEL = "qwen2.5vl:3b"
        from django.core.cache import cache

        cache.clear()
        yield
        cache.clear()

    def tags(self, monkeypatch, names):
        import requests

        class Tags:
            def raise_for_status(self):
                return None

            def json(self):
                return {"models": [{"name": n} for n in names]}

        monkeypatch.setattr(requests, "get", lambda *a, **k: Tags())

    def test_a_missing_model_starts_one_background_download(self, monkeypatch):
        started = []
        monkeypatch.setattr(photo_gate, "pull_model", lambda progress=None: started.append(1))

        class InlineThread:
            def __init__(self, target, **_kw):
                self.target = target

            def start(self):
                self.target()

        import threading

        monkeypatch.setattr(threading, "Thread", InlineThread)
        self.tags(monkeypatch, ["qwen3:1.7b"])

        state = photo_gate.status()

        assert state["online"] is True and state["model_ready"] is False
        assert started == [1]

    def test_only_one_download_at_a_time(self, monkeypatch):
        from django.core.cache import cache

        cache.add(photo_gate.PULL_LOCK, 1, 60)
        import threading

        monkeypatch.setattr(
            threading, "Thread", lambda **k: pytest.fail("a second download must not start")
        )
        assert photo_gate.ensure_model() is False

    def test_an_installed_model_downloads_nothing(self, monkeypatch):
        monkeypatch.setattr(photo_gate, "ensure_model", lambda: pytest.fail("no download"))
        monkeypatch.setattr(photo_gate, "warm_model", lambda: True)
        self.tags(monkeypatch, ["qwen2.5vl:3b"])
        assert photo_gate.status()["model_ready"] is True

    def test_auto_pull_off_downloads_nothing(self, settings, monkeypatch):
        settings.PHOTO_GATE_AUTO_PULL = False
        import threading

        monkeypatch.setattr(threading, "Thread", lambda **k: pytest.fail("off means off"))
        assert photo_gate.ensure_model() is False

    def test_the_download_streams_progress_into_the_status(self, monkeypatch):
        import requests

        lines = [
            {"status": "pulling manifest"},
            {"status": "pulling abc", "total": 200, "completed": 50},
            {"status": "pulling abc", "total": 200, "completed": 200},
            {"status": "success"},
        ]

        class Stream:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def raise_for_status(self):
                return None

            def iter_lines(self):
                return [json.dumps(line).encode() for line in lines]

        seen = []
        monkeypatch.setattr(requests, "post", lambda *a, **k: Stream())
        monkeypatch.setattr(photo_gate, "load_model", lambda: True)

        downloaded = photo_gate.pull_model(progress=lambda text, pct: seen.append(pct))
        assert downloaded is True
        assert 25 in seen and 100 in seen
        from django.core.cache import cache

        assert cache.get(photo_gate.PULL_STATE)["status"] == "done"

    def test_a_failed_download_is_reported_not_raised(self, monkeypatch):
        import requests

        def boom(*a, **k):
            raise requests.ConnectionError("no network")

        monkeypatch.setattr(requests, "post", boom)
        assert photo_gate.pull_model() is False
        from django.core.cache import cache

        assert cache.get(photo_gate.PULL_STATE)["status"] == "failed"

    def test_a_check_that_finds_the_model_missing_starts_the_download(self, monkeypatch):
        import requests

        class NotFound(Exception):
            response = type("R", (), {"status_code": 404})()

        def missing(raw):
            raise NotFound("model not found")

        monkeypatch.setattr(photo_gate, "classify", missing)
        calls = []
        monkeypatch.setattr(photo_gate, "ensure_model", lambda: calls.append(1))
        assert photo_gate.check(a_photo().getvalue()).status == "unchecked"
        assert calls == [1]
        assert requests  # imported for parity with the other tests

    def test_the_command_downloads_and_reports(self, monkeypatch):
        from django.core.management import call_command

        self.tags(monkeypatch, [])
        monkeypatch.setattr(
            photo_gate, "pull_model", lambda progress=None: progress("pulling", 100) or True
        )
        out = io.StringIO()
        call_command("ensure_vision_model", stdout=out)
        assert "is ready" in out.getvalue()

    def test_the_command_is_quiet_when_already_installed(self, monkeypatch):
        from django.core.management import call_command

        self.tags(monkeypatch, ["qwen2.5vl:3b"])
        loaded = []
        monkeypatch.setattr(photo_gate, "load_model", lambda: loaded.append(1) or True)
        out = io.StringIO()
        call_command("ensure_vision_model", stdout=out)
        assert "already installed" in out.getvalue()
        assert loaded == [1], "and it is loaded into memory"


class TestTheModelStaysLoaded:
    """A cold load takes most of a minute on CPU — past the timeout — so the model stays warm."""

    @pytest.fixture(autouse=True)
    def on(self, settings):
        settings.PHOTO_GATE_MODE = "block"
        from django.core.cache import cache

        cache.clear()
        yield
        cache.clear()

    def test_checks_ask_ollama_to_keep_the_model_loaded(self, settings, monkeypatch):
        import requests

        sent = {}

        class Answer:
            def raise_for_status(self):
                return None

            def json(self):
                return {"message": {"content": json.dumps({"is_selfie": False})}}

        def post(url, json=None, **kw):
            sent.update(json)
            return Answer()

        monkeypatch.setattr(requests, "post", post)
        photo_gate.classify(a_photo().getvalue())
        assert sent["keep_alive"] == -1
        settings.PHOTO_GATE_KEEP_ALIVE = "30m"
        photo_gate.classify(a_photo().getvalue())
        assert sent["keep_alive"] == "30m"

    def test_warming_loads_an_unloaded_model_once(self, monkeypatch):
        import threading

        import requests

        class InlineThread:
            def __init__(self, target, **_kw):
                self.target = target

            def start(self):
                self.target()

        class Ps:
            def json(self):
                return {"models": []}

        monkeypatch.setattr(threading, "Thread", InlineThread)
        monkeypatch.setattr(requests, "get", lambda *a, **k: Ps())
        loads = []
        monkeypatch.setattr(photo_gate, "load_model", lambda: loads.append(1))

        assert photo_gate.warm_model() is True
        assert photo_gate.warm_model() is False, "not again within ten minutes"
        assert loads == [1]

    def test_an_already_loaded_model_is_left_alone(self, monkeypatch):
        import threading

        import requests

        class InlineThread:
            def __init__(self, target, **_kw):
                self.target = target

            def start(self):
                self.target()

        class Ps:
            def json(self):
                return {"models": [{"name": "qwen2.5vl:3b"}]}

        monkeypatch.setattr(threading, "Thread", InlineThread)
        monkeypatch.setattr(requests, "get", lambda *a, **k: Ps())
        monkeypatch.setattr(photo_gate, "load_model", lambda: pytest.fail("already loaded"))
        photo_gate.warm_model()

    def test_preloading_never_raises(self, monkeypatch):
        import requests

        def boom(*a, **k):
            raise requests.ConnectionError("down")

        monkeypatch.setattr(requests, "post", boom)
        assert photo_gate.load_model() is False


class TestFlagIsTheDefault:
    """Nothing is refused: the Mait finishes the AI, the office verifies flagged photos."""

    @pytest.fixture
    def flag(self, gate, settings):
        settings.PHOTO_GATE_MODE = "flag"
        return gate

    @pytest.fixture
    def reviewer_client(self):
        reviewer = get_user_model().objects.create_user(
            username="fraud-desk-3",
            password="pw-for-tests-only",
            full_name="Fraud Desk",
            role=Role.ADMIN,
            portal_sections=[PortalSection.VERIFICATION],
        )
        return auth(reviewer)

    def test_the_default_mode_is_flag(self, settings):
        del settings.PHOTO_GATE_MODE
        assert photo_gate.mode() == "flag"
        settings.PHOTO_GATE_MODE = "nonsense"
        assert photo_gate.mode() == "flag"

    def test_the_upload_never_waits_on_the_model(self, flag, mait_client, event, monkeypatch):
        """enforce() does nothing in flag mode; the check runs after the answer is sent."""
        from apps.ai_events import views

        queued = []
        monkeypatch.setattr(views, "run_in_background", lambda task, *a: queued.append(task.name))
        response = upload(mait_client, event)

        assert response.status_code == 200
        assert flag.calls == 0, "the model was not asked during the upload"
        assert "apps.ai_events.tasks.check_proof_photo" in queued

    def test_a_good_photo_files_nothing(self, flag, mait_client, event):
        flag.verdict = GOOD
        assert upload(mait_client, event).status_code == 200
        assert not ProofPhotoCheck.objects.exists()
        assert flag.pushes == []

    def test_the_finalize_path_is_flagged_too(self, flag, mait_client, event, priced_gir):
        response = finalize(mait_client, event)
        assert response.status_code in (200, 201), response.content
        assert ProofPhotoCheck.objects.get(event=event).outcome == "flagged"

    def test_the_same_photo_is_filed_once(self, flag, mait_client, event):
        upload(mait_client, event)
        assert photo_gate.check_accepted_photo(event.pk) == "skipped"
        assert ProofPhotoCheck.objects.count() == 1

    def test_a_dead_model_flags_nothing_and_keeps_the_photo(self, flag, mait_client, event):
        flag.error = RuntimeError("ollama down")
        assert upload(mait_client, event).status_code == 200
        event.refresh_from_db()
        assert event.ai_photo_url
        assert not ProofPhotoCheck.objects.exists()

    def test_payment_and_completion_are_never_held(self, flag, mait_client, event):
        upload(mait_client, event)
        event.refresh_from_db()
        photo_gate.assert_photo_not_refused(event)  # does not raise

    def test_a_flagged_photo_is_high_risk_and_waits_for_the_office(
        self, flag, mait_client, event, reviewer_client
    ):
        upload(mait_client, event)
        result = VerificationResult.objects.get(event=event)
        assert result.checks["photo_gate"]["accepted_failing"] is True

        url = f"{API}/admin/ai-verification/selfies/"
        row = reviewer_client.get(url).json()["results"][0]
        assert row["outcome"] == "flagged" and row["needs_review"] is True
        assert row["has_evidence"] is True
        assert row["review_decision"] == ""
        assert reviewer_client.get(f"{url}?review=pending").json()["count"] == 1
        assert reviewer_client.get(f"{url}?review=done").json()["count"] == 0
        summary = reviewer_client.get(f"{API}/admin/ai-verification/summary/").json()
        assert summary["selfies"]["to_verify"] == 1 and summary["selfies"]["flagged"] == 1

    def test_the_office_verifies_it(self, flag, mait_client, event, reviewer_client):
        upload(mait_client, event)
        response = reviewer_client.post(
            f"{API}/admin/ai-verification/{event.id}/review/",
            {"decision": "approved", "note": "Gloves visible on zoom; genuine AI."},
            format="json",
        )
        assert response.status_code == 200, response.content

        url = f"{API}/admin/ai-verification/selfies/"
        row = reviewer_client.get(url).json()["results"][0]
        assert row["needs_review"] is False
        assert row["review_decision"] == "approved" and row["review_label"] == "Approved"
        assert row["reviewed_by"] == "Fraud Desk" and row["reviewed_at"]
        assert reviewer_client.get(f"{url}?review=pending").json()["count"] == 0
        assert reviewer_client.get(f"{url}?review=done").json()["count"] == 1
        assert reviewer_client.get(f"{url}?review=bogus").status_code == 400
        summary = reviewer_client.get(f"{API}/admin/ai-verification/summary/").json()
        assert summary["selfies"]["to_verify"] == 0

    def test_retention_never_deletes_a_flagged_proof_photo(self, flag, mait_client, event):
        from datetime import timedelta

        from django.core.files.storage import default_storage
        from django.utils import timezone

        upload(mait_client, event)
        check = ProofPhotoCheck.objects.get()
        ProofPhotoCheck.objects.filter(pk=check.pk).update(
            created_at=timezone.now() - timedelta(days=400)
        )

        assert photo_gate.purge_expired(days=180) == 0
        assert ProofPhotoCheck.objects.filter(pk=check.pk).exists()
        assert default_storage.exists(
            photo_gate._storage_name(event.__class__.objects.get(pk=event.pk).ai_photo_url)
        )

    def test_the_reminder_can_be_switched_off(self, flag, settings, mait_client, event):
        settings.PHOTO_GATE_NOTIFY_FLAGGED = False
        upload(mait_client, event)
        assert ProofPhotoCheck.objects.count() == 1
        assert flag.pushes == []
