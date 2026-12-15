"""
What one insemination costs (SRS §6.5).

The price is admin data, never a constant in a build. It lives on the breed, alongside the
labels and the ordering, and it is set from the portal — so a dairy that changes what it
charges changes it in one place and every handset picks it up on the next request.

**Two prices, one service.** A member is charged one rate and a non-member another, because
they are settled in different worlds: a member's is taken out of a milk payment the dairy
already owes her, a non-member's is cash handed to a Mait in a yard. Keeping them apart is
what lets the dairy price them apart, which it does.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.conf import settings

from apps.animals.models import BreedConfig
from apps.pregnancy.models import PregnancyRate


def sex_sorted_member_rate() -> Decimal:
    """The flat member charge for sex-sorted (sexed) semen (``settings.SEX_SORTED_MEMBER_RATE``).

    A premium priced apart from the ordinary breed rate. Read through a helper so a malformed
    override cannot take the pricing path down — it falls back to ₹500 rather than raising.
    """
    try:
        rate = Decimal(str(settings.SEX_SORTED_MEMBER_RATE))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("500.00")
    return rate if rate > 0 else Decimal("500.00")


def price_for(*, breed: str, animal_type: str, owner_type: str) -> Decimal | None:
    """
    The rate for this insemination, or ``None`` when nobody has set one.

    ``None`` is not zero. A rate the administrator has never entered must not reach a farmer
    as "free" — the app says the service is chargeable without naming a figure, and the
    dairy's back office is the one that has to fill the gap.
    """
    # Keyed on the straw's breed, and only *preferring* the animal's species — the rate belongs
    # to the semen, not to the cow it goes into. Keying on the animal's species left a buffalo
    # straw used on a cow with no price at all: there is no COW/MURRAH row to find, and the
    # screen told a Mait the breed was unpriced when the dairy had priced it perfectly well.
    candidates = BreedConfig.objects.filter(code=(breed or "").strip().upper())
    config = (
        candidates.filter(animal_type=animal_type).order_by("-is_active").first()
        or candidates.order_by("-is_active").first()
    )
    if config is None:
        return None

    # Sex-sorted semen is a premium a member pays a flat rate for, whatever this breed's own
    # `rate` is — the ordinary breed rate prices conventional straws, and a sexed straw of the
    # same breed costs more. A non-member still pays the breed's cash rate: the sexed premium is
    # a milk-deduction arrangement that does not apply to a yard payment.
    if owner_type == "member" and config.is_sex_sorted:
        return sex_sorted_member_rate()

    rate = config.rate if owner_type == "member" else config.non_member_rate
    return rate if rate and rate > 0 else None


def pd_price_for(*, owner_type: str) -> Decimal | None:
    """
    What a pregnancy diagnosis costs this owner, or ``None`` when nobody has set a rate.

    Flat, not per breed: an insemination's price follows the straw, and this one follows the
    visit. Otherwise it obeys the same two rules as `price_for` — a member and a non-member are
    quoted apart because they settle in different worlds, and an unset rate is `None` rather
    than zero so it can never reach a farmer as "free".
    """
    config = PregnancyRate.objects.filter(service=PregnancyRate.Service.PREGNANCY_DIAGNOSIS).first()
    return config.for_owner(owner_type) if config else None
