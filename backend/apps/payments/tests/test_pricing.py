"""What one insemination costs (SRS §6.5), and the sex-sorted premium on top of it.

Conventional straws are priced off the breed's own rate. Sex-sorted (sexed) semen is a premium
a member pays a flat ₹500 for — whatever that breed's rate is — because it is a dearer service,
not a dearer breed. A non-member pays the breed's cash rate either way: the sexed premium is a
milk-deduction arrangement and there is no milk payout to deduct a walk-in's charge from.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from apps.animals.models import AnimalType, BreedConfig
from apps.payments.pricing import price_for

pytestmark = pytest.mark.django_db


def _breed(code="GIR", *, rate="100", non_member_rate="150", sexed=False, animal=AnimalType.COW):
    return BreedConfig.objects.create(
        animal_type=animal,
        code=code,
        name=code.title(),
        rate=Decimal(rate),
        non_member_rate=Decimal(non_member_rate),
        is_sex_sorted=sexed,
    )


def test_a_conventional_member_straw_is_the_breed_rate():
    _breed(rate="100")
    assert price_for(breed="GIR", animal_type=AnimalType.COW, owner_type="member") == Decimal("100")


def test_a_sexed_member_straw_is_the_flat_500_premium():
    # The breed is priced ₹120 conventionally, but sexed semen of it costs the flat premium.
    _breed(code="GIRSX", rate="120", sexed=True)
    assert price_for(breed="GIRSX", animal_type=AnimalType.COW, owner_type="member") == Decimal(
        "500.00"
    )


def test_a_sexed_breed_with_no_rate_still_charges_the_premium():
    # rate left at 0 (unpriced) — the override does not depend on the breed carrying a rate.
    _breed(code="SXONLY", rate="0", sexed=True)
    assert price_for(breed="SXONLY", animal_type=AnimalType.COW, owner_type="member") == Decimal(
        "500.00"
    )


def test_a_non_member_pays_the_cash_rate_even_for_sexed():
    _breed(code="GIRSX", rate="120", non_member_rate="150", sexed=True)
    # The sexed premium is a milk deduction; a walk-in has no milk payout, so she pays the breed's
    # non-member cash rate like any other straw.
    assert price_for(
        breed="GIRSX", animal_type=AnimalType.COW, owner_type="non_member"
    ) == Decimal("150")


def test_the_premium_follows_the_setting(settings):
    settings.SEX_SORTED_MEMBER_RATE = "650.00"
    _breed(code="GIRSX", sexed=True)
    assert price_for(breed="GIRSX", animal_type=AnimalType.COW, owner_type="member") == Decimal(
        "650.00"
    )
