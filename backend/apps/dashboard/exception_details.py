"""
The detail behind every Exceptions card (W16).

A card can carry a count and three sampled lines. That is the right shape for a card and it
answers almost nothing: `Approved, not issued — 4 older than 3 days` says a number without
saying which four, whose they are, what they asked for or how long anybody has been waiting.
Every one of these queues had the same problem, and every one of them ended in an Open link
that took the operator off a screen showing six queues in order to answer one of them.

So each queue answers for itself here, in one shape, and the portal opens it over the card.

**One definition per queue.** The predicates below are what the summary counts *and* what the
detail lists. When a card and its detail screen each write their own filter, the card says
four and the screen shows eleven and nobody can tell which is lying — which is the bug
`stale_indent_q` was extracted to prevent between the card and the Indents screen, and the
same reasoning applies one level down.

**One row shape.** Every queue returns rows of the same shape, so there is one dialog rather
than six:

    id        stable within the queue, for expand/collapse
    title     who or what this row is about
    subtitle  the identifier under it — a code, a village
    detail    the middle column: what kind of thing it is
    state     {label, tone} — the pill
    metric    the one figure, right-aligned
    when      when it happened, or ""
    guidance  what to do about it, in a sentence
    facts     [{label, value, href}] — the expanded panel
    link      where to go to act on it, if there is anywhere

The columns differ in meaning between queues and that is fine: a payment's metric is an
amount, an indent's is a quantity, an overdue Mait's is a count of checks. What matters is
that the operator reads them in the same places every time.

**`guidance` is a column, not decoration.** These queues each have several causes wearing one
label, and the cause decides who gets rung. A pending payment waiting on a farmer's
authorisation and one waiting on a Mait's screenshot are the same row on the card and two
different phone calls.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.db.models import Count, Sum
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from apps.accounts.models import PortalSection
from apps.core.permissions import IsAdmin, in_section
from apps.indents.models import STALE_AFTER_DAYS, IndentRequest, stale_indent_q
from apps.inventory.models import Consumable, MaitInventory, ProductType
from apps.payments.models import Payment
from apps.pregnancy.models import PregnancyCheck

#: How far back the declined-checks queue looks. A working signal rather than a lifetime
#: total, and the same window the dashboard tile uses.
DECLINE_WINDOW_DAYS = 30

#: The ceiling on one dialog. Past this the honest answer is the screen the queue links to,
#: not a list nobody scrolls.
MAX_ROWS = 200


# --------------------------------------------------------------------------------------
# The queues, defined once
# --------------------------------------------------------------------------------------
def pending_payments():
    """Collections started and never finished. Nothing has been taken; nothing has closed."""
    return Payment.objects.filter(status=Payment.Status.PENDING)


def low_stock_maits():
    """
    Maits at or under the straw threshold, counted per Mait rather than per breed.

    Summed across breeds on purpose: a Mait holding two MURRAH and one JAFRABADI cannot serve
    a Gir cow either way, and three separate low-stock rows for one person is three times the
    noise for one restock.
    """
    return (
        MaitInventory.objects.filter(product_type=ProductType.STRAW)
        .values("mait_id", "mait__name", "mait__sahayak_vendor_code")
        .annotate(total=Sum("qty_available"))
        .filter(total__lte=settings.LOW_STOCK_THRESHOLD)
        .order_by("total", "mait__name")
    )


def stale_indents():
    """
    Requests nobody has moved, by the same query the Indents screen filters on.

    `stale_indent_q` rather than a cutoff spelled out here — when the two were written
    separately the count and the screen disagreed, and four stale indents opened onto an
    empty table.
    """
    return IndentRequest.objects.filter(stale_indent_q())


def overdue_checks():
    """Pregnancy checks past their due date that nobody has walked."""
    return PregnancyCheck.objects.filter(outcome="", due_on__lt=timezone.localdate())


def declined_checks(days: int = DECLINE_WINDOW_DAYS):
    """Visits an owner refused, inside the window."""
    return PregnancyCheck.objects.filter(
        outcome=PregnancyCheck.Outcome.DECLINED,
        checked_at__gte=timezone.now() - timedelta(days=days),
    )


def unsettled_ai_ledgers() -> dict[int, list[dict]]:
    """Members carrying an unrecovered AI balance right now — AI not yet settled.

    The insemination was done in the app and its charge has not been recovered from milk: the
    cycle's milk could not cover it after the share EMI, so it rolled forward, and no final
    payment (ZRPAYTM) has since settled it. Only a member who has had a milk-deducted
    insemination can carry one, which bounds the set to the AI roster rather than the whole
    120k membership. Returns ``{member_id: ledger}`` for the members whose running balance is
    positive — the same carry-forward ledger the SUGAM "CARRY FORWARDED" rows and the Balance
    column read from (``masterdata.procurement``), so the dashboard and the export cannot
    disagree about who still owes.
    """
    from apps.ai_events.models import AIEvent
    from apps.masterdata.procurement import ai_balances, outstanding_balance
    from apps.payments.models import Payment

    member_ids = set(
        AIEvent.objects.filter(
            owner_type=AIEvent.OwnerType.MEMBER,
            status=AIEvent.Status.COMPLETED,
            payment__mode=Payment.Mode.DEDUCTION,
        ).values_list("member_id", flat=True)
    )
    return {
        mid: ledger
        for mid, ledger in ai_balances(member_ids).items()
        if outstanding_balance(ledger) > 0
    }


# The office's unsettled ledgers are the one expensive read on this surface — rebuilding every
# member's balance from ~44k procurement rows takes seconds, not milliseconds. The dashboard panel
# (`views._carry_forward`), this queue's dialog (`_queue_carry_forward`) and the Unsettled export
# all read them, so the result is cached once here and shared: the panel's own load warms the cache,
# and the dialog that opens a beat later lands instantly. Global and unscoped, like the panel, so a
# single entry serves every open dashboard; a short TTL keeps it fresh, and the settlement upload
# drops it so a just-settled member leaves the list at once (`forget_office_unsettled_ledgers`).
_OFFICE_LEDGERS_CACHE_KEY = "dashboard:office_unsettled_ledgers:v1"
_OFFICE_LEDGERS_TTL_SECONDS = 180


def forget_office_unsettled_ledgers() -> None:
    """Drop the cached office unsettled ledgers — call when a settlement upload changes who owes."""
    cache.delete(_OFFICE_LEDGERS_CACHE_KEY)


def office_unsettled_ledgers() -> dict[int, list[dict]]:
    """Unsettled AI as the office reads it: the milk carry-forward, net of what Finance's "settled
    from MAIT payment" sheet has since cleared. Cached (see the note above); computed by
    ``_office_unsettled_ledgers_compute``.

    ``unsettled_ai_ledgers`` answers "has her milk covered it". On top of it, a member's
    MAIT-settled credit is applied oldest-first (``procurement.apply_settlement_credit``): a fully
    covered member drops out, and one who took fresh AI beyond the settlement shows only the new
    shortfall. The carry-forward ledger itself is untouched, so the SUGAM demand and — crucially —
    the MAIT Payment Summary still read the raw milk balance (the summary must, or it would credit a
    held-back commission back to the MAIT who was the one that covered the charge). This is the
    definition the Unsettled AI card, its dialog and its export share.
    """
    cached = cache.get(_OFFICE_LEDGERS_CACHE_KEY)
    if cached is not None:
        return cached
    result = _office_unsettled_ledgers_compute()
    cache.set(_OFFICE_LEDGERS_CACHE_KEY, result, _OFFICE_LEDGERS_TTL_SECONDS)
    return result


def _office_unsettled_ledgers_compute() -> dict[int, list[dict]]:
    from apps.masterdata.procurement import apply_settlement_credit, outstanding_balance
    from apps.payments.mait_settlement import settled_credit_by_member

    raw = unsettled_ai_ledgers()
    if not raw:
        return {}
    credits = settled_credit_by_member(member_ids=raw.keys())
    if not credits:
        return raw
    net: dict[int, list[dict]] = {}
    for member_id, ledger in raw.items():
        credit = credits.get(member_id)
        ledger = apply_settlement_credit(ledger, credit) if credit else ledger
        if outstanding_balance(ledger) > 0:
            net[member_id] = ledger
    return net


# --------------------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------------------
def _row(**kwargs) -> dict:
    """One row, with every field present so the dialog never has to test for one."""
    row = {
        "id": "",
        "title": "",
        "subtitle": "",
        "detail": "",
        "state": {"label": "", "tone": None},
        "metric": "",
        "when": "",
        "guidance": "",
        "facts": [],
        "link": None,
    }
    row.update(kwargs)
    return row


def fact(label: str, value, href: str | None = None) -> dict:
    """
    One line of the expanded panel.

    An empty value is kept rather than dropped: on a row about a payment with no screenshot,
    an empty `Screenshot` is the answer, and a panel that silently omits the field makes the
    reader wonder whether it was ever asked for.
    """
    return {"label": label, "value": "" if value is None else str(value), "href": href}


def _days_old(moment) -> int:
    return max(0, (timezone.now() - moment).days)


def _owner_of(event):
    """The farmer on an event, whichever roster she is on."""
    owner = event.member or event.non_member
    if owner is None:
        return "Unknown farmer", ""
    name = getattr(owner, "member_name", None) or getattr(owner, "name", "")
    code = getattr(owner, "member_code", "") or "Non-member"
    return name, code


def _money(amount) -> str:
    return f"₹{amount:,.0f}"


# --------------------------------------------------------------------------------------
# Pending payments
# --------------------------------------------------------------------------------------
#: Why a payment is still open. The label is the card's word; the guidance is who to ring.
#:
#: Three quite different situations wearing one status, and the card cannot tell them apart.
#: A payment waiting on a farmer's authorisation is a call to her; one waiting on a Mait's
#: screenshot is a call to him; one that has everything and is still pending is a bug in this
#: platform and needs somebody looking at the record, not a phone.
NOT_AUTHORISED = "not_authorised"
AWAITING_PROOF = "awaiting_proof"
AWAITING_CASH = "awaiting_cash"
READY = "ready"

PAYMENT_BUCKETS = [
    (NOT_AUTHORISED, "Not authorised", "bad"),
    (AWAITING_PROOF, "No proof yet", "warn"),
    (AWAITING_CASH, "Cash not confirmed", "warn"),
    (READY, "Everything collected", "info"),
]

PAYMENT_GUIDANCE = {
    NOT_AUTHORISED: "The farmer has not entered her authorisation code, so nothing can move. "
    "Ring her, or ask the Mait to run the step again while he is with her.",
    AWAITING_PROOF: "She authorised it and the money was sent online, but the Mait has not "
    "uploaded the UTR and the screenshot. Until he does there is no proof it arrived.",
    AWAITING_CASH: "She authorised it and the Mait has not confirmed the cash was handed "
    "over. Either it was not, or the second code was never entered.",
    READY: "Everything this mode needs has been collected and it is still pending. That is "
    "this platform's fault rather than anybody's on the ground — look at the record.",
}


def _payment_bucket(payment) -> str:
    if payment.mode != Payment.Mode.DEDUCTION and not payment.member_otp_verified:
        return NOT_AUTHORISED
    if payment.mode == Payment.Mode.ONLINE and not (
        payment.utr_number and payment.payment_screenshot_url
    ):
        return AWAITING_PROOF
    if payment.mode == Payment.Mode.COD and not payment.cod_otp_verified:
        return AWAITING_CASH
    return READY


def _pending_payment_rows(queryset):
    queryset = queryset.select_related(
        "ai_event__mpp", "ai_event__mait", "ai_event__member", "ai_event__non_member"
    ).order_by("created_at")

    rows = []
    for payment in queryset[:MAX_ROWS]:
        event = payment.ai_event
        name, code = _owner_of(event)
        days = _days_old(payment.created_at)
        bucket = _payment_bucket(payment)
        label = next(entry[1] for entry in PAYMENT_BUCKETS if entry[0] == bucket)
        tone = next(entry[2] for entry in PAYMENT_BUCKETS if entry[0] == bucket)

        rows.append(
            _row(
                id=f"payment-{payment.id}",
                bucket=bucket,
                title=name,
                subtitle=f"{code} · {event.mpp.mpp_name}",
                detail=payment.get_mode_display(),
                state={"label": label, "tone": tone},
                metric=_money(payment.amount),
                when=payment.created_at.isoformat(),
                guidance=PAYMENT_GUIDANCE[bucket],
                facts=[
                    fact("Waiting", f"{days} day{'' if days == 1 else 's'}"),
                    fact("Mait", event.mait.name),
                    fact("Mait code", event.mait.sahayak_vendor_code),
                    fact("Farmer authorised", "Yes" if payment.member_otp_verified else "No"),
                    fact(
                        "Cash confirmed",
                        (
                            ("Yes" if payment.cod_otp_verified else "No")
                            if payment.mode == Payment.Mode.COD
                            else "Not applicable"
                        ),
                    ),
                    fact("UTR", payment.utr_number),
                    fact("Screenshot", "On file" if payment.payment_screenshot_url else ""),
                ],
                link={"href": f"ai-event.html?id={event.id}", "label": f"AI event {event.id}"},
            )
        )
    return rows


# --------------------------------------------------------------------------------------
# Low stock
# --------------------------------------------------------------------------------------
AT_ZERO = "at_zero"
RUNNING_LOW = "running_low"

STOCK_BUCKETS = [
    (AT_ZERO, "At zero", "bad"),
    (RUNNING_LOW, "Running low", "warn"),
]


def _low_stock_rows(queryset):
    rows = []
    for entry in list(queryset)[:MAX_ROWS]:
        total = entry["total"] or 0
        zero = total == 0
        rows.append(
            _row(
                id=f"stock-{entry['mait_id']}",
                bucket=AT_ZERO if zero else RUNNING_LOW,
                title=entry["mait__name"],
                subtitle=entry["mait__sahayak_vendor_code"],
                detail="Semen straws",
                state={
                    "label": "At zero" if zero else "Running low",
                    "tone": "bad" if zero else "warn",
                },
                metric=f"{total} left",
                guidance=(
                    (
                        "Cannot record an insemination at all until they are restocked. Anything "
                        "they do in the field today is work this platform will have no record of."
                    )
                    if zero
                    else (
                        f"Under the {settings.LOW_STOCK_THRESHOLD}-straw threshold and will run "
                        "out mid-round. Raise an indent before they do rather than after."
                    )
                ),
                facts=[
                    fact("Straws held", total),
                    fact("Threshold", settings.LOW_STOCK_THRESHOLD),
                    fact("Mait code", entry["mait__sahayak_vendor_code"]),
                ],
                link={
                    "href": f"inventory.html?mait={entry['mait_id']}",
                    "label": "Open their stock",
                },
            )
        )
    return rows


# --------------------------------------------------------------------------------------
# Stale indents
# --------------------------------------------------------------------------------------
AWAITING_APPROVAL = "awaiting_approval"
APPROVED_NOT_ISSUED = "approved_not_issued"

# A third bucket sat here until 2026-09-18 — anything whose push to Indent Easy had failed.
# It went with that integration: an indent is now approved and issued inside this platform,
# so there is no longer a way for one to be stuck outside it.
INDENT_BUCKETS = [
    (AWAITING_APPROVAL, "Awaiting approval", "warn"),
    (APPROVED_NOT_ISSUED, "Approved, not issued", "warn"),
]

INDENT_GUIDANCE = {
    AWAITING_APPROVAL: "Sitting in this office, not at the depot. Approve or reject it; a "
    "Mait cannot chase what nobody has looked at.",
    APPROVED_NOT_ISSUED: "Approved here and not issued at the depot. This is the one to "
    "chase at the other end.",
}


def _indent_bucket(indent) -> str:
    if indent.status == IndentRequest.Status.APPROVED:
        return APPROVED_NOT_ISSUED
    return AWAITING_APPROVAL


def _stale_indent_rows(queryset):
    queryset = queryset.select_related("mait", "store").order_by("requested_at")
    indents = list(queryset[:MAX_ROWS])

    # One lookup for every consumable named on the page, so a request reads as "40 × Gloves"
    # rather than "40 × consumable#2" — which tells a depot nothing about what to pack.
    ref_ids = {i.product_ref_id for i in indents if i.product_ref_id}
    products = Consumable.objects.in_bulk(ref_ids) if ref_ids else {}

    rows = []
    for indent in indents:
        bucket = _indent_bucket(indent)
        label = next(entry[1] for entry in INDENT_BUCKETS if entry[0] == bucket)
        tone = next(entry[2] for entry in INDENT_BUCKETS if entry[0] == bucket)
        days = _days_old(indent.requested_at)
        # Named, or the fact that it is not. A request that says "25 × Consumable" tells a
        # depot nothing about what to pack, and collapsing an unnamed product into the word
        # "Consumable" hides a request nobody can actually fulfil behind one that reads fine.
        if indent.product_type == ProductType.STRAW:
            product = indent.breed or "Straws — breed not named"
        else:
            named = products.get(indent.product_ref_id)
            product = named.name if named else "Product not named"

        rows.append(
            _row(
                id=f"indent-{indent.id}",
                bucket=bucket,
                title=indent.mait.name,
                subtitle=indent.mait.sahayak_vendor_code,
                detail=f"{indent.qty_requested} × {product or 'Straws'}",
                state={"label": label, "tone": tone},
                metric=f"{days} day{'' if days == 1 else 's'}",
                when=indent.requested_at.isoformat(),
                guidance=INDENT_GUIDANCE[bucket],
                facts=[
                    fact("Asked for", f"{indent.qty_requested} × {product}"),
                    fact("Requested", f"{days} day{'' if days == 1 else 's'} ago"),
                    fact("Stale after", f"{STALE_AFTER_DAYS} days"),
                    fact("Status", indent.get_status_display()),
                    fact("Store", indent.store.name if indent.store_id else ""),
                    fact("Note", indent.note),
                ],
                link={"href": "indents.html", "label": "Open Indents"},
            )
        )
    return rows


# --------------------------------------------------------------------------------------
# Overdue pregnancy checks
# --------------------------------------------------------------------------------------
def _overdue_rows(queryset):
    """
    Grouped by Mait, because that is the call to make.

    An individual animal is not the unit anybody acts on — a round is. One Mait carrying
    nineteen overdue checks is one conversation, and nineteen rows naming nineteen ear tags is
    a list somebody scrolls past.
    """
    grouped = (
        queryset.values("mait_id", "mait__name", "mait__sahayak_vendor_code")
        .annotate(n=Count("id"))
        .order_by("-n")
    )
    today = timezone.localdate()

    rows = []
    for entry in list(grouped)[:MAX_ROWS]:
        oldest = (
            queryset.filter(mait_id=entry["mait_id"]).order_by("due_on").values("due_on").first()
        )
        behind = (today - oldest["due_on"]).days if oldest else 0
        rows.append(
            _row(
                id=f"overdue-{entry['mait_id']}",
                bucket="worst" if behind >= 30 else "recent",
                title=entry["mait__name"],
                subtitle=entry["mait__sahayak_vendor_code"],
                detail="Pregnancy checks",
                state={
                    "label": f"{behind} days behind",
                    # Waiting, not blocked: the Mait can still work and the animal is carrying
                    # or not whatever anybody does today. Red only once it is a month adrift.
                    "tone": "bad" if behind >= 30 else "warn",
                },
                metric=f"{entry['n']} overdue",
                guidance=(
                    "Checks nobody has walked. Every one left undone is an insemination whose "
                    "outcome this platform will never know, and a conception rate computed "
                    "over the visits that happened to be convenient."
                ),
                facts=[
                    fact("Overdue checks", entry["n"]),
                    fact("Oldest due", oldest["due_on"].isoformat() if oldest else ""),
                    fact("Days behind", behind),
                    fact("Mait code", entry["mait__sahayak_vendor_code"]),
                ],
                link={
                    "href": f"pregnancy.html?mait={entry['mait_id']}",
                    "label": "Open their round",
                },
            )
        )
    return rows


# --------------------------------------------------------------------------------------
# Refused checks
# --------------------------------------------------------------------------------------
def _declined_rows(queryset, days: int = DECLINE_WINDOW_DAYS):
    """
    Grouped by village, not by Mait and not by animal.

    One owner turning a Mait away on a wet morning is nobody's problem. The same village doing
    it repeatedly is, and it is an awareness conversation with that collection point rather
    than anything a Mait can fix on their own round — so naming the Mait here would point the
    conversation at the wrong person.
    """
    grouped = (
        queryset.values("ai_event__mpp__mpp_name", "ai_event__mpp__mpp_code")
        .annotate(n=Count("id"))
        .order_by("-n")
    )

    rows = []
    for entry in list(grouped)[:MAX_ROWS]:
        count = entry["n"]
        rows.append(
            _row(
                id=f"declined-{entry['ai_event__mpp__mpp_code'] or 'unknown'}",
                bucket="repeated" if count >= 3 else "occasional",
                title=entry["ai_event__mpp__mpp_name"] or "Unknown village",
                subtitle=entry["ai_event__mpp__mpp_code"] or "",
                detail="Owners declined a check",
                state={
                    "label": "Repeatedly" if count >= 3 else "Occasional",
                    "tone": "warn" if count >= 3 else None,
                },
                metric=f"{count} refused",
                guidance=(
                    (
                        "A refusal closes the check for good — nothing re-books it — so each one "
                        "is an insemination that will never get an answer. Repeated in one "
                        "village it is a conversation with that collection point, not something "
                        "the Mait can fix on their round."
                    )
                    if count >= 3
                    else (
                        "One or two refusals in a village is ordinary. Worth knowing rather than "
                        "worth acting on — the check is closed either way and nothing re-books it."
                    )
                ),
                facts=[
                    fact("Refused", count),
                    # The window the rows were counted over, not the default: a year of refusals
                    # labelled "Last 30 days" misstates every count above it.
                    fact("Window", f"Last {days} days"),
                    fact("MPP code", entry["ai_event__mpp__mpp_code"]),
                    fact("Re-booked", "No — a refusal closes the check"),
                ],
                link={"href": "pregnancy.html", "label": "Open Pregnancy"},
            )
        )
    return rows


# --------------------------------------------------------------------------------------
# Unsettled AI — carry-forward balances
# --------------------------------------------------------------------------------------
#
# Not a fault like the queues above, which is why it is its own panel and stays out of the red
# "needs attention" badge: a carry-forward is normal operation — a member whose milk (after her
# share EMI) did not cover her AI this cycle, rolled on to be recovered next cycle. What the
# office reads here is who still owes and how much, so a balance that keeps growing is noticed
# before the next SUGAM demand rather than from it.
#
# Two buckets by how long it has been carrying: a single cycle's shortfall is ordinary and
# clears itself the moment her milk covers it; a balance surviving two or more cycles is a
# member whose pours keep falling short, which is the one worth a second look.
CARRY_ONE_CYCLE = "one_cycle"
CARRY_BUILDING = "building"

CARRY_BUCKETS = [
    (CARRY_BUILDING, "Building up", "warn"),
    (CARRY_ONE_CYCLE, "This cycle", "info"),
]


def _carry_forward_rows(ledgers: dict[int, list[dict]]):
    """One row per member carrying an unrecovered AI balance, heaviest first.

    ``ledgers`` is ``{member_id: ledger}`` from ``unsettled_ai_ledgers``; each row reads its
    member's balance and the run of cycles still carrying it straight off that ledger, so the
    dialog and the dashboard count never diverge from the SUGAM export.
    """
    from apps.masterdata.models import Member
    from apps.masterdata.procurement import outstanding_balance

    ordered = sorted(ledgers.items(), key=lambda item: outstanding_balance(item[1]), reverse=True)
    members = {
        m.id: m
        for m in Member.objects.filter(
            id__in=[mid for mid, _ in ordered[:MAX_ROWS]]
        ).select_related("mpp")
    }

    rows = []
    for member_id, ledger in ordered[:MAX_ROWS]:
        member = members.get(member_id)
        if member is None:
            continue
        balance = outstanding_balance(ledger)
        # The unsettled run: the cycles since the last ZRPAYTM that still leave something owed.
        carrying = [entry for entry in ledger if entry["balance"] > 0]
        cycles = len(carrying)
        charged = sum((entry["ai_charged"] for entry in carrying), Decimal("0"))
        oldest = carrying[0] if carrying else None
        bucket = CARRY_BUILDING if cycles >= 2 else CARRY_ONE_CYCLE
        label, tone = next((lab, t) for key, lab, t in CARRY_BUCKETS if key == bucket)

        def _cycle_label(entry) -> str:
            return f"{entry['from_date'].isoformat()} → {entry['to_date'].isoformat()}"

        rows.append(
            _row(
                id=f"carry-{member_id}",
                bucket=bucket,
                title=member.member_name,
                subtitle=f"{member.member_code} · {member.mpp.mpp_name}",
                detail="Unrecovered AI",
                state={"label": label, "tone": tone},
                metric=_money(balance),
                guidance=(
                    (
                        "Her milk has fallen short of her AI for two or more cycles running, so "
                        "the balance is building rather than clearing. Worth a look before the "
                        "next SUGAM demand carries it forward again — it leads the file as a "
                        "CARRY FORWARDED row until her milk (after the share EMI) covers it."
                    )
                    if cycles >= 2
                    else (
                        "This cycle's milk did not cover her AI after the share EMI, so the "
                        "remainder carries into the next demand as a CARRY FORWARDED row and is "
                        "recovered the moment her pours catch up. Ordinary; nothing to chase."
                    )
                ),
                facts=[
                    fact("Balance owed", _money(balance)),
                    fact("Cycles carrying", cycles),
                    fact("AI charged (unrecovered run)", _money(charged)),
                    fact("Oldest unsettled cycle", _cycle_label(oldest) if oldest else ""),
                    fact("Member code", member.member_code),
                    fact("Collection point", member.mpp.mpp_name),
                ],
                link={
                    "href": f"member-procurement.html?code={member.member_code}",
                    "label": "Open her milk & AI history",
                },
            )
        )
    return rows


# --------------------------------------------------------------------------------------
# The registry
# --------------------------------------------------------------------------------------
def _queue_pending_payments(_filter, _days):
    queryset = pending_payments()
    rows = _pending_payment_rows(queryset)
    return {
        "title": "Pending payments",
        "subtitle": "Collections started and never finished",
        "count": queryset.count(),
        "buckets": PAYMENT_BUCKETS,
        "rows": rows,
    }


def _queue_low_stock(_filter, _days):
    queryset = low_stock_maits()
    rows = _low_stock_rows(queryset)
    return {
        "title": "Low stock",
        "subtitle": f"Maits at or under {settings.LOW_STOCK_THRESHOLD} straws",
        "count": len(rows),
        "buckets": STOCK_BUCKETS,
        "rows": rows,
    }


def _queue_stale_indents(_filter, _days):
    queryset = stale_indents()
    rows = _stale_indent_rows(queryset)
    return {
        "title": "Stale indents",
        "subtitle": f"Nobody has moved these in {STALE_AFTER_DAYS} days",
        "count": queryset.count(),
        "buckets": INDENT_BUCKETS,
        "rows": rows,
    }


def _queue_overdue_checks(_filter, _days):
    queryset = overdue_checks()
    rows = _overdue_rows(queryset)
    return {
        "title": "Overdue checks",
        "subtitle": "Pregnancy checks nobody has walked, by Mait",
        # Checks, not Maits: the card counts checks and this must agree with it.
        "count": queryset.count(),
        "buckets": [],
        "rows": rows,
    }


def _queue_declined_checks(_filter, days):
    queryset = declined_checks(days or DECLINE_WINDOW_DAYS)
    rows = _declined_rows(queryset, days or DECLINE_WINDOW_DAYS)
    return {
        "title": "Owners who declined",
        "subtitle": "Refused checks, by village",
        "count": queryset.count(),
        "buckets": [],
        "rows": rows,
        "windowed": True,
    }


def _queue_carry_forward(_filter, _days):
    ledgers = office_unsettled_ledgers()
    rows = _carry_forward_rows(ledgers)
    return {
        "title": "Unsettled AI",
        "subtitle": "Members carrying an unrecovered AI balance",
        "count": len(ledgers),
        "buckets": CARRY_BUCKETS,
        "rows": rows,
    }


QUEUES = {
    "pending-payments": _queue_pending_payments,
    "low-stock": _queue_low_stock,
    "stale-indents": _queue_stale_indents,
    "overdue-checks": _queue_overdue_checks,
    "declined-checks": _queue_declined_checks,
    # Not a fault and not in the red badge — an informational panel of its own. The dialog
    # shape is the same, so it rides the one queue modal like the rest.
    "carry-forward": _queue_carry_forward,
}


@extend_schema(
    tags=["dashboard"],
    summary="The detail behind one Exceptions card",
    description=(
        "One row per thing needing a human, in a shape shared by every queue so the portal "
        "has one dialog rather than six: `title`, `subtitle`, `detail`, `state`, `metric`, "
        "`when`, `guidance`, `facts` and `link`.\n\n"
        "`queue` is one of `pending-payments`, `low-stock`, `stale-indents`, "
        "`overdue-checks`, `declined-checks`, `carry-forward` (members carrying an "
        "unrecovered AI balance — informational, not a fault). Failed OTPs has its own "
        "endpoint — "
        "`/admin/otp-failures/` — because deciding *why* a code failed needs the attempt "
        "count, the expiry and the clock read together, which is more than a row builder.\n\n"
        "**The predicates are shared with `/dashboard/summary/`**, so a card cannot say four "
        "above a dialog showing eleven.\n\n"
        "`buckets` names the causes present in the queue, for the dialog's filter chips; each "
        "row carries the one it is in. They are causes rather than statuses: a payment "
        "waiting on a farmer's authorisation and one waiting on a Mait's screenshot are the "
        "same status and two different phone calls.\n\n"
        "`?days=` applies only where the queue declares `windowed`."
    ),
    parameters=[
        OpenApiParameter("days", description="Window, where the queue has one", type=int),
    ],
    responses={200: dict},
)
@api_view(["GET"])
@permission_classes([IsAdmin, in_section(PortalSection.EXCEPTIONS)])
def exception_detail(request, queue: str):
    builder = QUEUES.get(queue)
    if builder is None:
        raise NotFound(f"No such queue: {queue}")

    try:
        days = int(request.query_params.get("days", DECLINE_WINDOW_DAYS))
    except (TypeError, ValueError):
        days = DECLINE_WINDOW_DAYS
    days = min(365, max(1, days))

    chosen = request.query_params.get("filter") or ""
    built = builder(chosen, days)
    rows = built["rows"]

    # Counted before the chips narrow anything, so a chip can say how many it will show.
    tally = {}
    for row in rows:
        tally[row.get("bucket", "")] = tally.get(row.get("bucket", ""), 0) + 1

    # Narrowed after the tally, and after the rows are built rather than in SQL: a bucket is
    # a *cause*, worked out from several columns read together — which payment step is
    # missing, whether the push failed — and reproducing that as a queryset would be a second
    # definition of it to keep in step with the first.
    if chosen:
        rows = [row for row in rows if row.get("bucket") == chosen]

    return Response(
        {
            "queue": queue,
            "title": built["title"],
            "subtitle": built["subtitle"],
            "count": built["count"],
            "shown": len(rows),
            "filter": chosen,
            "truncated": len(rows) >= MAX_ROWS,
            "windowed": built.get("windowed", False),
            "window_days": days,
            "buckets": [
                {"key": key, "label": label, "tone": tone, "count": tally.get(key, 0)}
                for key, label, tone in built["buckets"]
            ],
            "results": rows,
        }
    )
