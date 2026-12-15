"""
Photo capture and completion over HTTP (SRS §6.3 steps 5–6, §9.6).

The completion endpoint is the one that moves inventory, so the tests that matter are the
ones about it refusing: no verified payment, no straw, not your event. The transactional
guarantee itself is proved in test_completion.py — this is about the door in front of it.
"""

from __future__ import annotations

import io
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import Role, User
from apps.ai_events.models import AIEvent
from apps.animals.models import AnimalType, BreedConfig
from apps.inventory.services import available_straw_count
from apps.masterdata.models import MemberProcurement
from apps.payments.models import Payment

pytestmark = pytest.mark.django_db

BASE = "/api/v1/ai-events"


def auth(user):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")
    return client


def a_photo(name="proof.jpg", size=(40, 40)):
    """A real JPEG — ImageField opens it, so a handful of bytes will not do."""
    buffer = io.BytesIO()
    Image.new("RGB", size, (90, 140, 110)).save(buffer, format="JPEG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/jpeg")


@pytest.fixture
def mait_client(mait):
    return auth(mait.user)


@pytest.fixture
def verified_event(ai_event_ready_to_complete):
    """An event in payment_pending with a verified payment and one straw held."""
    return ai_event_ready_to_complete


class TestPhoto:
    def test_attaches_the_photo_and_advances(
        self, mait_client, mait, mpp, member, animal, stocked_mait
    ):
        straw = stocked_mait(1)[0]
        event = mait_client.post(
            f"{BASE}/",
            {
                "client_uuid": "11111111-1111-4111-8111-111111111111",
                "mpp_code": mpp.mpp_code,
                "member_code": member.member_code,
                "animal_id": animal.id,
                "straw_unique_no": straw.unique_straw_no,
            },
            format="json",
        ).json()

        response = mait_client.patch(
            f"{BASE}/{event['id']}/photo/",
            {"photo": a_photo(), "gps_lat": "28.3670000", "gps_lng": "79.4304000"},
            format="multipart",
        )

        assert response.status_code == 200, response.json()
        assert response.json()["status"] == AIEvent.Status.PHOTO_CAPTURED
        assert response.json()["ai_photo_url"]
        assert response.json()["gps_lat"] == "28.3670000"

    def test_a_replayed_upload_is_answered_rather_than_refused(
        self, mait_client, mpp, member, animal, stocked_mait
    ):
        """
        The upload landed and the reply was lost, which is an ordinary afternoon in a village.

        The offline queue cannot tell that from "it never arrived", so it sends the photo
        again (ADR 0003). This used to be fatal in a quiet way: the replay asked the state
        machine to leave ``photo_captured``, which is not a transition it has, so the answer
        was a 409 — and the app treats a 409 as worth retrying, so the job sat in the queue
        forever failing a request that could never succeed, holding up every capture behind
        it. The same rule the completion has always had applies here: it is already done.
        """
        straw = stocked_mait(1)[0]
        event = mait_client.post(
            f"{BASE}/",
            {
                "client_uuid": "66666666-6666-4666-8666-666666666666",
                "mpp_code": mpp.mpp_code,
                "member_code": member.member_code,
                "animal_id": animal.id,
                "straw_unique_no": straw.unique_straw_no,
            },
            format="json",
        ).json()

        first = mait_client.patch(
            f"{BASE}/{event['id']}/photo/",
            {"photo": a_photo(), "gps_lat": "28.3670000", "gps_lng": "79.4304000"},
            format="multipart",
        )
        assert first.status_code == 200, first.json()

        replay = mait_client.patch(
            f"{BASE}/{event['id']}/photo/",
            {"photo": a_photo(), "gps_lat": "28.3670000", "gps_lng": "79.4304000"},
            format="multipart",
        )

        assert replay.status_code == 200, replay.json()
        assert replay.json()["status"] == AIEvent.Status.PHOTO_CAPTURED
        # The first photograph, not a second copy of it. Every retry that stored its own
        # upload would leave an orphan in the bucket, and the record would point at whichever
        # one arrived last.
        assert replay.json()["ai_photo_url"] == first.json()["ai_photo_url"]

        # And nothing was written twice: one photograph, one line on the trail.
        trail = mait_client.get(f"{BASE}/{event['id']}/timeline/").json()
        captured = [step for step in trail if step["to_status"] == AIEvent.Status.PHOTO_CAPTURED]
        assert len(captured) == 1

    def test_a_photo_replayed_after_completion_is_not_an_error_either(
        self, mait_client, verified_event
    ):
        """
        The whole capture went up while the response to the photo was still lost.

        A queue that drains out of order, or a Mait who catches signal between two jobs, can
        get here: the event is completed and the photo job is still on the handset. It is done
        and the honest answer is to say so, rather than a 409 the app would retry all week.
        """
        event, _straw = verified_event()
        event.ai_photo_url = "media/ai-photos/already-there.jpg"
        event.status = AIEvent.Status.COMPLETED
        # The row's own constraint: a completed event has a straw and a time. Set here rather
        # than worked around, because a record that could be completed without either is the
        # leakage this platform exists to stop.
        event.completed_at = timezone.now()
        event.save(update_fields=["ai_photo_url", "status", "completed_at"])

        response = mait_client.patch(
            f"{BASE}/{event.id}/photo/",
            {"photo": a_photo(), "gps_lat": "28.3670000", "gps_lng": "79.4304000"},
            format="multipart",
        )

        assert response.status_code == 200, response.json()
        assert response.json()["ai_photo_url"] == "media/ai-photos/already-there.jpg"

    def test_a_gallery_photo_is_accepted_and_recorded_as_one(
        self, mait_client, mpp, member, animal, stocked_mait
    ):
        """
        A chosen photograph is taken, and never quietly passed off as a live capture.

        A Mait whose camera will not open has to be able to finish the round, so the platform
        accepts it. What it must not do is let the record claim the picture proves this animal
        was served at this place and time, because a photograph out of a gallery is a
        photograph of something, somewhere, once. Both the event and its audit trail say so.
        """
        straw = stocked_mait(1)[0]
        event = mait_client.post(
            f"{BASE}/",
            {
                "client_uuid": "44444444-4444-4444-8444-444444444444",
                "mpp_code": mpp.mpp_code,
                "member_code": member.member_code,
                "animal_id": animal.id,
                "straw_unique_no": straw.unique_straw_no,
            },
            format="json",
        ).json()

        response = mait_client.patch(
            f"{BASE}/{event['id']}/photo/",
            {
                "photo": a_photo(),
                "gps_lat": "28.3670000",
                "gps_lng": "79.4304000",
                "photo_source": "gallery",
                "gps_source": "photo",
            },
            format="multipart",
        )

        assert response.status_code == 200, response.json()
        assert response.json()["photo_source"] == "gallery"
        assert response.json()["gps_source"] == "photo"

        trail = mait_client.get(f"{BASE}/{event['id']}/timeline/").json()
        assert any("gallery" in step["note"] for step in trail)

    def test_an_over_precise_exif_pin_is_rounded_rather_than_refused(
        self, mait_client, mpp, member, animal, stocked_mait
    ):
        """
        A gallery photo is pinned from its EXIF, which the app computes by dividing the
        degrees/minutes/seconds rationals — a full-precision double like ``25.778447222222223``
        that it sends verbatim. The DecimalField stores seven places and will not round such a
        value to fit; it refuses it, and the whole capture came back a bare "Validation failed",
        stranding every gallery-pinned insemination. The coordinate carries no real precision
        past seven places, so it is rounded into range and accepted.
        """
        straw = stocked_mait(1)[0]
        event = mait_client.post(
            f"{BASE}/",
            {
                "client_uuid": "77777777-7777-4777-8777-777777777777",
                "mpp_code": mpp.mpp_code,
                "member_code": member.member_code,
                "animal_id": animal.id,
                "straw_unique_no": straw.unique_straw_no,
            },
            format="json",
        ).json()

        response = mait_client.patch(
            f"{BASE}/{event['id']}/photo/",
            {
                "photo": a_photo(),
                "gps_lat": "25.778447222222223",  # 15 decimal places, as the handset sends it
                "gps_lng": "82.138916666666670",
                "photo_source": "gallery",
                "gps_source": "photo",
            },
            format="multipart",
        )

        assert response.status_code == 200, response.json()
        body = response.json()
        assert body["gps_lat"] == "25.7784472"
        assert body["gps_lng"] == "82.1389167"

    def test_a_photo_that_says_nothing_is_read_as_a_live_capture(
        self, mait_client, mpp, member, animal, stocked_mait
    ):
        """The app as it shipped before the gallery existed sends neither field."""
        straw = stocked_mait(1)[0]
        event = mait_client.post(
            f"{BASE}/",
            {
                "client_uuid": "55555555-5555-4555-8555-555555555555",
                "mpp_code": mpp.mpp_code,
                "member_code": member.member_code,
                "animal_id": animal.id,
                "straw_unique_no": straw.unique_straw_no,
            },
            format="json",
        ).json()

        response = mait_client.patch(
            f"{BASE}/{event['id']}/photo/",
            {"photo": a_photo(), "gps_lat": "28.3670000", "gps_lng": "79.4304000"},
            format="multipart",
        )

        assert response.json()["photo_source"] == "camera"
        assert response.json()["gps_source"] == "device"

    def test_the_device_clock_decides_when_it_happened(
        self, mait_client, mpp, member, animal, stocked_mait
    ):
        """
        An offline event may not reach us for hours. A server timestamp would move every one
        of them to whenever the phone next found signal.
        """
        straw = stocked_mait(1)[0]
        event = mait_client.post(
            f"{BASE}/",
            {
                "client_uuid": "22222222-2222-4222-8222-222222222222",
                "mpp_code": mpp.mpp_code,
                "member_code": member.member_code,
                "animal_id": animal.id,
                "straw_unique_no": straw.unique_straw_no,
            },
            format="json",
        ).json()

        performed = timezone.now() - timedelta(hours=6)
        response = mait_client.patch(
            f"{BASE}/{event['id']}/photo/",
            {
                "photo": a_photo(),
                "gps_lat": "28.3670000",
                "gps_lng": "79.4304000",
                "performed_at": performed.isoformat(),
            },
            format="multipart",
        )

        assert response.status_code == 200
        # Compared as instants, not as the first ten characters of a string. DRF renders in
        # the project's timezone, so for the five and a half hours after midnight IST the
        # local date is a day ahead of the UTC one and a prefix match fails on a response
        # that is perfectly correct.
        returned = datetime.fromisoformat(response.json()["performed_at"])
        assert abs((returned - performed).total_seconds()) < 1

    def test_rejects_a_future_timestamp(self, mait_client, mpp, member, animal, stocked_mait):
        """A wrong phone clock would sort the event ahead of everything real."""
        straw = stocked_mait(1)[0]
        event = mait_client.post(
            f"{BASE}/",
            {
                "client_uuid": "33333333-3333-4333-8333-333333333333",
                "mpp_code": mpp.mpp_code,
                "member_code": member.member_code,
                "animal_id": animal.id,
                "straw_unique_no": straw.unique_straw_no,
            },
            format="json",
        ).json()

        response = mait_client.patch(
            f"{BASE}/{event['id']}/photo/",
            {
                "photo": a_photo(),
                "gps_lat": "28.3670000",
                "gps_lng": "79.4304000",
                "performed_at": (timezone.now() + timedelta(days=1)).isoformat(),
            },
            format="multipart",
        )

        assert response.status_code == 400
        assert "performed_at" in response.json()["errors"]

    def test_a_photo_without_a_verified_straw_is_refused(self, mait_client, mpp, member, animal):
        """A photo on a draft is a picture of an animal, not evidence of an insemination."""
        event = mait_client.post(
            f"{BASE}/",
            {
                "client_uuid": "44444444-4444-4444-8444-444444444444",
                "mpp_code": mpp.mpp_code,
                "member_code": member.member_code,
                "animal_id": animal.id,
            },
            format="json",
        ).json()

        response = mait_client.patch(
            f"{BASE}/{event['id']}/photo/",
            {"photo": a_photo(), "gps_lat": "28.3670000", "gps_lng": "79.4304000"},
            format="multipart",
        )

        assert response.status_code == 409
        assert response.json()["type"].endswith("/invalid-state-transition")

    def test_gps_is_optional(self, mait_client, mpp, member, animal, stocked_mait):
        """
        A capture with no location is still recordable — the photo alone is the proof.

        GPS is optional (``AIEventPhotoSerializer``): a phone with location denied, an old
        device, or an insemination done inside a shed must still be recordable, or the app
        would strand the very capture it exists to save (SRS §6.9). A missing pin stores a null
        coordinate; it does not refuse the photo.
        """
        straw = stocked_mait(1)[0]
        event = mait_client.post(
            f"{BASE}/",
            {
                "client_uuid": "55555555-5555-4555-8555-555555555555",
                "mpp_code": mpp.mpp_code,
                "member_code": member.member_code,
                "animal_id": animal.id,
                "straw_unique_no": straw.unique_straw_no,
            },
            format="json",
        ).json()

        response = mait_client.patch(
            f"{BASE}/{event['id']}/photo/", {"photo": a_photo()}, format="multipart"
        )

        assert response.status_code == 200, response.json()
        assert response.json()["status"] == AIEvent.Status.PHOTO_CAPTURED
        assert response.json()["ai_photo_url"]
        assert response.json()["gps_lat"] is None

    def test_records_a_checksum_and_a_thumbnail(
        self, mait_client, mpp, member, animal, stocked_mait
    ):
        """The upload stores a SHA-256 of the bytes and a small thumbnail beside the original."""
        straw = stocked_mait(1)[0]
        event = mait_client.post(
            f"{BASE}/",
            {
                "client_uuid": "66666666-6666-4666-8666-666666666666",
                "mpp_code": mpp.mpp_code,
                "member_code": member.member_code,
                "animal_id": animal.id,
                "straw_unique_no": straw.unique_straw_no,
            },
            format="json",
        ).json()

        response = mait_client.patch(
            f"{BASE}/{event['id']}/photo/",
            {"photo": a_photo(), "gps_lat": "28.3670000", "gps_lng": "79.4304000"},
            format="multipart",
        )

        assert response.status_code == 200, response.json()
        body = response.json()
        assert len(body["ai_photo_checksum"]) == 64  # hex SHA-256
        assert body["ai_photo_thumbnail_url"]

    def test_photo_status_poll_reports_before_and_after(
        self, mait_client, mpp, member, animal, stocked_mait
    ):
        """The read-only fallback the offline client polls when an upload's response was lost."""
        straw = stocked_mait(1)[0]
        event = mait_client.post(
            f"{BASE}/",
            {
                "client_uuid": "77777777-7777-4777-8777-777777777777",
                "mpp_code": mpp.mpp_code,
                "member_code": member.member_code,
                "animal_id": animal.id,
                "straw_unique_no": straw.unique_straw_no,
            },
            format="json",
        ).json()

        before = mait_client.get(f"{BASE}/{event['id']}/photo-status/")
        assert before.status_code == 200
        assert before.json()["photo_uploaded"] is False

        mait_client.patch(
            f"{BASE}/{event['id']}/photo/",
            {"photo": a_photo(), "gps_lat": "28.3670000", "gps_lng": "79.4304000"},
            format="multipart",
        )

        after = mait_client.get(f"{BASE}/{event['id']}/photo-status/").json()
        assert after["photo_uploaded"] is True
        assert after["status"] == AIEvent.Status.PHOTO_CAPTURED
        assert len(after["ai_photo_checksum"]) == 64


class TestComplete:
    def test_completing_deducts_the_straw(self, mait_client, mait, verified_event):
        event, straw = verified_event()
        assert available_straw_count(mait) == 1

        response = mait_client.post(f"{BASE}/{event.id}/complete/")

        assert response.status_code == 200, response.json()
        assert response.json()["status"] == AIEvent.Status.COMPLETED
        assert available_straw_count(mait) == 0

    def test_it_fails_closed_without_a_verified_payment(self, mait_client, mait, verified_event):
        """SRS §6.5.3. The straw must be untouched when it refuses."""
        event, _ = verified_event()
        payment = event.payment
        payment.status = Payment.Status.PENDING
        payment.member_otp_verified = False
        payment.save(update_fields=["status", "member_otp_verified"])

        response = mait_client.post(f"{BASE}/{event.id}/complete/")

        assert response.status_code == 409
        assert response.json()["type"].endswith("/payment-not-verified")
        assert available_straw_count(mait) == 1

    def test_completing_twice_takes_one_straw(self, mait_client, mait, verified_event):
        """A retry whose first response was lost must not consume a second straw."""
        event, _ = verified_event()

        first = mait_client.post(f"{BASE}/{event.id}/complete/")
        second = mait_client.post(f"{BASE}/{event.id}/complete/")

        assert first.status_code == 200
        assert second.status_code == 200
        assert available_straw_count(mait) == 0

    def test_another_mait_cannot_complete_it(self, verified_event, db):
        """An admin can read every event. Nobody may finish one they were not present for."""
        event, _ = verified_event()
        intruder = User.objects.create_user(
            username="mait-intruder", full_name="Intruder", role=Role.MAIT
        )

        response = auth(intruder).post(f"{BASE}/{event.id}/complete/")

        # 404 rather than 403: the queryset scopes it away before the ownership check, which
        # is the stronger answer — it does not confirm the event exists.
        assert response.status_code in (403, 404)
        assert AIEvent.objects.get(pk=event.pk).status != AIEvent.Status.COMPLETED

    def test_an_admin_cannot_complete_an_event(self, verified_event, db):
        event, _ = verified_event()
        admin = User.objects.create_user(
            username="admin-complete",
            password="a-long-enough-password",
            full_name="Admin",
            role=Role.ADMIN,
        )

        assert auth(admin).post(f"{BASE}/{event.id}/complete/").status_code == 403


# A fixed cycle so the gate's arithmetic does not drift with the day the suite runs: the
# procurement window and any AI drawn against it both sit in the 1st–10th October cycle.
CYCLE_FROM = date(2026, 10, 1)
CYCLE_TO = date(2026, 10, 5)
CYCLE_DAY = date(2026, 10, 3)


def _priced_breed():
    """The GIR cow the factories build, priced at ₹100 — the cheapest rate, so the bar is ₹100."""
    BreedConfig.objects.create(animal_type=AnimalType.COW, code="GIR", name="Gir", rate=100)


def _poured(member, amount, qty="1.00"):
    """Milk on file for the fixed cycle — the figure the bar is read against.

    qty is 1 L so the share EMI (₹1.60/L, taken before the AI) is a clean minor deduction and
    these stay about the amount-vs-bar gate, not the share arithmetic.
    """
    return MemberProcurement.objects.create(
        member=member, from_date=CYCLE_FROM, to_date=CYCLE_TO, qty=Decimal(qty),
        amount=Decimal(amount),
    )


def _completed_deduct_ai(mait, mpp, member, animal, straw, amount="100"):
    """A completed, milk-deducted AI dated inside the fixed cycle — ₹``amount`` already drawn."""
    when = timezone.make_aware(datetime(CYCLE_DAY.year, CYCLE_DAY.month, CYCLE_DAY.day, 10, 0))
    event = AIEvent.objects.create(
        client_uuid=uuid.uuid4(), mait=mait, mpp=mpp, owner_type=AIEvent.OwnerType.MEMBER,
        member=member, animal=animal, semen_batch=straw, straw_unique_no=straw.unique_straw_no,
        status=AIEvent.Status.COMPLETED, performed_at=when, completed_at=when,
    )
    Payment.objects.create(
        ai_event=event, amount=Decimal(amount), mode=Payment.Mode.DEDUCTION,
        status=Payment.Status.VERIFIED,
    )
    return event


class TestEligibilityGateAtCapture:
    """A member's AI is refused at the point it is *started* once her milk cannot cover it.

    The eligibility verdict used to only block sending a code; the capture itself went through
    and simply read "not eligible" on the portal. The dairy recovers an AI charge from a milk
    payout it already owes, so an insemination it cannot recover against must not be booked —
    the gate now stops the capture, not just the SMS. The arithmetic behind the verdict is proved
    in masterdata/tests/test_cycle_ai_netting.py; this is the door in front of it.
    """

    def _start(self, client, mpp, member, animal, straw):
        return client.post(
            f"{BASE}/",
            {
                "client_uuid": str(uuid.uuid4()),
                "mpp_code": mpp.mpp_code,
                "member_code": member.member_code,
                "animal_id": animal.id,
                "straw_unique_no": straw.unique_straw_no,
            },
            format="json",
        )

    def test_a_member_below_the_bar_cannot_start_an_ai(
        self, mait_client, mpp, member, animal, stocked_mait
    ):
        _priced_breed()
        _poured(member, amount="40.00")  # ₹40 − ₹1.60 share = ₹38.40, under the ₹100 bar

        response = self._start(mait_client, mpp, member, animal, stocked_mait(1)[0])

        assert response.status_code == 409, response.json()
        assert response.json()["code"] == "not-eligible"
        # Nothing was booked: an insemination the dairy cannot recover against leaves no record.
        assert AIEvent.objects.count() == 0

    def test_an_eligible_member_can_start(
        self, mait_client, mpp, member, animal, stocked_mait
    ):
        _priced_breed()
        _poured(member, amount="250.00")  # well over the ₹100 bar

        response = self._start(mait_client, mpp, member, animal, stocked_mait(1)[0])

        assert response.status_code in (200, 201), response.json()
        assert AIEvent.objects.filter(member=member).count() == 1

    def test_the_balance_a_prior_ai_spent_blocks_the_next(
        self, mait_client, mait, mpp, member, animal, stocked_mait
    ):
        """The user's case: ₹150 on file, one ₹100 code already drawn, so the next is refused.

        ₹150 − ₹1.60 share = ₹148.40 credit; the ₹100 already drawn this cycle leaves ₹48.40,
        under the ₹100 bar — there is no money left for another, so no AI can be made.
        """
        _priced_breed()
        _poured(member, amount="150.00")
        straws = stocked_mait(2)
        _completed_deduct_ai(mait, mpp, member, animal, straws[0])

        response = self._start(mait_client, mpp, member, animal, straws[1])

        assert response.status_code == 409, response.json()
        assert response.json()["code"] == "not-eligible"
        # The prior completed AI stands; no second, unfinished capture was opened.
        assert AIEvent.objects.filter(member=member).count() == 1
