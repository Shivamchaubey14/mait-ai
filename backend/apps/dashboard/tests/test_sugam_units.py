"""SUGAM demand lines: conventional AI as whole ₹100 units on 0662; sex-sorted AI on its own
product, AI Services Sex Sorted Semen (701), one line per dose at the full rate."""

from decimal import Decimal

from django.test import override_settings

from apps.dashboard.reports import SUGAM_PRODUCT_CODE, _sugam_line


def test_a_conventional_ai_is_one_unit():
    assert _sugam_line(Decimal("100"), 1, False) == ("AI", SUGAM_PRODUCT_CODE, 1, Decimal("100"))


def test_a_sex_sorted_ai_is_its_own_product_by_default():
    assert _sugam_line(Decimal("500"), 1, True) == (
        "AI Services Sex Sorted Semen", "701", 1, Decimal("500")
    )


@override_settings(SUGAM_SEX_SORTED_PRODUCT_CODE="")
def test_with_the_sexed_product_off_a_sex_sorted_ai_is_five_units_on_the_same_code():
    assert _sugam_line(Decimal("500"), 1, True) == ("AI", SUGAM_PRODUCT_CODE, 5, Decimal("100"))


def test_two_doses_are_two_units():
    assert _sugam_line(Decimal("200"), 2, False)[2:] == (2, Decimal("100"))


def test_an_amount_off_the_unit_keeps_dose_and_per_dose_rate():
    assert _sugam_line(Decimal("250"), 1, False)[2:] == (1, Decimal("250"))


def test_no_amount_falls_back_to_doses():
    assert _sugam_line(None, 1, False)[2:] == (1, None)


@override_settings(SUGAM_SEX_SORTED_PRODUCT_CODE="0999", SUGAM_SEX_SORTED_PRODUCT_NAME="AI SEXED")
def test_a_dedicated_sexed_material_gets_its_own_line_at_full_rate():
    assert _sugam_line(Decimal("500"), 1, True) == ("AI SEXED", "0999", 1, Decimal("500"))
    # A conventional AI is unaffected by the new material.
    assert _sugam_line(Decimal("100"), 1, False)[1] == SUGAM_PRODUCT_CODE
