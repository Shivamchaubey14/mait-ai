"""
The zonal manager's coverage map and number corrections (``apps.zonal.coverage``).

What is held still here: a manager — Admin *or* Normal User — sees every point in their own
zone with the Mait it is mapped to, can take a point off a Mait, can correct a Mait's and a
member's number, and none of it reaches one inch past the zone.
"""

from __future__ import annotations

import pytest
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import Role, User
from apps.core.models import AuditLog
from apps.masterdata.models import MPP, Member, Zone, ZonePlant
from conftest import MaitFactory, MemberFactory, MPPFactory

pytestmark = pytest.mark.django_db

MPPS = "/api/v1/zonal/mpps/"


def auth(user) -> APIClient:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")
    return client


def manager(username, zone, role=Role.NORMAL_USER) -> User:
    user = User.objects.create_user(
        username=username,
        password="a-long-enough-password",
        full_name=username.title(),
        role=role,
        portal_sections=[],
    )
    user.zones.add(zone)
    return user


@pytest.fixture
def zones(db):
    built = {}
    for code, plant in (("AYODHYA", "1101"), ("BAHRAICH", "2202")):
        zone = Zone.objects.create(code=code, name=f"{code.title()} Zone")
        ZonePlant.objects.create(zone=zone, plant_code=plant, plant_name=f"{code} BMC")
        mait = MaitFactory(name=f"{code.title()} Mait")
        held = MPPFactory(mait=mait, plant_code=plant, mpp_name=f"{code} HELD")
        free = MPPFactory(mait=None, plant_code=plant, mpp_name=f"{code} FREE")
        blocked_mait = MaitFactory(name=f"{code.title()} Waiting", user=None)
        blocked = MPPFactory(mait=blocked_mait, plant_code=plant, mpp_name=f"{code} BLOCKED")
        member = MemberFactory(mpp=held, member_name=f"{code.title()} Farmer")
        built[code] = {
            "zone": zone,
            "mait": mait,
            "held": held,
            "free": free,
            "blocked": blocked,
            "member": member,
        }
    return built


class TestTheMap:
    def test_a_normal_user_manager_sees_their_zone_mapped(self, zones):
        body = auth(manager("zonal", zones["AYODHYA"]["zone"])).get(MPPS).json()

        assert body["count"] == 3
        assert body["summary"] == {"total": 3, "unassigned": 1, "blocked": 1}
        by_code = {row["mpp_code"]: row for row in body["results"]}
        held = by_code[zones["AYODHYA"]["held"].mpp_code]
        assert held["mait"]["name"] == "Ayodhya Mait"
        assert held["mait"]["activated"] is True
        assert held["member_count"] == 1
        assert by_code[zones["AYODHYA"]["free"].mpp_code]["mait"] is None
        # Nothing of the other zone.
        assert zones["BAHRAICH"]["held"].mpp_code not in by_code

    def test_filters_and_search(self, zones):
        client = auth(manager("zonal", zones["AYODHYA"]["zone"]))
        free = client.get(MPPS, {"filter": "unassigned"}).json()
        assert [row["mpp_code"] for row in free["results"]] == [zones["AYODHYA"]["free"].mpp_code]
        # The chips keep the zone's counts whatever the filter.
        assert free["summary"]["total"] == 3

        blocked = client.get(MPPS, {"filter": "blocked"}).json()
        assert [row["mpp_code"] for row in blocked["results"]] == [
            zones["AYODHYA"]["blocked"].mpp_code
        ]

        by_holder = client.get(MPPS, {"q": "Ayodhya Mait"}).json()
        assert [row["mpp_code"] for row in by_holder["results"]] == [
            zones["AYODHYA"]["held"].mpp_code
        ]

    def test_a_point_carries_its_members_and_numbers(self, zones):
        client = auth(manager("zonal", zones["AYODHYA"]["zone"]))
        held = zones["AYODHYA"]["held"]
        body = client.get(f"{MPPS}{held.mpp_code}/").json()
        assert (
            body["mpp"]["mait"]["sahayak_vendor_code"]
            == zones["AYODHYA"]["mait"].sahayak_vendor_code
        )
        assert [m["member_code"] for m in body["members"]] == [
            zones["AYODHYA"]["member"].member_code
        ]
        assert body["members"][0]["mobile_no"] == zones["AYODHYA"]["member"].mobile_no

    def test_another_zones_point_is_not_found(self, zones):
        client = auth(manager("zonal", zones["AYODHYA"]["zone"]))
        assert client.get(f"{MPPS}{zones['BAHRAICH']['held'].mpp_code}/").status_code == 404

    def test_a_head_office_account_without_a_zone_is_refused(self, zones):
        office = User.objects.create_user(
            username="office", password="a-long-enough-password", full_name="O", role=Role.ADMIN
        )
        assert auth(office).get(MPPS).status_code == 403


class TestUnassign:
    def test_a_manager_takes_a_point_off_its_mait(self, zones):
        held = zones["AYODHYA"]["held"]
        response = auth(manager("zonal", zones["AYODHYA"]["zone"])).post(
            f"{MPPS}{held.mpp_code}/unassign/"
        )
        assert response.status_code == 200
        assert response.json()["moved_from"]["name"] == "Ayodhya Mait"
        held.refresh_from_db()
        assert held.mait_id is None
        assert AuditLog.objects.filter(entity_type="mpp", entity_id=str(held.id)).exists()

    def test_twice_is_not_an_error(self, zones):
        free = zones["AYODHYA"]["free"]
        body = (
            auth(manager("zonal", zones["AYODHYA"]["zone"]))
            .post(f"{MPPS}{free.mpp_code}/unassign/")
            .json()
        )
        assert body["already_unassigned"] is True

    def test_another_zones_point_is_left_alone(self, zones):
        held = zones["BAHRAICH"]["held"]
        response = auth(manager("zonal", zones["AYODHYA"]["zone"])).post(
            f"{MPPS}{held.mpp_code}/unassign/"
        )
        assert response.status_code == 404
        held.refresh_from_db()
        assert held.mait_id is not None


class TestMaitMobile:
    def url(self, mait):
        return f"/api/v1/zonal/maits/{mait.sahayak_vendor_code}/mobile/"

    def test_a_manager_corrects_a_mait_number(self, zones):
        mait = zones["AYODHYA"]["mait"]
        response = auth(manager("zonal", zones["AYODHYA"]["zone"])).post(
            self.url(mait), {"mobile_no": "+91 99887 76655", "expected_mobile": mait.mobile_no}
        )
        assert response.status_code == 200, response.data
        mait.refresh_from_db()
        assert mait.mobile_no == "9988776655"
        assert AuditLog.objects.filter(entity_type="mait", entity_id=str(mait.id)).exists()

    def test_a_malformed_or_taken_number_is_refused(self, zones):
        client = auth(manager("zonal", zones["AYODHYA"]["zone"]))
        mait = zones["AYODHYA"]["mait"]
        assert client.post(self.url(mait), {"mobile_no": "12345"}).status_code == 400
        taken = zones["BAHRAICH"]["mait"].mobile_no
        assert client.post(self.url(mait), {"mobile_no": taken}).status_code == 400

    def test_a_stale_screen_is_refused(self, zones):
        mait = zones["AYODHYA"]["mait"]
        response = auth(manager("zonal", zones["AYODHYA"]["zone"])).post(
            self.url(mait), {"mobile_no": "9988776655", "expected_mobile": "9000000000"}
        )
        assert response.status_code == 409

    def test_a_mait_outside_the_zone_is_not_found(self, zones):
        response = auth(manager("zonal", zones["AYODHYA"]["zone"])).post(
            self.url(zones["BAHRAICH"]["mait"]), {"mobile_no": "9988776655"}
        )
        assert response.status_code == 404


class TestMemberMobile:
    def url(self, member):
        return f"/api/v1/zonal/members/{member.member_code}/mobile/"

    def test_a_manager_corrects_a_member_number(self, zones):
        member = zones["AYODHYA"]["member"]
        response = auth(manager("zonal", zones["AYODHYA"]["zone"])).post(
            self.url(member),
            {
                "mobile_no": "9123456780",
                "reason": "Farmer rang the zonal doctor",
                "expected_mobile": member.mobile_no,
            },
        )
        assert response.status_code == 200, response.data
        member.refresh_from_db()
        assert member.mobile_no == "9123456780"
        assert member.mobile_source == Member.MobileSource.OFFICE

    def test_a_reason_is_required(self, zones):
        response = auth(manager("zonal", zones["AYODHYA"]["zone"])).post(
            self.url(zones["AYODHYA"]["member"]), {"mobile_no": "9123456780", "reason": ""}
        )
        assert response.status_code == 400

    def test_a_member_outside_the_zone_is_not_found(self, zones):
        response = auth(manager("zonal", zones["AYODHYA"]["zone"])).post(
            self.url(zones["BAHRAICH"]["member"]),
            {"mobile_no": "9123456780", "reason": "Farmer rang"},
        )
        assert response.status_code == 404
        assert MPP.objects.count() == 6
