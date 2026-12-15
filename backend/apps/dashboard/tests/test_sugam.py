"""
SUGAM demand export.

The file the dairy keys into its own SUGAM system: one row per finalised AI event, in SUGAM's
fixed column order. Two rules belong to the endpoint rather than to the caller, and are what
these tests pin down — the demand date is the window's last day on *every* row (not the day each
event happened), and only finalised events (Approved or Rejected) appear at all.
"""

from __future__ import annotations

import datetime
import uuid

import pytest
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import Role, User
from apps.ai_events.models import AIEvent
from conftest import sheet_rows, sheet_text

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_client(db):
    admin = User.objects.create_user(
        username="admin-sugam",
        password="a-long-enough-password",
        full_name="Admin",
        role=Role.ADMIN,
    )
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(admin).access_token}")
    return client


@pytest.fixture
def completed_event(db, ai_event_ready_to_complete):
    """A finished capture with its verified ₹250 payment — an Approved demand.

    Completed on a fixed earlier day, so a query ending on a *later* day can show that the demand
    date is the window's end and not the event's own day.
    """
    event, _straw = ai_event_ready_to_complete()
    event.status = AIEvent.Status.COMPLETED
    event.completed_at = timezone.make_aware(datetime.datetime(2026, 10, 31, 4, 22))
    event.save(update_fields=["status", "completed_at"])
    return event


@pytest.fixture
def cancelled_event(db, mait, mpp, member, animal):
    return AIEvent.objects.create(
        client_uuid=uuid.uuid4(),
        mait=mait,
        mpp=mpp,
        owner_type=AIEvent.OwnerType.MEMBER,
        member=member,
        animal=animal,
        status=AIEvent.Status.CANCELLED,
        cancelled_reason="straw number did not match",
    )


def test_a_completed_event_is_an_approved_demand(admin_client, completed_event, member):
    text = sheet_text(admin_client.get("/api/v1/reports/sugam/"))

    assert member.member_code in text
    assert member.member_name in text
    assert "Approved" in text
    # The fixed SUGAM product line, and the charge (₹250) read back on the row.
    assert "AI" in text
    assert "0662" in text
    assert "250" in text


def test_a_cancelled_event_is_a_rejected_demand(admin_client, cancelled_event):
    text = sheet_text(admin_client.get("/api/v1/reports/sugam/"))

    assert "Rejected" in text
    assert "straw number did not match" in text


def test_unfinished_captures_are_left_out(admin_client, mait, mpp, member, animal):
    # A capture still in flight is not a demand yet, so the file has only its header.
    AIEvent.objects.create(
        client_uuid=uuid.uuid4(),
        mait=mait,
        mpp=mpp,
        owner_type=AIEvent.OwnerType.MEMBER,
        member=member,
        animal=animal,
        status=AIEvent.Status.STRAW_VERIFIED,
    )

    rows = sheet_rows(admin_client.get("/api/v1/reports/sugam/"))

    assert len(rows) == 1  # header only, no demand rows


def _eligibility(rows):
    """The Eligibility cell of every demand row, by the header's position."""
    col = rows[0].index("Eligibility")
    return [row[col] for row in rows[1:]]


def test_an_eligible_member_is_marked_eligible(admin_client, completed_event):
    # No procurement is uploaded in this test, so the milk gate is off and every member is
    # eligible (it fails open). The last column says so in words.
    rows = sheet_rows(admin_client.get("/api/v1/reports/sugam/"))

    assert "Eligibility" in rows[0]
    assert _eligibility(rows) == ["Eligible"]


def test_a_member_below_the_milk_bar_is_marked_not_eligible(admin_client, completed_event, member):
    # Price an insemination (so the bar is ₹100) and give the member a cycle that poured only
    # ₹40 — under the bar. The gate is now live and she does not clear it.
    from apps.animals.models import AnimalType, BreedConfig
    from apps.masterdata.models import MemberProcurement

    BreedConfig.objects.create(
        animal_type=AnimalType.COW, code="GIR", name="Gir", rate=100, non_member_rate=450
    )
    MemberProcurement.objects.create(
        member=member,
        from_date=datetime.date(2026, 11, 1),
        to_date=datetime.date(2026, 11, 3),
        qty=5,
        amount=40,
    )

    rows = sheet_rows(admin_client.get("/api/v1/reports/sugam/"))

    assert _eligibility(rows) == ["Not eligible"]


def test_a_non_member_row_reads_non_member_cash(admin_client, mait, mpp):
    # A non-member pays the Mait in cash in the yard — the milk gate does not apply to her, so the
    # column says that rather than leaving it blank or guessing eligible.
    from apps.animals.models import Animal, AnimalType
    from apps.masterdata.models import NonMember

    farmer = NonMember.objects.create(
        name="RADHA", mobile_no="9876543210", mpp=mpp, created_by_mait=mait
    )
    animal = Animal.objects.create(
        owner_type=Animal.OwnerType.NON_MEMBER,
        non_member=farmer,
        animal_type=AnimalType.COW,
        breed="GIR",
    )
    AIEvent.objects.create(
        client_uuid=uuid.uuid4(),
        mait=mait,
        mpp=mpp,
        owner_type=AIEvent.OwnerType.NON_MEMBER,
        non_member=farmer,
        animal=animal,
        status=AIEvent.Status.CANCELLED,
        cancelled_reason="demo row",
    )

    rows = sheet_rows(admin_client.get("/api/v1/reports/sugam/"))

    assert _eligibility(rows) == ["Non-member (cash)"]


def test_a_prior_cycles_unrecovered_ai_carries_forward_with_a_balance(
    admin_client, mait, mpp, member, animal, stocked_mait
):
    # Cycle 1–10 Nov: she poured 5 L / ₹40, so after her share EMI (5 × ₹1.60 = ₹8) only ₹32 of
    # milk credit is left — but a ₹100 AI was done that cycle. ₹68 could not be recovered, so when
    # the 11–20 demand is raised it appears as a CARRY FORWARDED row carrying that balance.
    from decimal import Decimal

    from apps.animals.models import AnimalType, BreedConfig
    from apps.masterdata.models import MemberProcurement
    from apps.payments.models import Payment

    BreedConfig.objects.create(
        animal_type=AnimalType.COW, code="GIR", name="Gir", rate=100, non_member_rate=450
    )
    MemberProcurement.objects.create(
        member=member,
        from_date=datetime.date(2026, 11, 1),
        to_date=datetime.date(2026, 11, 10),
        qty=5,
        amount=40,
    )
    when = timezone.make_aware(datetime.datetime(2026, 11, 5, 10, 0))
    straw = stocked_mait(1)[0]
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
        amount=Decimal("100"),
        mode=Payment.Mode.DEDUCTION,
        status=Payment.Status.VERIFIED,
    )

    rows = sheet_rows(
        admin_client.get(
            "/api/v1/reports/sugam/", {"date_from": "2026-11-11", "date_to": "2026-11-20"}
        )
    )

    status_col = rows[0].index("Status")
    balance_col = rows[0].index("Balance (₹)")
    carried = [row for row in rows[1:] if row[status_col] == "CARRY FORWARDED"]

    assert len(carried) == 1  # no event this window, but her balance is carried in
    assert member.member_code in carried[0]
    assert "68" in str(carried[0][balance_col])


def test_the_demand_date_is_the_windows_last_day(admin_client, completed_event):
    # The event completed on 31 Oct; the window ends on 5 Nov.
    rows = sheet_rows(
        admin_client.get(
            "/api/v1/reports/sugam/", {"date_from": "2026-10-01", "date_to": "2026-11-05"}
        )
    )

    demand_col = rows[0].index("Demand Date")
    data = [row[demand_col] for row in rows[1:]]

    assert data, "the completed event should be in the window"
    # Every row carries the window's end, not the day its own event happened.
    assert all("2026-11-05" in cell for cell in data)
    assert all("2026-10-31" not in cell for cell in data)
