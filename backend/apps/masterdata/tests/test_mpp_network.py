"""
The Mait editor's MPP picker searches every zone (`/mpp/?network=1`).

A zonal account's directory is its own zone. But the editor on the Maits and Assignment
screens hands coverage across zone boundaries — and saves any code — so its picker must find
an MPP anywhere and say who holds it, the way a Super Admin sees it. Only for an account that
assigns, and never for a Mait.
"""

from __future__ import annotations

import pytest
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import PortalSection, Role, User
from apps.masterdata.models import Zone, ZonePlant
from conftest import MaitFactory, MPPFactory

pytestmark = pytest.mark.django_db

URL = "/api/v1/mpp/"


def auth(user) -> APIClient:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")
    return client


@pytest.fixture
def world(db):
    zones = {}
    for code, plant in (("AYODHYA", "1101"), ("BAHRAICH", "2202")):
        zone = Zone.objects.create(code=code, name=f"{code.title()} Zone")
        ZonePlant.objects.create(zone=zone, plant_code=plant, plant_name=f"{code} BMC")
        mait = MaitFactory(name=f"{code.title()} Mait")
        mpp = MPPFactory(mait=mait, plant_code=plant, mpp_code=f"01{plant}", mpp_name=code)
        zones[code] = {"zone": zone, "mait": mait, "mpp": mpp}
    return zones


def zonal(world, sections, role=Role.NORMAL_USER) -> User:
    user = User.objects.create_user(
        username="bahraich",
        password="a-long-enough-password",
        full_name="Bahraich Doctor",
        role=role,
        portal_sections=list(sections),
    )
    user.zones.add(world["BAHRAICH"]["zone"])
    return user


def codes(response) -> list[str]:
    return [row["mpp_code"] for row in response.json()["results"]]


def test_the_editor_finds_another_zones_mpp_and_its_holder(world):
    user = zonal(world, [PortalSection.MAITS])
    ayodhya = world["AYODHYA"]["mpp"]

    response = auth(user).get(URL, {"search": ayodhya.mpp_code, "network": 1})

    assert codes(response) == [ayodhya.mpp_code]
    assert response.json()["results"][0]["mait_name"] == "Ayodhya Mait"


def test_assignment_section_is_enough(world):
    user = zonal(world, [PortalSection.ASSIGNMENTS])
    response = auth(user).get(URL, {"search": world["AYODHYA"]["mpp"].mpp_code, "network": 1})
    assert codes(response) == [world["AYODHYA"]["mpp"].mpp_code]


def test_without_network_the_directory_stays_the_zone(world):
    user = zonal(world, [PortalSection.MAITS, PortalSection.MPPS])
    response = auth(user).get(URL)
    assert codes(response) == [world["BAHRAICH"]["mpp"].mpp_code]


def test_an_account_that_does_not_assign_stays_in_its_zone(world):
    user = zonal(world, [PortalSection.MPPS])
    response = auth(user).get(URL, {"network": 1})
    assert codes(response) == [world["BAHRAICH"]["mpp"].mpp_code]


def test_a_mait_never_widens_past_their_own(world):
    mait = world["BAHRAICH"]["mait"]
    response = auth(mait.user).get(URL, {"network": 1})
    assert codes(response) == [world["BAHRAICH"]["mpp"].mpp_code]
