"""A zonal manager moves semen from one location to another, or hands it to a Mait."""

from __future__ import annotations

import pytest

from apps.inventory.models import MaitInventory, ProductType
from apps.stores.models import Store, StoreStock
from apps.zonal.tests.test_zonal_app import auth, network, office_account  # noqa: F401

pytestmark = pytest.mark.django_db

TRANSFER = "/api/v1/zonal/transfer/"


@pytest.fixture
def second_depot(network):  # noqa: F811
    """Another depot in the Ayodhya zone, empty of straws."""
    zone = network["AYODHYA"]["zone"]
    store = Store.objects.create(code="AYO2", name="Ayodhya east depot", zone=zone)
    return store


def on_hand(store, breed="MURRAH") -> int:
    row = StoreStock.objects.filter(
        store=store, product_type=ProductType.STRAW, breed=breed
    ).first()
    return row.qty_on_hand if row else 0


def test_moves_straws_between_two_depots_in_the_zone(network, second_depot):  # noqa: F811
    manager = office_account("ayodhya-manager", zone=network["AYODHYA"]["zone"])
    source = network["AYODHYA"]["store"]
    response = auth(manager).post(
        TRANSFER,
        {"from_store_id": source.id, "to_store_id": second_depot.id, "breed": "murrah", "qty": 10},
        format="json",
    )
    assert response.status_code == 201, response.content
    assert on_hand(source) == 30
    assert on_hand(second_depot) == 10


def test_gives_straws_to_a_mait_in_the_zone(network):  # noqa: F811
    manager = office_account("ayodhya-manager", zone=network["AYODHYA"]["zone"])
    source = network["AYODHYA"]["store"]
    mait = network["AYODHYA"]["mait"]
    response = auth(manager).post(
        TRANSFER,
        {"from_store_id": source.id, "to_mait_id": mait.id, "breed": "MURRAH", "qty": 3},
        format="json",
    )
    assert response.status_code == 201, response.content
    assert on_hand(source) == 37
    held = sum(
        MaitInventory.objects.filter(mait=mait, product_type=ProductType.STRAW).values_list(
            "qty_available", flat=True
        )
    )
    assert held == 3


def test_cannot_send_more_than_is_available(network, second_depot):  # noqa: F811
    manager = office_account("ayodhya-manager", zone=network["AYODHYA"]["zone"])
    source = network["AYODHYA"]["store"]
    response = auth(manager).post(
        TRANSFER,
        {"from_store_id": source.id, "to_store_id": second_depot.id, "breed": "MURRAH", "qty": 41},
        format="json",
    )
    assert response.status_code == 400
    assert on_hand(source) == 40


def test_cannot_touch_another_zones_depot(network):  # noqa: F811
    manager = office_account("ayodhya-manager", zone=network["AYODHYA"]["zone"])
    response = auth(manager).post(
        TRANSFER,
        {
            "from_store_id": network["BAHRAICH"]["store"].id,
            "to_store_id": network["AYODHYA"]["store"].id,
            "breed": "MURRAH",
            "qty": 1,
        },
        format="json",
    )
    assert response.status_code == 404
