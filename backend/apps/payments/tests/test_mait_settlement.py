"""
"Settled from MAIT payment": Finance's sheet of unsettled AI it recovered by docking the MAITs.

These cover the two halves that matter: the settled members drop off the Unsettled AI list (the
card, its export and the office ledger it shares), and — the trap this feature was designed around —
the MAIT Payment Summary keeps reading the *raw* milk balance, so a held-back commission is never
credited back to the MAIT who was the one that covered the charge.
"""

from __future__ import annotations

import datetime
import io
import uuid
from decimal import Decimal

import pytest
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import Role, User
from apps.ai_events.models import AIEvent
from apps.masterdata.models import MemberProcurement
from apps.payments.models import MaitAISettlement, Payment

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
        username="settle-admin",
        password="a-long-enough-password",
        full_name="Admin",
        role=Role.ADMIN,
    )
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(admin).access_token}")
    return client


def _ai_deducted(mait, mpp, member, animal, straw, *, amount="100", when=None):
    when = when or timezone.make_aware(datetime.datetime(2026, 11, 5, 10, 0))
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


def _carrying_member(member):
    """Give ``member`` a ₹68 carry-forward: 1–10 Nov, 5 L / ₹40 → ₹32 after the ₹8 share,
    against a ₹100 AI the caller books — the same shape the unsettled export test uses."""
    MemberProcurement.objects.create(
        member=member,
        from_date=datetime.date(2026, 11, 1),
        to_date=datetime.date(2026, 11, 10),
        qty=5,
        amount=40,
    )


def _sheet(rows, *, code_header="Member code", amount_header="Outstanding balance"):
    """An .xlsx with a header row and ``rows`` of (member_code, amount), as Finance sends it."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.append([code_header, "Member name", amount_header])
    for code, amount in rows:
        sheet.append([str(code), "", amount])
    buffer = io.BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    buffer.name = "settled.xlsx"
    return buffer


def _upload(admin_client, rows, name="settled.xlsx"):
    sheet = _sheet(rows)
    sheet.name = name
    return admin_client.post(
        f"{BASE}/reports/unsettled/settlements/", {"file": sheet}, format="multipart"
    )


class TestUpload:
    def test_a_matched_row_is_recorded_and_credits_the_member(
        self, admin_client, mait, mpp, member, animal, stocked_mait
    ):
        _carrying_member(member)
        _ai_deducted(mait, mpp, member, animal, stocked_mait(1)[0])

        response = _upload(admin_client, [(member.member_code, 68)])

        assert response.status_code == 201
        body = response.json()
        assert body["rows"] == 1
        assert body["matched"] == 1
        assert body["unmatched"] == []
        row = MaitAISettlement.objects.get()
        assert row.member_id == member.id
        assert row.amount == Decimal("68")

    def test_a_code_matching_no_member_is_stored_but_credits_nobody(self, admin_client):
        response = _upload(admin_client, [("0000000000000001", 200)])

        assert response.status_code == 201
        body = response.json()
        assert body["matched"] == 0
        assert body["unmatched"] == ["0000000000000001"]
        row = MaitAISettlement.objects.get()
        assert row.member_id is None

    def test_reupload_of_the_same_filename_replaces_rather_than_doubles(self, admin_client, member):
        _upload(admin_client, [(member.member_code, 100)], name="oct.xlsx")
        _upload(admin_client, [(member.member_code, 150)], name="oct.xlsx")

        # One row, the second amount — not two rows summing to ₹250.
        row = MaitAISettlement.objects.get()
        assert row.amount == Decimal("150")

    def test_a_different_filename_accumulates(self, admin_client, member):
        _upload(admin_client, [(member.member_code, 100)], name="oct.xlsx")
        _upload(admin_client, [(member.member_code, 150)], name="nov.xlsx")

        assert MaitAISettlement.objects.filter(member=member).count() == 2

    def test_a_sheet_without_the_columns_is_refused(self, admin_client):
        workbook = Workbook()
        workbook.active.append(["something", "else"])
        buffer = io.BytesIO()
        workbook.save(buffer)
        buffer.seek(0)
        buffer.name = "wrong.xlsx"

        response = admin_client.post(
            f"{BASE}/reports/unsettled/settlements/", {"file": buffer}, format="multipart"
        )
        assert response.status_code == 400


class TestDropsOffUnsettled:
    def test_a_fully_settled_member_leaves_the_unsettled_export(
        self, admin_client, mait, mpp, member, animal, stocked_mait
    ):
        _carrying_member(member)
        _ai_deducted(mait, mpp, member, animal, stocked_mait(1)[0])

        # Before: she is the one row on the export.
        before = load_workbook(io.BytesIO(admin_client.get(f"{BASE}/reports/unsettled/").content))
        assert len(list(before.active.iter_rows(values_only=True))) == 2  # header + her

        _upload(admin_client, [(member.member_code, 68)])

        # After: header only.
        after = load_workbook(io.BytesIO(admin_client.get(f"{BASE}/reports/unsettled/").content))
        assert len(list(after.active.iter_rows(values_only=True))) == 1

    def test_a_partial_settlement_leaves_the_remainder_owing(
        self, admin_client, mait, mpp, member, animal, stocked_mait
    ):
        _carrying_member(member)
        _ai_deducted(mait, mpp, member, animal, stocked_mait(1)[0])

        _upload(admin_client, [(member.member_code, 40)])  # of the ₹68 owed

        sheet = load_workbook(io.BytesIO(admin_client.get(f"{BASE}/reports/unsettled/").content))
        rows = list(sheet.active.iter_rows(values_only=True))
        header, body = rows[0], rows[1:]
        assert len(body) == 1
        row = dict(zip(header, body[0], strict=False))
        assert row["Member code"] == member.member_code
        # 68 - 40 settled from the MAIT = 28 still owed.
        assert float(row["Outstanding balance"]) == pytest.approx(28.0, abs=0.5)

    def test_the_settled_list_export_carries_the_settled_rows(
        self, admin_client, mait, mpp, member, animal, stocked_mait
    ):
        _carrying_member(member)
        _ai_deducted(mait, mpp, member, animal, stocked_mait(1)[0])
        _upload(admin_client, [(member.member_code, 68)])

        response = admin_client.get(f"{BASE}/reports/unsettled/settlements/export/")
        assert response.status_code == 200
        sheet = load_workbook(io.BytesIO(response.content)).active
        rows = list(sheet.iter_rows(values_only=True))
        header, body = rows[0], rows[1:]
        assert "Settled amount" in header
        assert len(body) == 1
        row = dict(zip(header, body[0], strict=False))
        assert row["Member code"] == member.member_code
        assert float(row["Settled amount"]) == pytest.approx(68.0, abs=0.5)
        assert row["Matched member"] == "Yes"


class TestPaymentSummaryUntouched:
    """The trap: settling from the MAIT payment must not make the Payment Summary credit the
    held-back commission back to the MAIT — that reads the milk balance raw, on purpose."""

    def test_unsettled_event_ids_still_sees_a_mait_settled_ai(
        self, admin_client, mait, mpp, member, animal, stocked_mait
    ):
        from apps.payments.payment_summary import unsettled_event_ids

        _carrying_member(member)
        event = _ai_deducted(mait, mpp, member, animal, stocked_mait(1)[0])

        assert event.id in unsettled_event_ids()  # owed by milk before any settlement

        _upload(admin_client, [(member.member_code, 68)])

        # Still owed as far as the member's *milk* is concerned — the MAIT recovered it, she has
        # not. The Payment Summary must keep seeing it, or it would credit the commission back.
        assert event.id in unsettled_event_ids()

    def test_office_view_drops_her_while_the_raw_ledger_keeps_her(
        self, admin_client, mait, mpp, member, animal, stocked_mait
    ):
        from apps.dashboard.exception_details import (
            office_unsettled_ledgers,
            unsettled_ai_ledgers,
        )

        _carrying_member(member)
        _ai_deducted(mait, mpp, member, animal, stocked_mait(1)[0])
        _upload(admin_client, [(member.member_code, 68)])

        assert member.id in unsettled_ai_ledgers()  # raw milk ledger: still owed
        assert member.id not in office_unsettled_ledgers()  # office view: settled
