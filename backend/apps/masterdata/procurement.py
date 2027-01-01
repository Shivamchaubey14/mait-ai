"""
Milk procurement and the insemination-code eligibility it gates.

An AI charge is not paid in cash by a member: the dairy deducts it from the milk payment it
already owes her (``animals.BreedConfig.rate``). So a member can only be sent an insemination
code once she has poured enough milk to cover that charge — otherwise the dairy books a service
it has no payout to recover against. This module is that rule, in one place, so the mobile
picker's pill, the Mait's code request, the no-signal field check and the office's Super OTP
panel all answer eligibility the same way.

**A cycle is a decadal period, and only the latest, still-running one counts.** The dairy pays
milk in three fixed windows a month — the 1st–10th, the 11th–20th and the 21st–end — and SAP's
cumulative snapshots start fresh at each boundary (``from_date`` 1, 11 or 21). Each window's milk
is paid out on its own and the AI charges taken in it are recovered from *that* payment. So once
the next cycle opens, the earlier one is spent: a *new* insemination is backed only by the milk
of the current cycle. Eligibility therefore reads the latest decadal cycle alone, not the whole
month (``cycle_periods`` / ``_cycle_bounds``), and nets off the AI already taken in it — a member
who poured ₹1,900 this cycle and has already drawn one ₹100 code has ₹1,800 of milk credit left
(``decide_from_periods`` with ``ai_deducted``; ``_ai_deducted_in_window``).

**The gate fails open until the feature is in use.** Eligibility is only enforced once there is
procurement data to enforce it against — the first uploaded report switches it on. Before that,
and for a dairy that never uploads one, every member is eligible, so the app is never bricked by
a rule whose inputs have not arrived.

**The threshold is the standard member AI rate** — the cheapest priced insemination on the
active breed list (today ₹100; sex-sorted semen at ₹500 is dearer and breed-specific, decided at
the step where a breed is chosen, not here). It follows ``BreedConfig`` so a rate change needs no
code change. If nothing is priced the threshold is zero and the amount check cannot exclude
anyone — a missing price must not read as "nobody qualifies".
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Min

from apps.animals.models import BreedConfig

from .models import MemberProcurement


def standard_ai_rate() -> Decimal:
    """
    The eligibility threshold: the cheapest priced, active member insemination rate.

    ``rate = 0`` means *not priced* (see ``BreedConfig.rate``), so priced rates only are
    considered. Zero when nothing is priced — a floor that excludes nobody.
    """
    lowest = BreedConfig.objects.filter(is_active=True, rate__gt=0).aggregate(low=Min("rate"))[
        "low"
    ]
    return lowest or Decimal("0")


#: What the dairy recovers per litre toward a member's cooperative **share capital**, deducted from
#: her milk payment *before* an AI charge is. SAP records it per member as a fixed share EMI (not a
#: per-litre line), so it cannot be read off a single member's row; across the three uploaded
#: ZRPAYTM cycles it blends to ≈ ₹1.60/L of milk poured (21–31 Oct 1.54, 1–10 Nov 1.70, 11–20 Nov
#: 1.57), and that blended rate is what the open cycle — which has no ZRPAYTM yet — is estimated
#: with. A single place to change when the dairy revises it, or when a per-member share feed exists.
SHARE_RATE_PER_LITRE = Decimal("1.60")


def estimated_share(litres: Decimal | None) -> Decimal:
    """The share EMI estimated for a cycle from its litres — ``SHARE_RATE_PER_LITRE × litres``.

    An estimate, because the real figure is only known once the cycle's ZRPAYTM is generated (on
    the 3rd/13th/23rd). For the open cycle the app reads litres off the daily Sarthak procurement
    and applies the blended rate, so eligibility can account for the share before payment day.
    """
    if not litres:
        return Decimal("0")
    return (SHARE_RATE_PER_LITRE * litres).quantize(Decimal("0.01"))


def gate_active() -> bool:
    """Is the eligibility gate switched on? It is, once any procurement has been uploaded."""
    return MemberProcurement.objects.exists()


def latest_for(member) -> MemberProcurement | None:
    """A member's most recent procurement period, or ``None`` if none has been uploaded."""
    return member.procurements.order_by("-to_date", "-from_date").first()


#: The first day of each of the month's three milk-payment cycles.
CYCLE_STARTS = (1, 11, 21)


def _cycle_bounds(day: date) -> tuple[date, date]:
    """
    The decadal cycle ``[start, end]`` that contains ``day`` — 1st–10th, 11th–20th, or 21st–end.

    These are the dairy's fixed milk-payment windows, the boundaries SAP's cumulative snapshots
    begin at. The last cycle runs to the true end of the month (28th–31st), so its end is read
    from the calendar rather than fixed at 30.
    """
    if day.day <= 10:
        return day.replace(day=1), day.replace(day=10)
    if day.day <= 20:
        return day.replace(day=11), day.replace(day=20)
    last = calendar.monthrange(day.year, day.month)[1]
    return day.replace(day=21), day.replace(day=last)


#: Cache key for the set of decadal cycles a ZRPAYTM has been uploaded for (``settled_cycles``).
SETTLED_CYCLES_CACHE_KEY = "procurement:settled-cycles:v1"
SETTLED_CYCLES_TTL = 300


def settled_cycles() -> frozenset[tuple[date, date]]:
    """
    The decadal cycles some member's final payment (ZRPAYTM) has been uploaded for.

    A ZRPAYTM is generated for **every** member who poured in the cycle, so once one is on record
    for 11–20 Dec, a member who is *not* in it poured nothing in 11–20 — any milk her daily
    report shows past the 20th is all the next cycle's (``_split_overshoot``). One small query,
    cached for a few minutes and dropped as soon as a procurement upload lands
    (``forget_settled_cycles``).
    """
    from django.core.cache import cache

    cached = cache.get(SETTLED_CYCLES_CACHE_KEY)
    if cached is None:
        windows = (
            MemberProcurement.objects.filter(is_final=True)
            .values_list("from_date", "to_date")
            .distinct()
        )
        cached = frozenset(
            _cycle_bounds(start) for start, end in windows if end <= _cycle_bounds(start)[1]
        )
        cache.set(SETTLED_CYCLES_CACHE_KEY, cached, SETTLED_CYCLES_TTL)
    return cached


def forget_settled_cycles() -> None:
    """Drop the cached ``settled_cycles`` — called when a procurement upload has been applied."""
    from django.core.cache import cache

    cache.delete(SETTLED_CYCLES_CACHE_KEY)


@dataclass(frozen=True)
class _Remainder:
    """
    The part of an overshooting window that falls **after** its cycle closed — derived, not stored.

    The daily Sarthak report is cumulative and can run past a cycle boundary (11th→23rd) while the
    cycle itself is paid by the ZRPAYTM (11th–20th). The 21st–23rd milk is then the report minus
    the settled part; this carries it into the next cycle so it is neither lost nor counted twice.
    It quacks like a ``MemberProcurement`` row for everything the cycle maths reads.
    """

    from_date: date
    to_date: date
    qty: Decimal
    amount: Decimal
    no_of_pouring_days: int = 0
    no_of_pouring_shift: int = 0
    net_value: Decimal = Decimal("0")
    is_final: bool = False
    derived: bool = True


def _split_overshoot(window, cycle_end: date, base) -> _Remainder:
    """``window`` minus ``base`` (the same member's row covering up to ``cycle_end``), from the day
    after the cycle to the window's end. Money and litres floor at zero — a ZRPAYTM gross can sit a
    few rupees above the daily report's for the same days after a rate correction."""
    span = (window.to_date - cycle_end).days
    days = getattr(window, "no_of_pouring_days", 0) or 0
    shifts = getattr(window, "no_of_pouring_shift", 0) or 0
    if base is None:
        qty, amount = window.qty, window.amount
    else:
        # A ZRPAYTM row carries no pouring days (0), so the window's own count is the ceiling.
        days -= getattr(base, "no_of_pouring_days", 0) or 0
        shifts -= getattr(base, "no_of_pouring_shift", 0) or 0
        qty = max(Decimal("0"), window.qty - base.qty)
        amount = max(Decimal("0"), window.amount - base.amount)
    return _Remainder(
        from_date=cycle_end + timedelta(days=1),
        to_date=window.to_date,
        qty=qty,
        amount=amount,
        no_of_pouring_days=max(0, min(days, span)),
        no_of_pouring_shift=max(0, min(shifts, span * 2)),
    )


def _group_into_cycles(periods: list, settled=None) -> dict[tuple[date, date], list]:
    """
    Group a member's windows into decadal cycles, by the cycle their **from_date** falls in.

    A cycle is one of the dairy's three fixed milk-payment windows (1st–10th, 11th–20th, 21st–end),
    not the whole month. SAP uploads one in pieces — cumulative snapshots from the cycle's first
    day (11th–12th, then 11th–13th…) and the odd corrected sub-range — each its own
    ``(member, from_date, to_date)`` row.

    A window is placed by its **from_date**, not its to_date. SAP anchors every snapshot on a day
    inside the cycle it reports, so from_date names the cycle reliably; the to_date is only the
    snapshot's "as of" day, and it can lag a day or two **past** the decadal boundary when a
    snapshot is taken after the cycle has closed — an 11th→21st snapshot of the 11th–20th cycle, a
    21st→Dec-2nd snapshot of the 21st–30th. Bucketing by to_date read each of those as the *next*
    cycle's milk and dragged a whole spent cycle's cumulative total into the open one.

    Within its cycle a window is kept only while it stays inside the decadal bounds
    (``to_date <= end``). A snapshot that overshoots the boundary carries a later cycle's milk too,
    so it is set aside and used for its cycle only when nothing cleanly bounded is on record — a
    cycle with data is never empty, yet an overshooting snapshot never inflates it.

    **The milk past the boundary is not dropped: it is carried into the next cycle** whenever it
    can be told apart exactly (``_split_overshoot``). The daily report is cumulative and is often
    pulled after a cycle closes (11th→23rd) while that cycle is paid by its ZRPAYTM (11th–20th):

    - if she has a row from the same start ending exactly on the cycle's last day — her ZRPAYTM,
      or an 11th–20th daily snapshot — the next cycle gets the window **minus** that row
      (11th→23rd minus 11th–20th = the 21st–23rd milk);
    - if the cycle is settled (``settled``: a ZRPAYTM is on record for it) and she has no row in it
      at all, she poured nothing that cycle, so the **whole** window is the next cycle's milk;
    - otherwise (an 18th→24th report with no 18th–20th to subtract) the split cannot be made
      exactly, and the window stays an overshoot of its own cycle, as before.

    A real window always wins over a derived one ending the same day (``_cycle_total``).

    ``settled`` is the set of settled cycle bounds; ``None`` reads it (``settled_cycles``) only
    when a window actually needs it.

    Returns ``{(start, end): [rows]}``; empty in, empty out.
    """
    contained: dict[tuple[date, date], list] = {}
    overshoot: dict[tuple[date, date], list] = {}
    for period in periods:
        bounds = _cycle_bounds(period.from_date)
        if period.to_date <= bounds[1]:
            contained.setdefault(bounds, []).append(period)

    # Overshooting windows, worked through as a queue: a remainder can itself cross the next
    # boundary (a 21st→Dec-12th pull), and is then split again on the same rules.
    pending = [p for p in periods if p.to_date > _cycle_bounds(p.from_date)[1]]
    while pending:
        period = pending.pop(0)
        bounds = _cycle_bounds(period.from_date)
        if period.to_date <= bounds[1]:
            contained.setdefault(bounds, []).append(period)
            continue
        in_cycle = contained.get(bounds, [])
        base = next(
            (
                row
                for row in sorted(in_cycle, key=lambda r: not getattr(r, "is_final", False))
                if row.from_date == period.from_date and row.to_date == bounds[1]
            ),
            None,
        )
        if base is None and not in_cycle:
            if settled is None:
                settled = settled_cycles()
            if bounds in settled:
                pending.append(_split_overshoot(period, bounds[1], None))
                continue
        if base is not None:
            pending.append(_split_overshoot(period, bounds[1], base))
            continue
        overshoot.setdefault(bounds, []).append(period)
    return {
        bounds: contained.get(bounds) or overshoot.get(bounds)
        for bounds in (*contained, *overshoot)
    }


def _latest_cycle(periods: list) -> tuple[tuple[date, date], list] | None:
    """The ``((start, end), rows)`` of the member's most recent decadal cycle, or ``None``."""
    cycles = _group_into_cycles(periods)
    if not cycles:
        return None
    bounds = max(cycles, key=lambda window: window[1])
    return bounds, cycles[bounds]


def cycle_periods(periods: list) -> list:
    """
    The windows that belong to the member's latest **decadal** cycle.

    The earlier cycles have been paid out, and only the current one backs a new insemination, so
    this is the latest cycle alone (see ``_group_into_cycles`` for how a window is placed in one,
    and why by its from_date rather than its to_date). Empty in, empty out.
    """
    latest = _latest_cycle(periods)
    return [] if latest is None else latest[1]


def cycle_amount(periods: list) -> Decimal | None:
    """
    What the member poured across her latest cycle, or ``None`` if she has no procurement.

    The de-duplicated cycle figure (``_cycle_total``) rather than one window's amount, so a cycle
    uploaded as overlapping cumulative snapshots is not multiplied. ``None`` (not zero) when there
    is nothing on record, which is the state ``decide`` reads as "not on the latest roll".
    """
    rows = cycle_periods(periods)
    if not rows:
        return None
    return _cycle_total(rows, "amount")


def _cycle_total(rows: list, field: str) -> Decimal:
    """
    A cycle's total of one field, reconstructed from overlapping cumulative windows.

    SAP uploads a cycle cumulatively: it arrives as progressive snapshots from the cycle's first
    day that **overlap** — 11th–12th, then 11th–13th, plus the odd corrected sub-range — so adding
    them multiplies the same days (680 L of milk read as 1,290 L). A single ``to_date`` can land in
    the cycle more than once, and no one window need span the rest, so a plain "widest covers
    everything" shortcut is not enough.

    Instead, cover the cycle's days greedily: walk from the earliest window and, at each step, take
    the window reaching furthest among those that begin on or before the day after what is already
    covered, then jump past it. Total only the windows picked. The nested cumulative snapshots
    collapse to their widest; genuinely disjoint pieces of the cycle still sum, because a gap
    starts a fresh run.
    """
    # A real row sorts before a derived remainder with the same dates, so on a tie the uploaded
    # figure is the one counted (the first widest window wins below).
    windows = sorted(rows, key=lambda r: (r.from_date, r.to_date, getattr(r, "derived", False)))
    total = Decimal("0")
    reach = None  # the last day already counted; None before the first pick and across a gap
    index, count = 0, len(windows)
    while index < count:
        # Windows beginning on or before the day after the covered range overlap or abut it; of
        # those the one ending latest extends coverage without re-counting the shared days.
        floor = windows[index].from_date if reach is None else reach + timedelta(days=1)
        widest = None
        while index < count and windows[index].from_date <= floor:
            if widest is None or windows[index].to_date > widest.to_date:
                widest = windows[index]
            index += 1
        if widest is None:
            # A true gap: the next window starts beyond the covered range. Begin a fresh run there.
            reach = None
            continue
        if reach is None or widest.to_date > reach:
            total += getattr(widest, field)
            reach = widest.to_date
    return total


def _open_cycle_rows(periods: list) -> list | None:
    """The windows of the latest cycle, or ``None`` when there is no open cycle to read.

    ``None`` when she has no procurement at all, or when her latest cycle is already **settled** —
    a final-payment (ZRPAYTM) row sits in it, so its AI charges were recovered and it must not
    qualify her for a new insemination until fresh pours arrive.
    """
    rows = cycle_periods(periods)
    if not rows or any(getattr(row, "is_final", False) for row in rows):
        return None
    return rows


def open_cycle_amount(periods: list) -> Decimal | None:
    """
    The milk ₹ of the member's latest **open** cycle — the figure eligibility is measured against.

    See ``_open_cycle_rows`` for when a cycle counts, and ``_cycle_total`` for why overlapping
    cumulative windows are not summed (680 L of milk must not read as 1,290).
    """
    rows = _open_cycle_rows(periods)
    return None if rows is None else _cycle_total(rows, "amount")


def open_cycle_qty(periods: list) -> Decimal | None:
    """The litres poured in that same open cycle, so a screen can show the ₹ and the L of one and
    the same figure rather than a cycle's money beside a single window's quantity.

    Gross litres — the AI netting is a rupee recovery against the milk payment, not milk unpoured,
    so it comes off ``amount`` and leaves the quantity as the volume she actually delivered.
    """
    rows = _open_cycle_rows(periods)
    return None if rows is None else _cycle_total(rows, "qty")


def current_cycle_window(periods: list) -> tuple[date, date] | None:
    """
    The ``[start, end]`` of the member's latest **open** cycle, for summing the AI taken in it.

    ``None`` when there is no open cycle (no procurement, or the latest cycle is settled) — then
    there is nothing to net against, so the callers skip the AI query entirely.
    """
    latest = _latest_cycle(periods)
    if latest is None:
        return None
    bounds, rows = latest
    if any(getattr(row, "is_final", False) for row in rows):
        return None
    return bounds


def _ai_deducted_in_window(member_ids, start: date, end: date) -> dict[int, Decimal]:
    """
    ``{member_id: ₹}`` already recovered from milk for inseminations in ``[start, end]``.

    Only completed events whose charge was *deducted from the milk payment* (``Payment.Mode``
    ``DEDUCTION``) count — a cash or non-member AI never touches milk credit. Dated on the event
    *day* (``event_day_expr`` — the same local-day bucketing the exports use, to clear the MySQL
    ``CONVERT_TZ`` trap). One query for all the members handed in.
    """
    from django.db.models import Sum

    from apps.ai_events.models import AIEvent
    from apps.core.timeframe import end_of_day, event_day_expr, start_of_day
    from apps.payments.models import Payment

    ids = [mid for mid in member_ids if mid]
    if not ids:
        return {}
    rows = (
        AIEvent.objects.filter(
            owner_type=AIEvent.OwnerType.MEMBER,
            member_id__in=ids,
            status=AIEvent.Status.COMPLETED,
            payment__mode=Payment.Mode.DEDUCTION,
        )
        .annotate(event_day=event_day_expr())
        .filter(event_day__gte=start_of_day(start), event_day__lt=end_of_day(end))
        .values("member_id")
        .annotate(total=Sum("payment__amount"))
    )
    return {row["member_id"]: row["total"] or Decimal("0") for row in rows}


def ai_deducted_from_periods(member_id: int, periods: list) -> Decimal:
    """The AI already taken in this member's current open cycle (one query), from her periods.

    The single-member path for a serializer that has her periods in hand but no page-wide map.
    """
    window = current_cycle_window(periods)
    if window is None:
        return Decimal("0")
    return _ai_deducted_in_window([member_id], *window).get(member_id, Decimal("0"))


def ai_deducted_by_member(periods_by_member: dict[int, list]) -> dict[int, Decimal]:
    """
    ``{member_id: ₹ AI taken this cycle}`` for a whole page, in at most three queries.

    Each member's cycle window is read from her own periods, but there are only three decadal
    windows in a month, so members are grouped by window and one query serves each group —
    whatever the page size. The map a list view hands into the serializer context.
    """
    groups: dict[tuple[date, date], list[int]] = {}
    for member_id, periods in periods_by_member.items():
        window = current_cycle_window(periods)
        if window is not None:
            groups.setdefault(window, []).append(member_id)
    result: dict[int, Decimal] = {}
    for (start, end), ids in groups.items():
        result.update(_ai_deducted_in_window(ids, start, end))
    return result


def _ai_taken_by_cycle(member_id: int) -> dict[tuple[date, date], Decimal]:
    """
    ``{(cycle_start, cycle_end): ₹}`` the member drew from milk, bucketed by decadal cycle.

    One query across all her completed milk-deducted inseminations, each placed in its cycle by
    the local day of the event (``local_day`` — the same bucketing eligibility uses, so the two
    never disagree). Serves the whole procurement-history page without a query per cycle.
    """
    from apps.ai_events.models import AIEvent
    from apps.core.timeframe import local_day
    from apps.payments.models import Payment

    rows = AIEvent.objects.filter(
        owner_type=AIEvent.OwnerType.MEMBER,
        member_id=member_id,
        status=AIEvent.Status.COMPLETED,
        payment__mode=Payment.Mode.DEDUCTION,
    ).values_list("performed_at", "completed_at", "payment__amount")

    taken: dict[tuple[date, date], Decimal] = {}
    for performed_at, completed_at, amount in rows:
        moment = completed_at or performed_at
        if moment is None or amount is None:
            continue
        window = _cycle_bounds(local_day(moment))
        taken[window] = taken.get(window, Decimal("0")) + amount
    return taken


def procurement_cycles(member) -> list[dict]:
    """
    A member's milk procurement as clean decadal cycles, newest first.

    Her stored rows are SAP's overlapping cumulative snapshots. This groups them into the three
    decadal cycles (1st–10th / 11th–20th / 21st–end), de-duplicates each so overlapping windows
    are not summed (``_cycle_total``), and reads the AI already drawn against each cycle's milk.
    The newest cycle is the current, open one; a cycle carrying a ZRPAYTM final row is settled and
    reports what was paid and what was recovered. The shape the procurement-history screen draws.
    """
    periods = list(member.procurements.order_by("-to_date", "-from_date"))
    if not periods:
        return []

    groups = _group_into_cycles(periods)

    ai_by_cycle = _ai_taken_by_cycle(member.id)
    ledger = {(e["from_date"], e["to_date"]): e for e in _ledger_from(groups, ai_by_cycle)}
    ordered = sorted(groups, key=lambda window: window[1], reverse=True)

    cycles = []
    for index, window in enumerate(ordered):
        rows = groups[window]
        settled = any(getattr(row, "is_final", False) for row in rows)
        amount = _cycle_total(rows, "amount")
        net_value = _cycle_total(rows, "net_value") if settled else None
        ai_taken = ai_by_cycle.get(window, Decimal("0"))
        entry = ledger.get(window, {})
        share = entry.get("share", Decimal("0"))
        credit = entry.get("milk_credit", max(Decimal("0"), amount - share))
        cycles.append(
            {
                "from_date": window[0].isoformat(),
                "to_date": window[1].isoformat(),
                "qty": str(_cycle_total(rows, "qty")),
                "amount": str(amount),
                # The estimated share EMI recovered from this cycle's milk before the AI.
                "share": str(share),
                "net_value": str(net_value) if net_value is not None else None,
                "deduction": str(amount - net_value) if net_value is not None else None,
                "ai_taken": str(ai_taken),
                # Credit left after the share EMI and the AI already drawn — the open cycle's
                # spendable milk, the figure eligibility reads. None for a settled cycle, whose Net
                # paid stands instead.
                "available": None if settled else str(max(Decimal("0"), credit - ai_taken)),
                # The carry-forward view: what rolled in from earlier cycles, and what this cycle
                # still leaves unrecovered to roll onward.
                "carried_in": str(entry.get("carried_in", Decimal("0"))),
                "balance": str(entry.get("balance", Decimal("0"))),
                "pouring_days": max((row.no_of_pouring_days for row in rows), default=0),
                "status": "settled" if settled else "open",
                "is_current": index == 0,
            }
        )
    return cycles


# --------------------------------------------------------------------------------------
# AI carry-forward ledger — an unrecovered charge rolls into the next cycle's demand
# --------------------------------------------------------------------------------------
#
# A member's AI is recovered from her milk, but only after her share EMI is taken (share first).
# When a cycle's milk cannot cover both, the AI that could not be recovered does not vanish — it
# carries into the next cycle's demand and is tried again, and so on. The ledger walks her cycles
# oldest→newest keeping that running balance, which is what the SUGAM "CARRY FORWARDED" rows and
# the Balance column read from.


def _ledger_from(groups_by_cycle: dict, ai_by_cycle: dict) -> list[dict]:
    """Walk decadal cycles oldest→newest, rolling an unrecovered AI balance forward.

    Per cycle the milk pays the **share EMI first** (``estimated_share`` of the litres); the credit
    left recovers the cycle's own AI plus whatever balance carried in; anything still short rolls
    out to the next cycle. Returns one dict per cycle, oldest first.

    **A settled cycle closes the account to its date.** Once a cycle's final payment (ZRPAYTM) is
    generated, SAP has reconciled that cycle's AI in its own ``Service Rec``, so there is nothing
    left for the app to carry past it. Such a cycle's balance is forced to zero and the running
    carry resets — the carry-forward only ever accumulates across the *unsettled* cycles after the
    last ZRPAYTM. So for a member whose October and early/mid-November cycles are settled, the AI
    that carries into the next demand is the 21–30 Nov shortfall alone, never October's.
    """
    cycles = sorted(set(groups_by_cycle) | set(ai_by_cycle), key=lambda b: b[1])
    carried = Decimal("0")
    out: list[dict] = []
    for bounds in cycles:
        rows = groups_by_cycle.get(bounds, [])
        settled = any(getattr(row, "is_final", False) for row in rows)
        milk = _cycle_total(rows, "amount") if rows else Decimal("0")
        litres = _cycle_total(rows, "qty") if rows else Decimal("0")
        share = estimated_share(litres)
        credit = max(Decimal("0"), milk - share)
        charged = ai_by_cycle.get(bounds, Decimal("0"))
        demand = charged + carried
        recovered = min(demand, credit)
        # A settled cycle is reconciled in SAP: nothing carries past it, whatever the arithmetic.
        balance = Decimal("0") if settled else demand - recovered
        out.append(
            {
                "from_date": bounds[0],
                "to_date": bounds[1],
                "milk": milk,
                "litres": litres,
                "share": share,
                "milk_credit": credit,
                "ai_charged": charged,
                "carried_in": carried,
                "demand": demand,
                "recovered": recovered,
                "balance": balance,
                "settled": settled,
            }
        )
        carried = balance
    return out


def member_ai_ledger(member) -> list[dict]:
    """One member's cycle-by-cycle AI carry-forward ledger, oldest first (see ``_ledger_from``)."""
    periods = list(member.procurements.order_by("-to_date", "-from_date"))
    return _ledger_from(_group_into_cycles(periods), _ai_taken_by_cycle(member.id))


def ai_balances(member_ids, as_of: date | None = None) -> dict[int, list[dict]]:
    """Carry-forward ledgers for many members at once — the SUGAM export's batched path.

    One AI query and one procurement query for the whole set, then each member's cycles are walked
    by ``_ledger_from``. ``as_of`` (the demand day) limits every ledger to cycles ending on or
    before it, so a balance reads as it stood when that demand was raised. Returns
    ``{member_id: ledger}`` (oldest first); a member with no activity maps to ``[]``.
    """
    from apps.ai_events.models import AIEvent
    from apps.core.timeframe import local_day
    from apps.payments.models import Payment

    ids = {mid for mid in member_ids if mid}
    if not ids:
        return {}

    charged: dict[int, dict] = defaultdict(lambda: defaultdict(lambda: Decimal("0")))
    for mid, performed, completed, amount in AIEvent.objects.filter(
        owner_type=AIEvent.OwnerType.MEMBER,
        member_id__in=ids,
        status=AIEvent.Status.COMPLETED,
        payment__mode=Payment.Mode.DEDUCTION,
    ).values_list("member_id", "performed_at", "completed_at", "payment__amount"):
        moment = completed or performed
        if moment is None or amount is None:
            continue
        cyc = _cycle_bounds(local_day(moment))
        if as_of is None or cyc[1] <= as_of:
            charged[mid][cyc] += amount

    proc: dict[int, list] = defaultdict(list)
    for row in MemberProcurement.objects.filter(member_id__in=ids).order_by(
        "-to_date", "-from_date"
    ):
        proc[row.member_id].append(row)

    result: dict[int, list[dict]] = {}
    for mid in ids:
        groups = _group_into_cycles(proc.get(mid, []))
        if as_of is not None:
            groups = {b: rows for b, rows in groups.items() if b[1] <= as_of}
        result[mid] = _ledger_from(groups, dict(charged.get(mid, {})))
    return result


def outstanding_balance(ledger: list[dict]) -> Decimal:
    """The AI a member still owes as of the ledger's last cycle — zero for an empty ledger."""
    return ledger[-1]["balance"] if ledger else Decimal("0")


def apply_settlement_credit(ledger: list[dict], credit: Decimal) -> list[dict]:
    """A copy of ``ledger`` with ``credit`` rupees applied as an extra recovery, oldest cycle first.

    **For the office's Unsettled-AI view only.** A "settled from MAIT payment" credit clears a
    member's carried balance *on top of* her milk, without altering the milk carry-forward itself —
    the SUGAM demand and the MAIT Payment Summary still read the ledger raw (``_ledger_from``). This
    re-walks her cycles the way ``_ledger_from`` does, but with an extra pool of ``credit`` rupees
    that reduces what each cycle still owes after its milk, oldest first; a settled cycle (its
    ZRPAYTM closed it) carries nothing and draws nothing from the pool. With ``credit`` zero or an
    empty ledger it returns the ledger unchanged, so it is a no-op on the common path.
    """
    if credit <= 0 or not ledger:
        return ledger
    carried = Decimal("0")
    pool = credit
    out: list[dict] = []
    for entry in ledger:
        row = dict(entry)
        if row["settled"]:
            # Reconciled in SAP: nothing carries past it and the credit is left for the open run.
            row["carried_in"] = Decimal("0")
            row["balance"] = Decimal("0")
            carried = Decimal("0")
            out.append(row)
            continue
        carried_in = carried
        demand = row["ai_charged"] + carried_in
        recovered = min(demand, row["milk_credit"])
        after_milk = demand - recovered
        take = min(after_milk, pool)
        after_milk -= take
        pool -= take
        row["carried_in"] = carried_in
        row["demand"] = demand
        # The MAIT credit recovered alongside the milk — so ``recovered`` still reads as the total
        # taken off this cycle's demand, and ``balance`` as what genuinely remains owed.
        row["recovered"] = recovered + take
        row["balance"] = after_milk
        out.append(row)
        carried = after_milk
    return out


def carried_into(ledger: list[dict], cycle: tuple[date, date]) -> Decimal:
    """The balance a member brought **into** ``cycle`` — last cycle's unrecovered AI.

    If she had activity in ``cycle`` it is that entry's ``carried_in``; if she had none that cycle,
    it is the balance left after her latest earlier cycle (the balance simply sits, unchanged).
    """
    balance = Decimal("0")
    for entry in ledger:
        if (entry["from_date"], entry["to_date"]) == cycle:
            return entry["carried_in"]
        if entry["to_date"] < cycle[0]:
            balance = entry["balance"]
    return balance


@dataclass(frozen=True)
class Eligibility:
    """Whether a member may be sent an insemination code, and the figures behind it."""

    eligible: bool
    #: False when the gate is off (no procurement data yet) — then ``eligible`` is True for all.
    gated: bool
    threshold: Decimal
    #: Her latest open *cycle*'s milk credit **net of the share EMI and the AI already taken in it**
    #: — the figure the bar is compared against and the "left to recover against" number the screens
    #: show — or None if she has none.
    amount: Decimal | None
    latest: MemberProcurement | None = None
    #: The share-capital EMI estimated for this cycle (``SHARE_RATE_PER_LITRE × litres``), recovered
    #: from her milk *before* the AI — so ``amount`` is what is left after it.
    share: Decimal = Decimal("0")


def decide(
    *, amount: Decimal | None, threshold: Decimal, gated: bool, latest=None, share=Decimal("0")
) -> Eligibility:
    """
    Apply the rule to figures already in hand (no queries), so a list can decide a page at once.

    - Gate off → eligible (the feature is not live).
    - Gate on, no procurement for her → not eligible (she is not on the latest roll).
    - Gate on, has procurement → eligible when her amount ≥ the threshold.
    """
    if not gated:
        return Eligibility(True, False, threshold, amount, latest, share)
    if amount is None:
        return Eligibility(False, True, threshold, None, latest, share)
    return Eligibility(amount >= threshold, True, threshold, amount, latest, share)


def decide_from_periods(
    *, periods: list, threshold: Decimal, gated: bool, ai_deducted: Decimal = Decimal("0")
) -> Eligibility:
    """
    Decide from a member's prefetched periods, on her latest **open** cycle net of AI taken.

    The one path the member serializers, the AI-event row and the office all take, so every screen
    reads eligibility the same way. ``periods`` is newest-first; ``periods[0]`` is the latest
    window, kept as ``latest`` for the detail.

    The figure the bar is compared against is the latest *open decadal* cycle's milk
    (``open_cycle_amount``), from which two recoveries come off in order: the **share EMI first**
    (``estimated_share`` of the cycle's litres — the dairy builds its share capital before anything
    else), then ``ai_deducted`` — the ₹ already recovered from the remaining credit for
    inseminations she has taken this cycle. Each step floors at zero. Once a cycle's final payment
    (ZRPAYTM) settles it, ``open_cycle_amount`` is ``None`` and she drops out until fresh pours
    arrive. ``ai_deducted`` is supplied by the caller (batched for a page via
    ``ai_deducted_by_member``, or ``ai_deducted_from_periods`` for one member); left at zero it is
    the share-netted cycle, which is the right answer when she has taken no code this cycle.
    """
    gross = open_cycle_amount(periods)
    if gross is None:
        return decide(
            amount=None,
            threshold=threshold,
            gated=gated,
            latest=periods[0] if periods else None,
        )
    share = estimated_share(open_cycle_qty(periods))
    credit = max(Decimal("0"), gross - share)  # share capital is recovered first
    amount = max(Decimal("0"), credit - ai_deducted)  # the AI comes out of what is left
    return decide(
        amount=amount,
        threshold=threshold,
        gated=gated,
        latest=periods[0] if periods else None,
        share=share,
    )


def code_block_reason(farmer) -> str | None:
    """
    Why this farmer may not be sent an insemination code, or ``None`` if she may.

    Only **members** are gated. A non-member pays the Mait in cash on the spot — there is no
    milk payout to recover an AI charge from — so eligibility does not apply to her, and this
    returns ``None`` for a non-member, for a member who clears the bar, and whenever the gate is
    not yet live (no procurement uploaded). The message names the figures so the office or the
    Mait can see exactly why, and what would change it.
    """
    from .models import Member

    if not isinstance(farmer, Member):
        return None
    decision = eligibility_for(farmer)
    if decision.eligible:
        return None
    name = farmer.member_name or "This member"
    need = f"₹{decision.threshold:.0f}"
    if decision.amount is None:
        return (
            f"{name} has no milk procurement on record yet, so no insemination code can be "
            f"sent. She qualifies once she has poured at least {need}."
        )
    return (
        f"{name} has ₹{decision.amount:.0f} of this cycle's milk left to recover against, below "
        f"the {need} needed before an insemination code can be sent."
    )


def serializer_context() -> dict:
    """
    The two values the member serializers need to decide eligibility for a whole page at once.

    Computed once per request (two small queries) and handed into the serializer context, so the
    per-row decision reads them instead of re-querying the breed list and the procurement table
    for every member in the page.
    """
    return {"procurement_gated": gate_active(), "procurement_threshold": standard_ai_rate()}


def eligibility_for(member) -> Eligibility:
    """Decide for one member, reading what it needs. For single-member paths (code request)."""
    periods = list(member.procurements.order_by("-to_date", "-from_date"))
    return decide_from_periods(
        periods=periods,
        threshold=standard_ai_rate(),
        gated=gate_active(),
        ai_deducted=ai_deducted_from_periods(member.id, periods),
    )
