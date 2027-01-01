"""The two surfaces added for the dashboard: the UP map's points, and the Unsettled AI export.

`ai-geo` hands the browser the GPS of each completed insemination so it can shade the Uttar
Pradesh districts and draw the belts. `reports/unsettled` is the whole carry-forward list behind
the dashboard panel's three sample lines, as a workbook.
"""

from __future__ import annotations

import datetime
import io
import uuid
from decimal import Decimal

import pytest
from django.utils import timezone
from openpyxl import load_workbook
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import Role, User
from apps.ai_events.models import AIEvent
from apps.masterdata.models import MemberProcurement
from apps.payments.models import Payment

pytestmark = pytest.mark.django_db

BASE = "/api/v1"


@pytest.fixture(autouse=True)
def _fresh_carry_forward_cache():
    from django.core.cache import cache

    cache.delete("dashboard:carry_forward:v1")
    cache.delete("dashboard:office_unsettled_ledgers:v1")
    yield
    cache.delete("dashboard:carry_forward:v1")
    cache.delete("dashboard:office_unsettled_ledgers:v1")


@pytest.fixture
def admin_client(db):
    admin = User.objects.create_user(
        username="geo-admin",
        password="a-long-enough-password",
        full_name="Admin",
        role=Role.ADMIN,
    )
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(admin).access_token}")
    return client


def _completed(mait, mpp, member, animal, straw, *, lat=None, lng=None, when=None):
    when = when or timezone.now()
    return AIEvent.objects.create(
        client_uuid=uuid.uuid4(),
        mait=mait,
        mpp=mpp,
        owner_type=AIEvent.OwnerType.MEMBER,
        member=member,
        animal=animal,
        # A completed event must carry the straw it spent (DB constraint).
        semen_batch=straw,
        straw_unique_no=straw.unique_straw_no,
        status=AIEvent.Status.COMPLETED,
        performed_at=when,
        completed_at=when,
        gps_lat=lat,
        gps_lng=lng,
    )


# --------------------------------------------------------------------------------------
# ai-geo — where the work happened
# --------------------------------------------------------------------------------------
class TestAiGeo:
    def test_it_returns_only_the_events_that_carry_a_pin(
        self, admin_client, mait, mpp, member, animal, stocked_mait
    ):
        straws = stocked_mait(4)
        _completed(mait, mpp, member, animal, straws[0], lat="26.5000000", lng="82.1000000")
        _completed(mait, mpp, member, animal, straws[1], lat="25.4500000", lng="81.8500000")
        # No fix — location was off; it is not on the map.
        _completed(mait, mpp, member, animal, straws[2], lat=None, lng=None)
        # The (0,0) sentinel some handsets write — a cluster off the African coast, not a belt.
        _completed(mait, mpp, member, animal, straws[3], lat="0", lng="0")

        body = admin_client.get(f"{BASE}/dashboard/ai-geo/").json()

        assert body["count"] == 2
        assert len(body["points"]) == 2
        # [lat, lng] pairs, rounded to ~11 m.
        assert [26.5, 82.1] in body["points"]
        assert [25.45, 81.85] in body["points"]

    def test_a_point_outside_the_window_is_dropped(
        self, admin_client, mait, mpp, member, animal, stocked_mait
    ):
        straws = stocked_mait(2)
        old = timezone.now() - datetime.timedelta(days=400)
        _completed(mait, mpp, member, animal, straws[0], lat="26.5", lng="82.1", when=old)
        _completed(mait, mpp, member, animal, straws[1], lat="26.6", lng="82.2")

        body = admin_client.get(f"{BASE}/dashboard/ai-geo/", {"days": 30}).json()

        assert body["count"] == 1
        assert body["points"] == [[26.6, 82.2]]


# --------------------------------------------------------------------------------------
# reports/unsettled — the carry-forward list as a workbook
# --------------------------------------------------------------------------------------
def _ai_deducted(mait, mpp, member, animal, straw, amount="100"):
    when = timezone.make_aware(datetime.datetime(2026, 11, 5, 10, 0))
    event = AIEvent.objects.create(
        client_uuid=uuid.uuid4(),
        mait=mait,
        mpp=mpp,
        owner_type=AIEvent.OwnerType.MEMBER,
        member=member,
        animal=animal,
        semen_batch=straw,
        straw_unique_no=straw.unique_straw_no,
        status=AIEvent.Status.COMPLETED,
        performed_at=when,
        completed_at=when,
    )
    Payment.objects.create(
        ai_event=event,
        amount=Decimal(amount),
        mode=Payment.Mode.DEDUCTION,
        status=Payment.Status.VERIFIED,
    )
    return event


class TestUnsettledExport:
    def test_the_member_carrying_a_balance_is_a_row(
        self, admin_client, mait, mpp, member, animal, stocked_mait
    ):
        # 1–10 Nov: 5 L / ₹40 → ₹32 credit after the ₹8 share, against a ₹100 AI — ₹68 carries.
        MemberProcurement.objects.create(
            member=member,
            from_date=datetime.date(2026, 11, 1),
            to_date=datetime.date(2026, 11, 10),
            qty=5,
            amount=40,
        )
        _ai_deducted(mait, mpp, member, animal, stocked_mait(1)[0])

        response = admin_client.get(f"{BASE}/reports/unsettled/")

        assert response.status_code == 200
        assert "spreadsheetml" in response["Content-Type"]

        sheet = load_workbook(io.BytesIO(response.content)).active
        rows = list(sheet.iter_rows(values_only=True))
        header, body = rows[0], rows[1:]
        assert header[0] == "Member code"
        assert "Outstanding balance" in header
        # Exactly her, with her code and the ₹68 owed.
        assert len(body) == 1
        row = dict(zip(header, body[0]))
        assert row["Member code"] == member.member_code
        assert float(row["Outstanding balance"]) == pytest.approx(68.0, abs=0.5)
        # Who did the AI and when — read from the event, not the cycle-aggregated ledger.
        assert row["AI done by (Mait)"] == mait.name
        # The 5 Nov 2026 insemination the helper books, as a calendar day. openpyxl may hand a
        # date back as a datetime at midnight, so normalise before comparing.
        last_ai = row["Last AI date"]
        last_ai = last_ai.date() if hasattr(last_ai, "date") else last_ai
        assert last_ai == datetime.date(2026, 11, 5)

    def test_nobody_owing_is_an_empty_sheet(self, admin_client):
        response = admin_client.get(f"{BASE}/reports/unsettled/")

        assert response.status_code == 200
        sheet = load_workbook(io.BytesIO(response.content)).active
        rows = list(sheet.iter_rows(values_only=True))
        # Header only — no member rows.
        assert len(rows) == 1
