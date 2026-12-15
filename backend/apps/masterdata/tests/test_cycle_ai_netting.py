"""
Eligibility reads the latest open decadal cycle, net of the AI already drawn against its milk.

A member's AI charge is recovered from the milk payment of the cycle it was taken in (a ``DEDUCT``
payment). So once she has drawn a code this cycle, that ₹100 is milk credit already spent, and the
figure the next decision reads is the cycle's milk minus it. These run that end to end against real
AI events and a priced breed — the pure arithmetic lives in ``test_open_cycle_eligibility``.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.ai_events.models import AIEvent
from apps.animals.models import AnimalType, BreedConfig
from apps.masterdata.models import MemberProcurement
from apps.masterdata.procurement import eligibility_for
from apps.payments.models import Payment

pytestmark = pytest.mark.django_db

# A fixed month so the test does not depend on the day it runs: cycle 2 is the 11th–20th.
CYCLE2_DAY = datetime.date(2026, 11, 12)
CYCLE1_DAY = datetime.date(2026, 11, 5)


def _priced_breed():
    BreedConfig.objects.create(
        animal_type=AnimalType.COW, code="GIR", name="Gir", rate=100, non_member_rate=450
    )


def _cycle2_procurement(member, amount="1900", qty="30"):
    """₹amount poured in the running cycle (11th–12th), making that the member's latest cycle."""
    return MemberProcurement.objects.create(
        member=member,
        from_date=datetime.date(2026, 11, 11),
        to_date=CYCLE2_DAY,
        qty=Decimal(qty),
        amount=Decimal(amount),
    )


def _completed_deduct_ai(mait, mpp, member, animal, straw, day, amount="100", mode=None):
    when = timezone.make_aware(datetime.datetime(day.year, day.month, day.day, 10, 0))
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
    mode = mode or Payment.Mode.DEDUCTION
    otp = (
        {
            "member_otp_verified": True,
            "member_otp_verified_at": when,
            "cod_otp_verified": True,
            "cod_otp_verified_at": when,
        }
        if mode == Payment.Mode.COD
        else {}
    )
    Payment.objects.create(
        ai_event=event,
        amount=Decimal(amount),
        mode=mode,
        status=Payment.Status.VERIFIED,
        **otp,
    )
    return event


def test_an_ai_taken_this_cycle_is_netted_off(mait, mpp, member, animal, stocked_mait):
    _priced_breed()
    _cycle2_procurement(member, amount="1900")
    _completed_deduct_ai(mait, mpp, member, animal, stocked_mait(1)[0], CYCLE2_DAY)

    decision = eligibility_for(member)

    # 1900 poured over 30 L → share 30 × 1.60 = 48 off first, then the 100 drawn: 1752 left.
    assert decision.share == Decimal("48.00")
    assert decision.amount == Decimal("1752")
    assert decision.eligible is True


def test_an_ai_from_an_earlier_cycle_is_not_netted(mait, mpp, member, animal, stocked_mait):
    # The ₹100 drawn back on the 5th belongs to cycle 1, which is being paid out on its own. It
    # must not come off cycle 2's fresh milk.
    _priced_breed()
    _cycle2_procurement(member, amount="1900")
    _completed_deduct_ai(mait, mpp, member, animal, stocked_mait(1)[0], CYCLE1_DAY)

    decision = eligibility_for(member)

    assert decision.amount == Decimal("1852")  # 1900 − 48 share; the earlier-cycle AI is not netted


def test_a_cash_ai_does_not_touch_milk_credit(mait, mpp, member, animal, stocked_mait):
    # A COD charge is paid in the yard, not recovered from milk, so it leaves the cycle's credit
    # whole even when it falls inside the window.
    _priced_breed()
    _cycle2_procurement(member, amount="1900")
    _completed_deduct_ai(
        mait, mpp, member, animal, stocked_mait(1)[0], CYCLE2_DAY, mode=Payment.Mode.COD
    )

    decision = eligibility_for(member)

    assert decision.amount == Decimal("1852")  # 1900 − 48 share; a COD charge never touches milk


def test_procurement_cycles_show_ai_taken_and_available(mait, mpp, member, animal, stocked_mait):
    # The history endpoint's data: the current cycle reports the AI drawn from it and the credit
    # left; an earlier cycle's AI does not touch it.
    from apps.masterdata.procurement import procurement_cycles

    _priced_breed()
    _cycle2_procurement(member, amount="1900")
    _completed_deduct_ai(mait, mpp, member, animal, stocked_mait(1)[0], CYCLE2_DAY)
    _completed_deduct_ai(mait, mpp, member, animal, stocked_mait(1)[0], CYCLE1_DAY)

    cycles = procurement_cycles(member)
    current = cycles[0]

    assert current["is_current"] is True
    assert current["from_date"] == "2026-11-11"
    assert current["ai_taken"] == "100.00"
    assert current["share"] == "48.00"  # 30 L × ₹1.60, recovered before the AI
    assert current["available"] == "1752.00"  # (1900 − 48 share) − 100 drawn this cycle


def test_drawing_down_the_whole_cycle_makes_her_ineligible(mait, mpp, member, animal, stocked_mait):
    # Poured only ₹120 this cycle and already drew ₹100: ₹20 left, under the ₹100 bar.
    _priced_breed()
    _cycle2_procurement(member, amount="120", qty="2")
    _completed_deduct_ai(mait, mpp, member, animal, stocked_mait(1)[0], CYCLE2_DAY)

    decision = eligibility_for(member)

    # 120 over 2 L → share 3.20, credit 116.80, minus the 100 drawn = 16.80, under the ₹100 bar.
    assert decision.amount == Decimal("16.80")
    assert decision.eligible is False
