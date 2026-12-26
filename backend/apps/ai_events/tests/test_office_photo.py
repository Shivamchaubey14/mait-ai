"""
The office uploading the missing proof photo for an unfinished AI event (admin only).

The alternative to ``force-complete``: instead of waiving the evidence, the office supplies the
photo the handset never got to the server. It must store the picture exactly as the handset's is,
step a ``straw_verified`` capture to ``photo_captured`` without completing it, keep the Mait's
recorded ``performed_at``, never overwrite a photo already on file, and stay closed to the field
and to a Normal User — the same back-office door the other office corrections use.
"""

from __future__ import annotations

import io
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import Role, User
from apps.ai_events.models import AIEvent, AIEventTimeline
from apps.animals.models import AnimalType, BreedConfig
from apps.core.models import AuditLog
from apps.inventory.services import available_straw_count
from apps.payments.models import Payment

pytestmark = pytest.mark.django_db

BASE = "/api/v1/ai-events"


def auth(user) -> APIClient:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")
    return client


def a_photo(name="proof.jpg", size=(40, 40)):
    """A real JPEG — ImageField opens it, so a handful of bytes will not do."""
    buffer = io.BytesIO()
    Image.new("RGB", size, (90, 140, 110)).save(buffer, format="JPEG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/jpeg")


@pytest.fixture
def admin_client(db):
    admin = User.objects.create_user(
        username="admin-office-photo",
        password="a-long-enough-password",
        full_name="Admin",
        role=Role.ADMIN,
    )
    return auth(admin)


@pytest.fixture
def normal_user_client(db):
    user = User.objects.create_user(
        username="normal-office-photo",
        password="a-long-enough-password",
        full_name="Normal User",
        role=Role.NORMAL_USER,
    )
    return auth(user)


@pytest.fixture
def mait_client(mait):
    return auth(mait.user)


@pytest.fixture
def no_photo_event(db, mait, mpp, member, animal, stocked_mait):
    """A member capture the Mait left with the straw held and no proof photo."""

    def _make(status=AIEvent.Status.STRAW_VERIFIED, **extra):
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
            status=status,
            performed_at=timezone.now() - timedelta(days=2),
            **extra,
        )

    return _make


def upload(client, event, photo=None):
    return client.post(
        f"{BASE}/{event.id}/office-photo/",
        {"photo": photo or a_photo()},
        format="multipart",
    )


class TestOfficePhoto:
    def test_it_attaches_the_photo_and_advances_without_completing(
        self, admin_client, no_photo_event, mait
    ):
        event = no_photo_event()

        response = upload(admin_client, event)

        assert response.status_code == 200, response.json()
        body = response.json()
        assert body["status"] == AIEvent.Status.PHOTO_CAPTURED
        assert body["ai_photo_url"]
        event.refresh_from_db()
        assert event.status == AIEvent.Status.PHOTO_CAPTURED
        assert event.ai_photo_url
        assert event.ai_photo_checksum, "stored with its checksum, as the handset's photo is"
        # A chosen file, never passed off as a live capture, and no invented pin.
        assert event.photo_source == AIEvent.PhotoSource.GALLERY
        assert event.gps_lat is None and event.gps_lng is None
        # Nothing completed: the straw is still held for the ordinary close.
        assert event.completed_at is None
        assert available_straw_count(mait) == 1

    def test_it_keeps_the_mait_recorded_performed_at(self, admin_client, no_photo_event):
        event = no_photo_event()
        recorded = event.performed_at

        upload(admin_client, event)

        event.refresh_from_db()
        assert event.performed_at == recorded

    def test_the_trail_says_the_office_supplied_it(self, admin_client, no_photo_event):
        event = no_photo_event()

        upload(admin_client, event)

        entry = AIEventTimeline.objects.filter(ai_event=event).latest("id")
        assert entry.from_status == AIEvent.Status.STRAW_VERIFIED
        assert entry.to_status == AIEvent.Status.PHOTO_CAPTURED
        assert "office" in entry.note
        assert entry.actor is not None

    def test_it_is_audited_as_an_office_photo(self, admin_client, no_photo_event):
        event = no_photo_event()

        upload(admin_client, event)

        entry = AuditLog.objects.filter(
            entity_type="ai_event", entity_id=event.id, action="state_change"
        ).latest("id")
        assert entry.meta_json["office_photo"] is True
        assert entry.meta_json["from"] == "straw_verified"
        assert entry.meta_json["to"] == "photo_captured"

    def test_a_capture_past_the_photo_step_gets_it_without_a_status_change(
        self, admin_client, no_photo_event
    ):
        event = no_photo_event(status=AIEvent.Status.PAYMENT_PENDING)

        response = upload(admin_client, event)

        assert response.status_code == 200, response.json()
        event.refresh_from_db()
        assert event.status == AIEvent.Status.PAYMENT_PENDING
        assert event.ai_photo_url
        entry = AIEventTimeline.objects.filter(ai_event=event).latest("id")
        assert entry.from_status == entry.to_status == AIEvent.Status.PAYMENT_PENDING

    def test_after_the_upload_the_office_can_complete_it_normally(
        self, admin_client, no_photo_event, mait
    ):
        """The point of the upload: the capture now closes with its proof, not without it."""
        BreedConfig.objects.create(
            animal_type=AnimalType.COW,
            code="GIR",
            name="Gir",
            rate=Decimal("100.00"),
            non_member_rate=Decimal("150.00"),
            is_active=True,
        )
        event = no_photo_event()
        upload(admin_client, event)

        response = admin_client.post(f"{BASE}/{event.id}/force-complete/")

        assert response.status_code == 200, response.json()
        event.refresh_from_db()
        assert event.status == AIEvent.Status.COMPLETED
        assert event.ai_photo_url, "completed with the office's photo as its proof"
        assert Payment.objects.get(ai_event=event).is_verified is True
        assert available_straw_count(mait) == 0
        entry = AuditLog.objects.filter(
            entity_type="ai_event", entity_id=event.id, action="state_change"
        ).latest("id")
        assert entry.meta_json["no_photo"] is False

    def test_a_photo_already_on_file_is_never_replaced(self, admin_client, no_photo_event):
        event = no_photo_event(
            status=AIEvent.Status.PHOTO_CAPTURED, ai_photo_url="/media/ai/original.jpg"
        )

        response = upload(admin_client, event)

        assert response.status_code == 400
        event.refresh_from_db()
        assert event.ai_photo_url == "/media/ai/original.jpg"

    @pytest.mark.parametrize(
        "status",
        [AIEvent.Status.DRAFT, AIEvent.Status.COMPLETED, AIEvent.Status.CANCELLED],
    )
    def test_a_finished_or_draft_event_is_refused(self, admin_client, no_photo_event, status):
        # A completed row must carry its completion time (a database constraint).
        extra = {"completed_at": timezone.now()} if status == AIEvent.Status.COMPLETED else {}
        event = no_photo_event(status=status, **extra)

        response = upload(admin_client, event)

        assert response.status_code == 409
        event.refresh_from_db()
        assert event.status == status
        assert not event.ai_photo_url

    def test_a_non_image_is_refused(self, admin_client, no_photo_event):
        event = no_photo_event()
        bogus = SimpleUploadedFile("proof.jpg", b"not an image", content_type="image/jpeg")

        response = upload(admin_client, event, photo=bogus)

        assert response.status_code == 400
        event.refresh_from_db()
        assert event.status == AIEvent.Status.STRAW_VERIFIED
        assert not event.ai_photo_url

    def test_a_mait_cannot_use_it(self, mait_client, no_photo_event):
        event = no_photo_event()

        assert upload(mait_client, event).status_code == 403
        event.refresh_from_db()
        assert not event.ai_photo_url

    def test_a_normal_user_cannot_use_it(self, normal_user_client, no_photo_event):
        event = no_photo_event()

        assert upload(normal_user_client, event).status_code == 403

    def test_anonymous_is_rejected(self, no_photo_event):
        event = no_photo_event()

        assert upload(APIClient(), event).status_code == 401
