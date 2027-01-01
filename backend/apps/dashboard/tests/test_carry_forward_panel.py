"""
The dashboard's unsettled-AI panel — who is carrying a carry-forward balance.

A member's AI is recovered from her milk, but only after her share EMI, and only cycle by
cycle. When a cycle's milk falls short the remainder carries forward until a later cycle covers
it or a final payment (ZRPAYTM) settles the cycle. This panel surfaces those members so a
balance that keeps building is noticed here rather than from the next SUGAM demand.

Two things these pin down, because both are easy to get wrong:

  * it is **informational**, so it sits beside `exceptions` and never swells the red
    "needs attention" badge — a carry-forward is normal operation, not a fault;
  * a **settled** cycle (its ZRPAYTM landed) closes the account, so a member whose only shortfall
    is in a settled cycle does not appear — the same reset the carry-forward ledger applies.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

import pytest
from django.utils import timezone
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
    """The summary caches the (global, unscoped) carry-forward figure in Redis/LocMem for speed;
    clear it around each test so one test's data can't serve another a stale panel."""
    from django.core.cache import cache

    cache.delete("dashboard:carry_forward:v1")
    cache.delete("dashboard:office_unsettled_ledgers:v1")
    yield
    cache.delete("dashboard:carry_forward:v1")
    cache.delete("dashboard:office_unsettled_ledgers:v1")


@pytest.fixture
def admin_client(db):
    admin = User.objects.create_user(
        username="carry-admin",
        password="a-long-enough-password",
        full_name="Admin",
        role=Role.ADMIN,
    )
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(admin).access_token}")
    return client


def _ai_deducted(mait, mpp, member, animal, straw, amount="100"):
    """A completed, milk-deducted insemination done in the 1–10 Nov cycle."""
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


def test_a_member_short_of_her_ai_appears_with_the_balance_owed(
    admin_client, mait, mpp, member, animal, stocked_mait
):
    # 1–10 Nov: 5 L / ₹40 poured → after her share EMI (5 × ₹1.60 = ₹8), ₹32 of credit, against a
    # ₹100 AI done that cycle. ₹68 cannot be recovered and carries — she is unsettled.
    MemberProcurement.objects.create(
        member=member,
        from_date=datetime.date(2026, 11, 1),
        to_date=datetime.date(2026, 11, 10),
        qty=5,
        amount=40,
    )
    _ai_deducted(mait, mpp, member, animal, stocked_mait(1)[0])

    body = admin_client.get(f"{BASE}/dashboard/carry-forward/").json()
    panel = body["carry_forward"]

    assert panel["count"] == 1
    assert "68" in panel["total"]
    assert panel["rows"], "the member should be sampled on the panel"
    assert member.member_name in panel["rows"][0]["label"]
    assert "68" in panel["rows"][0]["label"]


def test_the_panel_is_not_folded_into_the_exceptions_badge(
    admin_client, mait, mpp, member, animal, stocked_mait
):
    # A carry-forward is normal operation, so it has its own endpoint and must never be inside the
    # `exceptions` dict the red "needs attention" badge is summed from.
    MemberProcurement.objects.create(
        member=member,
        from_date=datetime.date(2026, 11, 1),
        to_date=datetime.date(2026, 11, 10),
        qty=5,
        amount=40,
    )
    _ai_deducted(mait, mpp, member, animal, stocked_mait(1)[0])

    summary_body = admin_client.get(f"{BASE}/dashboard/summary/").json()
    # Split out of the summary so the headline tiles never wait on it…
    assert "carry_forward" not in summary_body
    # …and never counted as a fault in the exceptions badge.
    assert "carry_forward" not in summary_body["exceptions"]
    assert "carry-forward" not in summary_body["exceptions"]

    # It is served on its own endpoint instead.
    panel = admin_client.get(f"{BASE}/dashboard/carry-forward/").json()["carry_forward"]
    assert panel["count"] == 1


def test_the_dialog_lists_her_with_a_link_to_her_history(
    admin_client, mait, mpp, member, animal, stocked_mait
):
    MemberProcurement.objects.create(
        member=member,
        from_date=datetime.date(2026, 11, 1),
        to_date=datetime.date(2026, 11, 10),
        qty=5,
        amount=40,
    )
    _ai_deducted(mait, mpp, member, animal, stocked_mait(1)[0])

    detail = admin_client.get(f"{BASE}/admin/exceptions/carry-forward/").json()

    assert detail["count"] == 1
    row = detail["results"][0]
    assert member.member_code in row["subtitle"]
    assert "68" in row["metric"]
    # The office opens her milk & AI history, where the cycle-by-cycle balance is shown.
    assert "member-procurement.html" in row["link"]["href"]
    assert member.member_code in row["link"]["href"]


def test_a_settled_cycle_keeps_her_off_the_panel(
    admin_client, mait, mpp, member, animal, stocked_mait
):
    # The same shortfall, but her 1–10 Nov cycle now carries a final-payment (ZRPAYTM) row — it
    # is settled, so SAP has reconciled its AI and nothing carries. She must not appear: the
    # carry-forward works from the open cycle onward, never a settled one.
    MemberProcurement.objects.create(
        member=member,
        from_date=datetime.date(2026, 11, 1),
        to_date=datetime.date(2026, 11, 10),
        qty=5,
        amount=40,
        is_final=True,
    )
    _ai_deducted(mait, mpp, member, animal, stocked_mait(1)[0])

    body = admin_client.get(f"{BASE}/dashboard/carry-forward/").json()

    assert body["carry_forward"]["count"] == 0
    assert body["carry_forward"]["rows"] == []
