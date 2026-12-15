"""
Eligibility follows the latest *open* cycle, not milk already paid against.

A cycle settles when its final payment (the SAP ZRPAYTM) is uploaded — its AI charges were
recovered from that milk, so it must not qualify a member for a *new* insemination. These pin the
rule down on the figures directly (no DB): the latest open cycle is summed, a settled cycle is
dropped, and a daily sheet sitting beside a ZRPAYTM for the same window is never double-counted.
"""

from __future__ import annotations

import datetime
from decimal import Decimal
from types import SimpleNamespace

from apps.masterdata.procurement import (
    _cycle_bounds,
    _ledger_from,
    carried_into,
    current_cycle_window,
    decide_from_periods,
    estimated_share,
    open_cycle_amount,
    open_cycle_qty,
)


def _p(year, month, day, amount, is_final=False):
    """A stand-in procurement period: what `open_cycle_amount` reads off a row."""
    return SimpleNamespace(
        to_date=datetime.date(year, month, day),
        from_date=datetime.date(year, month, day),
        amount=Decimal(str(amount)),
        qty=Decimal("0"),
        is_final=is_final,
    )


def _w(month, from_day, to_day, amount, qty, is_final=False):
    """A window with a real date range, for the overlap/covering logic."""
    return SimpleNamespace(
        from_date=datetime.date(2026, month, from_day),
        to_date=datetime.date(2026, month, to_day),
        amount=Decimal(str(amount)),
        qty=Decimal(str(qty)),
        is_final=is_final,
    )


def test_overlapping_cumulative_windows_are_not_summed():
    # A cycle uploaded as cumulative snapshots: 1–10 contains 1–5, 1–3 and 3–4. The full-period
    # window is authoritative; the overlapping partials must not be added on top of it (the real
    # bug: 680 L / ₹29,765 was read as 1,294 L / ₹56,643).
    periods = [
        _w(11, 1, 10, "29764.95", "680.56"),
        _w(11, 1, 5, "12624.26", "287.34"),
        _w(11, 3, 4, "4541.86", "106.82"),
        _w(11, 1, 3, "8118.13", "180.42"),
    ]
    assert open_cycle_amount(periods) == Decimal("29764.95")
    assert open_cycle_qty(periods) == Decimal("680.56")


def test_only_the_latest_decadal_cycle_counts_not_the_whole_month():
    # The real RANJANA YADAV shape. November holds two decadal cycles: cycle 1 (1–10, re-read as
    # 1–3, 1–5, 1–10 with corrections 3–4, 4–4) and the running cycle 2 (11–20, so far 11–12 then
    # 11–13). Cycle 1 is being paid out, so only cycle 2 backs a new insemination — 154.50 L /
    # ₹9,652.31, not the month's 618 L. The older cycle's windows fall away entirely.
    periods = [
        _w(11, 11, 13, "9652.31", "154.50"),
        _w(11, 11, 12, "3880.83", "62.38"),
        _w(11, 1, 10, "30681.77", "463.96"),
        _w(11, 1, 5, "13014.93", "195.18"),
        _w(11, 4, 4, "2372.98", "35.46"),
        _w(11, 3, 4, "6353.61", "94.22"),
        _w(11, 1, 3, "5692.67", "85.38"),
    ]
    assert open_cycle_qty(periods) == Decimal("154.50")
    assert open_cycle_amount(periods) == Decimal("9652.31")
    assert current_cycle_window(periods) == (
        datetime.date(2026, 11, 11),
        datetime.date(2026, 11, 20),
    )


def test_cycle_bounds_are_the_three_decadal_windows():
    assert _cycle_bounds(datetime.date(2026, 11, 1)) == (
        datetime.date(2026, 11, 1),
        datetime.date(2026, 11, 10),
    )
    assert _cycle_bounds(datetime.date(2026, 11, 10)) == (
        datetime.date(2026, 11, 1),
        datetime.date(2026, 11, 10),
    )
    assert _cycle_bounds(datetime.date(2026, 11, 11)) == (
        datetime.date(2026, 11, 11),
        datetime.date(2026, 11, 20),
    )
    # The last cycle runs to the true end of the month — February, not a fixed 30/31.
    assert _cycle_bounds(datetime.date(2026, 2, 25)) == (
        datetime.date(2026, 2, 21),
        datetime.date(2026, 2, 28),
    )


def test_ai_already_taken_this_cycle_comes_off_the_amount():
    # She poured ₹1,900 this cycle (30 L). Her share EMI is taken first — 30 L × ₹1.60 = ₹48 —
    # leaving ₹1,852 of credit, and the ₹100 code already drawn comes off that: ₹1,752 left, which
    # is what the bar is read against and the screens show.
    periods = [_w(11, 11, 13, "1900", "30")]
    decision = decide_from_periods(
        periods=periods, threshold=Decimal("100"), gated=True, ai_deducted=Decimal("100")
    )
    assert decision.share == Decimal("48.00")
    assert decision.amount == Decimal("1752")
    assert decision.eligible is True
    # Qty is gross — neither the share nor the netting is milk unpoured.
    assert open_cycle_qty(periods) == Decimal("30")


def test_ai_taken_can_exhaust_the_cycle_and_the_credit_never_goes_negative():
    # Poured just ₹120 (2 L). Share first: 2 × ₹1.60 = ₹3.20, leaving ₹116.80; after the ₹100
    # already drawn, ₹16.80 is left — under the ₹100 bar, not eligible. And a cycle drawn past its
    # milk floors at zero rather than reporting a negative credit.
    periods = [_w(11, 11, 13, "120", "2")]
    below = decide_from_periods(
        periods=periods, threshold=Decimal("100"), gated=True, ai_deducted=Decimal("100")
    )
    assert below.amount == Decimal("16.80")
    assert below.eligible is False

    drained = decide_from_periods(
        periods=periods, threshold=Decimal("100"), gated=True, ai_deducted=Decimal("500")
    )
    assert drained.amount == Decimal("0")
    assert drained.eligible is False


def _win(from_date, to_date, amount, qty, is_final=False):
    """A window given explicit dates, so a snapshot can cross a month/cycle boundary."""
    return SimpleNamespace(
        from_date=from_date,
        to_date=to_date,
        amount=Decimal(str(amount)),
        qty=Decimal(str(qty)),
        is_final=is_final,
    )


def test_a_prior_cycle_snapshot_leaking_past_the_boundary_does_not_inflate_the_open_cycle():
    # The real DHANKORA shape. Her 11th–20th cycle was snapshotted "as of" the 21st
    # (11th→21st, ₹493.73) — one day past the boundary. Placed by its to_date that row fell into
    # the 21st–30th cycle and, added to the genuine 21st–30th pour (₹101.33), read the open cycle
    # as ₹595.06 / 7.96 L. It belongs to the 11th–20th cycle (its from_date), so the open cycle is
    # the real pour alone.
    periods = [
        _win(datetime.date(2026, 11, 21), datetime.date(2026, 11, 30), "101.33", "1.34"),
        _win(datetime.date(2026, 11, 11), datetime.date(2026, 11, 21), "493.73", "6.62"),
        _win(datetime.date(2026, 11, 11), datetime.date(2026, 11, 20), "493.77", "6.62", True),
    ]
    assert open_cycle_amount(periods) == Decimal("101.33")
    assert open_cycle_qty(periods) == Decimal("1.34")
    assert current_cycle_window(periods) == (
        datetime.date(2026, 11, 21),
        datetime.date(2026, 11, 30),
    )


def test_a_snapshot_overshooting_into_next_month_stays_in_its_own_cycle():
    # A 21st→Dec-2nd cumulative (starts in the 21st–30th cycle, as-of Dec 2) must not be read as
    # December's milk: the clean Dec-1st–2nd pour is what the December cycle counts.
    periods = [
        _win(datetime.date(2026, 12, 1), datetime.date(2026, 12, 2), "95.92", "1.24"),
        _win(datetime.date(2026, 11, 21), datetime.date(2026, 12, 2), "284.55", "3.66"),
        _win(datetime.date(2026, 11, 21), datetime.date(2026, 11, 30), "101.33", "1.34"),
    ]
    assert current_cycle_window(periods) == (
        datetime.date(2026, 12, 1),
        datetime.date(2026, 12, 10),
    )
    assert open_cycle_amount(periods) == Decimal("95.92")
    assert open_cycle_qty(periods) == Decimal("1.24")


def test_an_overshooting_snapshot_is_still_used_when_its_cycle_has_nothing_bounded():
    # The fallback: if the only row for a cycle overshoots its boundary, it is better to read it
    # than to show the cycle empty. Here the 21st–30th cycle has only the Dec-2nd snapshot.
    periods = [
        _win(datetime.date(2026, 11, 21), datetime.date(2026, 12, 2), "284.55", "3.66"),
    ]
    assert open_cycle_amount(periods) == Decimal("284.55")
    assert current_cycle_window(periods) == (
        datetime.date(2026, 11, 21),
        datetime.date(2026, 11, 30),
    )


def test_share_is_recovered_before_the_ai_and_can_push_a_member_below_the_bar():
    # ₹150 poured, 60 L. The share EMI comes off first: 60 × ₹1.60 = ₹96, leaving ₹54 — under the
    # ₹100 bar, even though the gross milk cleared it and she has drawn no code yet.
    periods = [_w(11, 11, 13, "150", "60")]
    decision = decide_from_periods(periods=periods, threshold=Decimal("100"), gated=True)
    assert estimated_share(Decimal("60")) == Decimal("96.00")
    assert decision.share == Decimal("96.00")
    assert decision.amount == Decimal("54")
    assert decision.eligible is False


def test_ledger_rolls_an_unrecovered_ai_into_the_next_cycle():
    # Cycle 1 (1–10): ₹120 / 2 L → share 3.20, credit 116.80; ₹200 of AI charged → ₹83.20 cannot be
    # recovered and carries forward. Cycle 2 (11–20): ₹500 / 10 L → credit 484; the demand is the
    # fresh ₹100 plus the ₹83.20 carried in = ₹183.20, all recoverable → balance clears to zero.
    c1 = _cycle_bounds(datetime.date(2026, 11, 5))
    c2 = _cycle_bounds(datetime.date(2026, 11, 15))
    groups = {c1: [_w(11, 1, 10, "120", "2")], c2: [_w(11, 11, 20, "500", "10")]}
    ai = {c1: Decimal("200"), c2: Decimal("100")}

    ledger = _ledger_from(groups, ai)

    assert [e["carried_in"] for e in ledger] == [Decimal("0"), Decimal("83.20")]
    assert [e["balance"] for e in ledger] == [Decimal("83.20"), Decimal("0")]
    assert carried_into(ledger, c2) == Decimal("83.20")


def test_a_settled_cycle_closes_the_account_so_nothing_carries_from_october():
    # The carry-forward works from the open 21–30 Nov cycle alone — not October. October and
    # early-November are settled (their ZRPAYTM landed), so SAP has reconciled their AI and nothing
    # rolls past them, however short their milk ran. Here Oct (21–31) is settled with ₹2,000 of AI
    # against ₹0 milk; without the reset that ₹2,000 would carry through November. With it, the open
    # 21–30 Nov cycle carries in ₹0 and rolls out only its own ₹80 shortfall.
    oct_cycle = _cycle_bounds(datetime.date(2026, 10, 25))
    nov_open = _cycle_bounds(datetime.date(2026, 11, 25))
    groups = {
        oct_cycle: [_w(10, 21, 31, "0", "0", is_final=True)],
        nov_open: [_w(11, 21, 30, "20", "10")],  # ₹20 milk, 10 L → share 16, credit 4
    }
    ai = {oct_cycle: Decimal("2000"), nov_open: Decimal("84")}

    ledger = _ledger_from(groups, ai)

    assert ledger[0]["settled"] is True
    assert ledger[0]["balance"] == Decimal("0")  # settled Oct closes the account
    assert ledger[-1]["carried_in"] == Decimal("0")  # nothing from October rolls in
    assert ledger[-1]["balance"] == Decimal("80.00")  # only the open cycle's own shortfall
    assert carried_into(ledger, _cycle_bounds(datetime.date(2026, 12, 5))) == Decimal("80.00")


def test_ledger_keeps_a_balance_sitting_across_a_cycle_with_no_activity():
    # A balance from cycle 1 that cycle 2 has no milk to chip at stays whole going into cycle 3.
    c1 = _cycle_bounds(datetime.date(2026, 11, 5))
    c3 = _cycle_bounds(datetime.date(2026, 11, 25))
    groups = {c1: [_w(11, 1, 10, "0", "0")]}
    ledger = _ledger_from(groups, {c1: Decimal("100")})
    assert ledger[-1]["balance"] == Decimal("100")
    assert carried_into(ledger, c3) == Decimal("100")  # sits unchanged into a later cycle


def test_genuinely_disjoint_pieces_still_sum():
    # No single window covers the rest — 1–2 and 3–10 are disjoint pieces of the month — so they
    # sum, which is what the "uploaded in pieces" partials need.
    periods = [_w(10, 3, 10, "70", "60"), _w(10, 1, 2, "40", "30")]
    assert open_cycle_amount(periods) == Decimal("110")
    assert open_cycle_qty(periods) == Decimal("90")


def test_sums_the_latest_open_cycle_and_ignores_a_settled_one():
    # Nov is open (daily pours); Oct is settled (its ZRPAYTM landed). Newest-first.
    periods = [
        _p(2026, 11, 10, 200),
        _p(2026, 11, 5, 150),
        _p(2026, 10, 31, 9999, is_final=True),
    ]
    assert open_cycle_amount(periods) == Decimal("350")


def test_a_settled_latest_cycle_is_not_reused():
    # The latest cycle itself carries a final-payment row — it is settled, so nothing counts.
    periods = [_p(2026, 10, 31, 500, is_final=True), _p(2026, 10, 21, 300)]
    assert open_cycle_amount(periods) is None


def test_no_procurement_at_all_is_none():
    assert open_cycle_amount([]) is None


def test_daily_and_final_in_one_month_are_not_double_counted():
    # A daily sheet (300) and the ZRPAYTM (1000) for the same Oct window: the month is settled,
    # so the answer is None — never 1300.
    periods = [_p(2026, 10, 31, 1000, is_final=True), _p(2026, 10, 25, 300)]
    assert open_cycle_amount(periods) is None


def test_decide_from_periods_rides_the_open_cycle():
    open_then_settled = [_p(2026, 11, 10, 200), _p(2026, 10, 31, 9999, is_final=True)]
    decision = decide_from_periods(
        periods=open_then_settled, threshold=Decimal("100"), gated=True
    )
    assert decision.eligible is True
    assert decision.amount == Decimal("200")

    settled_only = [_p(2026, 10, 31, 9999, is_final=True)]
    decision = decide_from_periods(periods=settled_only, threshold=Decimal("100"), gated=True)
    assert decision.eligible is False
    assert decision.amount is None
