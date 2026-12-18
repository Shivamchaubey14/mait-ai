"""Maits screen → "Export Maits with mapped MPPs": the workbook, its filters and its gate."""

from __future__ import annotations

import io

import pytest
from openpyxl import load_workbook
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import PortalSection, Role, User
from apps.core.models import AuditLog
from apps.masterdata.models import MPP, Mait

pytestmark = pytest.mark.django_db

URL = "/api/v1/admin/users/maits-export/"


def auth(user):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")
    return client


@pytest.fixture
def admin_client(db):
    return auth(
        User.objects.create_user(
            username="admin-export",
            password="a-long-enough-password",
            full_name="Admin",
            role=Role.ADMIN,
        )
    )


@pytest.fixture
def roster(db):
    two = Mait.objects.create(
        sahayak_vendor_code="5500000001",
        name="Asha Devi",
        mobile_no="9876543210",
        user=User.objects.create_user(username="mait-asha", full_name="Asha", role=Role.MAIT),
    )
    MPP.objects.create(
        mpp_code="001302", mpp_name="Rampur", plant_code="1102", plant_name="Lucknow", mait=two
    )
    MPP.objects.create(mpp_code="001303", mpp_name="Sitapur", mait=two, is_active=False)
    none = Mait.objects.create(
        sahayak_vendor_code="5500000002", name="Bina Kumari", mobile_no="9876500000"
    )
    retired = Mait.objects.create(sahayak_vendor_code="RET-1", name="Old Sahayak", is_active=False)
    return two, none, retired


def sheets(response):
    assert response.status_code == 200, response.content[:300]
    assert response["Content-Type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert "maits-with-mpps-" in response["Content-Disposition"]
    book = load_workbook(io.BytesIO(response.content))
    return book["Maits & MPPs"], book["Maits"]


def rows(sheet):
    return [list(r) for r in sheet.iter_rows(min_row=3, values_only=True)]


class TestExport:
    def test_one_row_per_mait_and_mpp_with_codes_as_text(self, admin_client, roster):
        pairs, _summary = sheets(admin_client.get(URL))

        header = [c.value for c in pairs[2]]
        assert header[:3] == ["Mait code", "Mait name", "Mobile"]
        data = rows(pairs)
        asha = [r for r in data if r[1] == "Asha Devi"]
        assert [r[5] for r in asha] == ["001302", "001303"], "active first, zeros kept"
        assert asha[0][7] == "1102" and asha[0][8] == "Lucknow"
        assert asha[0][3] == "Active" and asha[1][9] == "Deactivated"
        assert pairs["F3"].number_format == "@"
        assert pairs["C3"].number_format == "@"

    def test_a_mait_with_no_mpp_still_gets_a_row(self, admin_client, roster):
        pairs, _summary = sheets(admin_client.get(URL))
        bina = [r for r in rows(pairs) if r[1] == "Bina Kumari"]
        assert len(bina) == 1
        assert bina[0][3] == "Not activated"
        assert bina[0][5] in ("", None) and bina[0][9] == "No MPP mapped"

    def test_the_summary_sheet_counts_and_lists(self, admin_client, roster):
        _pairs, summary = sheets(admin_client.get(URL))
        asha = next(r for r in rows(summary) if r[1] == "Asha Devi")
        assert asha[5] == 1 and asha[6] == 2
        assert asha[7] == "001302, 001303"

    def test_retired_maits_are_left_out_like_on_the_screen(self, admin_client, roster):
        _pairs, summary = sheets(admin_client.get(URL))
        assert "Old Sahayak" not in [r[1] for r in rows(summary)]
        _pairs, summary = sheets(admin_client.get(URL + "?include_retired=true"))
        assert "Old Sahayak" in [r[1] for r in rows(summary)]

    def test_the_screens_filters_apply(self, admin_client, roster):
        _pairs, summary = sheets(admin_client.get(URL + "?search=asha"))
        assert [r[1] for r in rows(summary)] == ["Asha Devi"]
        _pairs, summary = sheets(admin_client.get(URL + "?activated=false"))
        assert [r[1] for r in rows(summary)] == ["Bina Kumari"]
        _pairs, summary = sheets(admin_client.get(URL + "?mpp=001302"))
        assert [r[1] for r in rows(summary)] == ["Asha Devi"]

    def test_every_export_is_audited(self, admin_client, roster):
        admin_client.get(URL + "?search=asha")
        entry = AuditLog.objects.get(entity_type="mait_export")
        assert entry.meta_json["rows"] == 1
        assert entry.meta_json["filters"] == {"search": "asha"}

    def test_the_maits_section_reaches_it_and_others_do_not(self, roster):
        maits_only = User.objects.create_user(
            username="maits-desk",
            password="a-long-enough-password",
            full_name="Maits desk",
            role=Role.ADMIN,
            portal_sections=[PortalSection.MAITS],
        )
        rates_only = User.objects.create_user(
            username="rates-desk",
            password="a-long-enough-password",
            full_name="Rates desk",
            role=Role.ADMIN,
            portal_sections=[PortalSection.RATES],
        )
        assert auth(maits_only).get(URL).status_code == 200
        assert auth(rates_only).get(URL).status_code == 403
        mait_user = roster[0].user
        assert auth(mait_user).get(URL).status_code == 403
