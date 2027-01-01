"""
Dashboard endpoints (SRS §6.7, §9.9).

Everything here reads the pre-aggregated tables, never the raw ``ai_event`` rows. With
105k+ members and a growing event volume, computing "this month grouped by district" live
would scan the whole table on every page load, against a P95 target of 400ms (SRS §7).

The exception panels are the exception: they are small, bounded counts of things that are
wrong right now, and a stale answer there is worse than a slightly slower one.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.db.models import Count, Max, Q, Sum
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from apps.accounts.models import PortalSection
from apps.ai_events.models import AIEvent
from apps.core.permissions import IsAdmin, in_section
from apps.core.scoping import apply_scope, scope_note, scope_of
from apps.core.timeframe import end_of_day, local_day, start_of_day
from apps.indents.models import STALE_AFTER_DAYS, IndentRequest
from apps.masterdata.models import Mait
from apps.payments.models import Payment
from apps.pregnancy.models import PregnancyCheck
from apps.pregnancy.oversight import rates_by_mait

from .exception_details import (
    declined_checks,
    low_stock_maits,
    overdue_checks,
    pending_payments,
    stale_indents,
)
from .models import AGGREGATE_LOOKBACK_DAYS, DailyAIAggregate, PlatformMilestone
from .otp_failures import WINDOW_DAYS as OTP_WINDOW_DAYS
from .otp_failures import failed_otp_queue

MAX_EXCEPTION_ROWS = 3

#: How far back the dashboard looks for refused pregnancy checks. A working signal, not a
#: lifetime total — see `_pregnancy`.
DECLINE_WINDOW_DAYS = 30
MAX_TREND_DAYS = 120

# Coverage is reported for the whole network but tabulated for the largest villages only —
# nobody reads three thousand rows, and the summary is what the tiles are for.
MAX_COVERAGE_ROWS = 100
MAX_COVERAGE_DAYS = 365

#: The furthest back the leaderboard will look. A year of a ranked board is already more
#: than anybody reads; past that it is a report, not a screen.
MAX_LEADERBOARD_DAYS = 365


def _completed_between(start, end=None, scope=None):
    """
    Completed events in a range of local days, `end` included.

    `start` of None is every event there has ever been — what the lifetime tile counts.

    Compared against instants rather than `completed_at__date`, which returns nothing at all
    on a MySQL without timezone tables — see `apps.core.timeframe`.

    `scope` is the plant codes this account may count, or None for the whole network. Passed
    in rather than read from the request here, because every tile on the summary calls this
    and one that forgot would report the network total beside four zone figures.
    """
    qs = AIEvent.objects.filter(status=AIEvent.Status.COMPLETED)
    if start is not None:
        qs = qs.filter(completed_at__gte=start_of_day(start))
    if end is not None:
        qs = qs.filter(completed_at__lt=end_of_day(end))
    if scope is not None:
        qs = qs.filter(mpp__plant_code__in=scope)
    return qs.count()


@extend_schema(
    tags=["dashboard"],
    summary="Headline counts and exceptions",
    description=(
        "AI events today, this week, this month and lifetime, the all-time highs, and the "
        "exception queues (SRS §6.7.1, §6.7.2, §6.7.6) and conception rate (§9.11).\n\n"
        "The month comparison is against the *same day* last month, not the whole of it — a "
        "month-to-date total against a completed month always looks like a collapse.\n\n"
        "The unsettled-AI (carry-forward) panel is NOT here — it is a seconds-long computation "
        "and lived on its own endpoint (`/dashboard/carry-forward/`) so the headline tiles and "
        "chart render instantly rather than waiting on it."
    ),
    responses={200: dict},
)
@api_view(["GET"])
@permission_classes([IsAdmin, in_section(PortalSection.DASHBOARD, PortalSection.EXCEPTIONS)])
def summary(request):
    today = timezone.localdate()
    week_start = today - timedelta(days=today.weekday())
    month_start = today.replace(day=1)

    scope = scope_of(request)
    today_count = _completed_between(today, today, scope)
    yesterday_count = _completed_between(
        today - timedelta(days=1), today - timedelta(days=1), scope
    )

    # Same day last month, so a partial month is compared against a partial month.
    last_month_end = month_start - timedelta(days=1)
    last_month_start = last_month_end.replace(day=1)
    same_day_last_month = min(last_month_end, last_month_start + timedelta(days=today.day - 1))

    # All-time highs are a whole-network fact, computed nightly over every plant, so they are
    # withheld from a scoped account rather than shown. "All-time high 32,006" under a tile
    # reading 412 invites exactly one reading — that this zone once did 32,006 — and it is
    # wrong. The tiles simply lose their footnote.
    milestones = {} if scope is not None else {m.kind: m for m in PlatformMilestone.objects.all()}
    highest_month = milestones.get(PlatformMilestone.Kind.HIGHEST_MONTH)
    highest_day = milestones.get(PlatformMilestone.Kind.HIGHEST_DAY)

    first = AIEvent.objects.filter(status=AIEvent.Status.COMPLETED)
    if scope is not None:
        first = first.filter(mpp__plant_code__in=scope)
    first_event = first.order_by("completed_at").values_list("completed_at", flat=True).first()

    delta_percent = None
    if yesterday_count:
        delta_percent = round((today_count - yesterday_count) / yesterday_count * 100, 1)

    return Response(
        {
            "today": today_count,
            "today_delta_percent": delta_percent,
            "this_week": _completed_between(week_start, today, scope),
            "this_month": _completed_between(month_start, today, scope),
            "last_month_to_same_day": _completed_between(
                last_month_start, same_day_last_month, scope
            ),
            "lifetime": _completed_between(None, None, scope),
            "since": first_event.strftime("%b %Y") if first_event else None,
            "highest_day": (
                {"value": highest_day.value, "label": highest_day.label} if highest_day else None
            ),
            "highest_month": (
                {"value": highest_month.value, "label": highest_month.label}
                if highest_month
                else None
            ),
            # Deliberately *not* scoped, and the only thing on this response that is not.
            # These are queues of things that are wrong right now and need a person: a
            # payment stuck in Pratapgarh is somebody's job whoever is looking, and a zone
            # view that hid it would leave it for a colleague who never opens that screen.
            # The scope line under the page title says which figures were narrowed.
            "exceptions": _exceptions(),
            "scope": scope_note(request),
            # Not from the aggregate tables, unlike everything above it: those know nothing
            # about pregnancy, and the alternative was a tile reading 0.0% until somebody
            # remembered to extend the nightly rebuild. It is one grouped query over a table
            # holding one row per insemination, and it is the number this platform is
            # ultimately judged on — worth the read (docs/API_CONTRACT.md §9.11).
            "pregnancy": _pregnancy(request),
            # The unsettled-AI (carry-forward) panel is deliberately NOT here. It rebuilds every
            # member's balance ledger from ~44k procurement rows — seconds, not milliseconds —
            # and bundling it made the fast headline tiles wait on it. It has its own endpoint
            # (`carry_forward` below), which the dashboard loads in parallel, so the numbers land
            # instantly and the panel fills in a beat later.
        }
    )


# The carry-forward panel rebuilds every member's balance ledger from ~44k procurement rows, so
# it is the one part of the dashboard that costs seconds rather than milliseconds. It used to live
# in `summary`, which made the fast headline tiles and chart wait on it; it now has its own
# endpoint the dashboard loads in parallel, so the numbers land instantly. It is also cached: the
# figure only moves when AI events, procurement or final payments are uploaded, it is global
# (unscoped) so one Redis entry serves everyone, and a short TTL keeps the panel's own load fast
# across the dashboard's ~30s beat and every open dashboard.
_CARRY_FORWARD_CACHE_KEY = "dashboard:carry_forward:v1"
_CARRY_FORWARD_TTL_SECONDS = 180


@extend_schema(
    tags=["dashboard"],
    summary="Unsettled-AI (carry-forward) panel",
    description=(
        "Members whose milk has not yet covered their AI charge — the count, the total owed and "
        "the heaviest as sample lines. On its own endpoint rather than in `/dashboard/summary/` "
        "because it is a seconds-long computation and must not hold up the headline tiles. It is "
        "informational (a carry-forward is normal operation, not a fault), so it is kept out of "
        'the red "needs attention" exception badge. Global, not scoped.'
    ),
    responses={200: dict},
)
@api_view(["GET"])
@permission_classes([IsAdmin, in_section(PortalSection.DASHBOARD, PortalSection.EXCEPTIONS)])
def carry_forward(request):
    return Response({"carry_forward": _carry_forward()})


def _carry_forward() -> dict:
    """Cached wrapper over ``_carry_forward_compute`` — see the note above."""
    cached = cache.get(_CARRY_FORWARD_CACHE_KEY)
    if cached is not None:
        return cached
    result = _carry_forward_compute()
    cache.set(_CARRY_FORWARD_CACHE_KEY, result, _CARRY_FORWARD_TTL_SECONDS)
    return result


def _carry_forward_compute() -> dict:
    """The unsettled-AI panel: who is carrying an unrecovered AI balance, and how much in all.

    The count, the total owed and the three heaviest as sample lines, read from the one definition
    `exception_details.office_unsettled_ledgers` gives — the milk carry-forward net of what Finance
    has settled from the MAITs' payment — so this panel, the dialog behind it and the Unsettled AI
    export can never disagree about who still owes. (The SUGAM demand and the MAIT Payment Summary
    read the milk balance *raw*, by design; see `office_unsettled_ledgers`.)

    Not scoped, like the exception queues beside it: a balance is somebody's to settle whoever
    is looking, and the scope line under the title already says which figures were narrowed.
    """
    from apps.dashboard.exception_details import office_unsettled_ledgers
    from apps.masterdata.models import Member
    from apps.masterdata.procurement import outstanding_balance

    ledgers = office_unsettled_ledgers()
    balances = {mid: outstanding_balance(led) for mid, led in ledgers.items()}
    total = sum(balances.values(), Decimal("0"))
    top = sorted(balances.items(), key=lambda item: item[1], reverse=True)[:MAX_EXCEPTION_ROWS]
    members = {
        m.id: m for m in Member.objects.filter(id__in=[mid for mid, _ in top]).select_related("mpp")
    }

    rows = []
    for member_id, balance in top:
        member = members.get(member_id)
        if member is None:
            continue
        rows.append(
            {
                "label": f"{member.member_name} · ₹{balance:,.0f}",
                "meta": f"{member.member_code} · {member.mpp.mpp_name}",
                # Not a fault — informational. Anything but "error" renders as plain muted
                # meta on the card rather than the red the real queues use.
                "severity": "info",
            }
        )

    return {
        "count": len(ledgers),
        "total": str(total),
        "rows": rows,
        "more": max(0, len(ledgers) - len(rows)),
    }


def _pregnancy(request) -> dict:
    """Conception rate, the round nobody is walking, and the yards that turned a Mait away.

    The same arithmetic the pregnancy oversight screen shows, from the same module, so the
    tile and the screen it links to cannot disagree.

    `declined` is the last thirty days rather than all time. It is on the dashboard as a
    working signal — is this happening, and is it getting worse — and a lifetime total answers
    neither: it only ever goes up, so it stops meaning anything within a quarter of go-live.
    """
    today = timezone.localdate()
    checks = apply_scope(PregnancyCheck.objects.all(), request, "ai_event__mpp__plant_code")
    _, overall = rates_by_mait(checks)
    return {
        **overall.as_dict(),
        "overdue": checks.filter(outcome="", due_on__lt=today).count(),
        "declined_30d": checks.filter(
            outcome=PregnancyCheck.Outcome.DECLINED,
            checked_at__gte=timezone.now() - timedelta(days=DECLINE_WINDOW_DAYS),
        ).count(),
    }


def _exceptions() -> dict:
    """
    The queues from SRS §6.7.6, and the two pregnancy queues (§9.11): checks nobody has
    walked, and visits an owner refused.

    Each returns a bounded sample alongside the full count — the count is what tells an admin
    how bad it is, and the sample is what tells them where to start.
    """
    # Every queue below goes through `exception_details`, which is also what the dialog
    # behind each card lists. A card and its detail writing their own filter is how a card
    # comes to say four above a screen showing eleven.
    pending = pending_payments().select_related("ai_event__mpp")
    pending_rows = [
        {
            "label": f"{p.ai_event.mpp.mpp_name} · ₹{p.amount}",
            "meta": f"{(timezone.now() - p.created_at).days} days old",
            "severity": "warning",
        }
        for p in pending.order_by("created_at")[:MAX_EXCEPTION_ROWS]
    ]

    # The queue's definition lives in `otp_failures`, so the count on this card and the rows
    # on the screen behind it cannot drift apart.
    failed = failed_otp_queue().values("mobile_no").annotate(n=Count("id")).order_by("-n")
    failed_rows = [
        {
            "label": f"{row['mobile_no'][:6]}••••",
            # The window, not "today". It said today when the queue was a day long, and a
            # sample line that names the wrong period is worse than one that names none.
            "meta": f"{row['n']} failure(s) in {OTP_WINDOW_DAYS} days",
            "severity": "error",
        }
        for row in failed[:MAX_EXCEPTION_ROWS]
    ]

    low = low_stock_maits()
    low_list = list(low)
    at_zero = sum(1 for row in low_list if (row["total"] or 0) == 0)
    low_rows = []
    if low_list:
        low_rows.append(
            {
                "label": f"{len(low_list)} Maits under {settings.LOW_STOCK_THRESHOLD} straws",
                "meta": "Cannot start many more events",
                "severity": "warning",
            }
        )
    if at_zero:
        low_rows.append(
            {
                "label": f"{at_zero} Maits at zero",
                "meta": "Cannot record events at all",
                "severity": "error",
            }
        )

    stale = stale_indents()
    approved_not_issued = stale.filter(status=IndentRequest.Status.APPROVED).count()
    awaiting = stale.filter(status=IndentRequest.Status.REQUESTED).count()
    stale_rows = []
    if approved_not_issued:
        stale_rows.append(
            {
                "label": "Approved, not issued",
                "meta": f"{approved_not_issued} older than {STALE_AFTER_DAYS} days",
                "severity": "warning",
            }
        )
    if awaiting:
        stale_rows.append(
            {
                "label": "Awaiting approval",
                "meta": f"{awaiting} older than {STALE_AFTER_DAYS} days",
                "severity": "warning",
            }
        )

    # A check nobody did does not stop mattering, and an animal quietly dropped from the
    # round is a conception rate computed over the visits that happened to be convenient. So
    # overdue checks are a queue like any other, sampled by the Mait carrying the most of
    # them — which is the call to make, not the individual animal.
    overdue = overdue_checks()
    overdue_by_mait = overdue.values("mait_id", "mait__name").annotate(n=Count("id")).order_by("-n")
    by_mait = overdue_by_mait[:MAX_EXCEPTION_ROWS]
    overdue_rows = [
        {
            "label": row["mait__name"],
            "meta": f"{row['n']} check(s) overdue",
            # Waiting, not blocked: the Mait can still work, and the animal is still carrying
            # or not whatever anybody does about it today. Yellow, by the rule the Exceptions
            # screen states out loud.
            "severity": "warning",
        }
        for row in by_mait
    ]

    # Refused visits, grouped by village rather than by Mait or by animal. A single owner
    # turning a Mait away on a wet morning is not a problem anybody should be paged about; the
    # same village doing it repeatedly is, and it is an awareness conversation with that
    # collection point rather than anything the Mait can fix on their own round. Windowed to
    # the last thirty days for the same reason the tile is — see `_pregnancy`.
    declined = declined_checks()
    declined_by_mpp = (
        declined.values("ai_event__mpp__mpp_name").annotate(n=Count("id")).order_by("-n")
    )
    declined_rows = [
        {
            "label": row["ai_event__mpp__mpp_name"] or "Unknown village",
            "meta": f"{row['n']} owner(s) declined",
            # Waiting, not blocked, and not anybody's failure. The animal is still in the
            # round — a refusal books the next attempt — so this is yellow like the overdue
            # queue rather than red.
            "severity": "warning",
        }
        for row in declined_by_mpp[:MAX_EXCEPTION_ROWS]
    ]

    return {
        # Every queue states its own `more` — how many rows it left out — rather than letting
        # the screen infer it. The screen's arithmetic was `count - len(rows)`, which only
        # holds where a queue samples the same thing it counts, and exactly one of these does.
        # The other three count events and sample the people or the categories behind them, so
        # subtracting produced a "N more" underneath rows that had already accounted for
        # everything: one Mait line for two overdue checks read as another Mait hiding.
        "pending_payments": {
            # Individual payments, sampled oldest first. The one queue where subtracting was
            # right all along, and it is stated here so it stays right by declaration.
            "count": pending.count(),
            "rows": pending_rows,
            "more": max(0, pending.count() - len(pending_rows)),
        },
        "failed_otps": {
            # Counts failures and samples the numbers behind them: one number that failed
            # eleven times is one row and eleven towards the count.
            "count": sum(row["n"] for row in failed),
            "rows": failed_rows,
            "more": max(0, len(failed) - len(failed_rows)),
        },
        "low_stock": {
            # Two summary lines standing for every low Mait, so nothing is ever left out.
            "count": len(low_list),
            "rows": low_rows,
            "more": 0,
        },
        "stale_indents": {
            # Rows are categories, not indents: the two between them cover every stale one —
            # nobody has looked at it yet, or the office agreed and the depot has not moved.
            "count": stale.count(),
            "rows": stale_rows,
            "more": 0,
        },
        # `more` stated rather than left to be worked out. Every other queue here samples
        # rows of the same thing it counts, so a reader can subtract; this one counts checks
        # and samples Maits, and subtracting gave "1 more" under a row that already accounted
        # for every overdue check on the platform.
        "overdue_checks": {
            "count": overdue.count(),
            "rows": overdue_rows,
            "more": max(0, overdue_by_mait.count() - len(overdue_rows)),
        },
        # Counts refusals and samples the villages behind them, so `more` is stated the same
        # way the overdue queue states it rather than subtracted.
        "declined_checks": {
            "count": declined.count(),
            "rows": declined_rows,
            "more": max(0, declined_by_mpp.count() - len(declined_rows)),
        },
    }


@extend_schema(
    tags=["dashboard"],
    summary="AI events per day",
    description=(
        "Completed and pending-payment counts per day, for the trend chart (SRS §6.7.3).\n\n"
        "Every day in the window is returned, including the empty ones. A chart that skips "
        "quiet days silently compresses time and makes a bad week look normal.\n\n"
        "The last few days are counted from the events themselves rather than from the "
        "aggregate tables, because the hourly job is still rewriting them; older days come "
        "off the aggregate. So the recent end of this series always agrees with "
        "`/dashboard/summary/`, however long ago the job last ran."
    ),
    parameters=[
        OpenApiParameter("days", description="Window size, up to 120. Default 30.", type=int),
        OpenApiParameter("district_code", description="Restrict to one district.", type=str),
    ],
    responses={200: dict},
)
@api_view(["GET"])
@permission_classes([IsAdmin, in_section(PortalSection.DASHBOARD)])
def trends(request):
    try:
        days = min(MAX_TREND_DAYS, max(1, int(request.query_params.get("days", 30))))
    except (TypeError, ValueError):
        days = 30

    end = timezone.localdate()
    start = end - timedelta(days=days - 1)

    district = request.query_params.get("district_code")
    scope = scope_of(request)

    # The recent tail is read live, and only the days before it come off the aggregate.
    #
    # The aggregate is authoritative for a day only once the hourly job has stopped rewriting
    # it, and that job rewrites the last `AGGREGATE_LOOKBACK_DAYS` days wholesale — an event
    # captured offline can arrive hours late and land on one of them. So every day inside that
    # window is either missing (no run since midnight), an hour behind, or about to change.
    #
    # Only today used to be overlaid, which fixed half of one contradiction and left the other
    # half on screen: `summary` counts today *and yesterday* live for the "on yesterday" delta
    # above this chart, so the tile would report a rise over a yesterday the chart was drawing
    # as a flat line. On the no-Docker dev path, where no worker runs at all, that flat line
    # was every day since somebody last ran `rebuild_ai_aggregates` by hand.
    #
    # It costs the tail, not the window: settled days stay on the aggregate, which is what it
    # is for, and the tail is bounded by the job's own look-back rather than by this view's.
    # `summary` bounds its own counts the same way against the same §7 target.
    #
    # ...but only where the aggregate has actually run. The hourly job can fall a long way
    # behind — on a deployment where it runs by hand it is whatever the last rebuild left — and
    # then every day between the aggregate's newest row and the two-day tail has no slice at all
    # and would read as zero: the chart drawn flat across days that were in fact busy (the
    # reported symptom — Oct's data present, early November a dead flat line to a live spike at
    # the end). So the live read also reaches back to the day after the newest aggregated row
    # whenever that is earlier than the standard tail. The aggregate stays authoritative for the
    # days it has — a settled day survives its events being purged — and the hole a stalled job
    # leaves is counted live rather than shown as zero.
    settled = DailyAIAggregate.objects.filter(date__gte=start, date__lte=end)
    if district:
        settled = settled.filter(district_code=district)
    if scope is not None:
        # The denormalised column, which is what it was added for: this is the one read on
        # the dashboard that touches every settled day in the window.
        settled = settled.filter(plant_code__in=scope)

    # The newest aggregated day this window can trust. None when the aggregate has nothing for
    # this scope — then the whole window is read live, which is the right answer for a database
    # whose aggregate job has never run.
    agg_max = settled.aggregate(m=Max("date"))["m"]
    standard_tail = max(start, end - timedelta(days=AGGREGATE_LOOKBACK_DAYS))
    if agg_max is None:
        live_from = start
    else:
        live_from = max(start, min(standard_tail, agg_max + timedelta(days=1)))

    settled = settled.filter(date__lt=live_from)
    by_day = {
        row["date"]: row["total"] for row in settled.values("date").annotate(total=Sum("ai_count"))
    }

    # Bucketed here rather than by TruncDate, which compiles to a CONVERT_TZ that is NULL on a
    # MySQL without timezone tables — it would drop every row silently rather than raise (see
    # `apps.core.timeframe`). A few days of events, so the rows fit in memory by construction.
    live_qs = AIEvent.objects.filter(
        status=AIEvent.Status.COMPLETED,
        completed_at__gte=start_of_day(live_from),
        completed_at__lt=end_of_day(end),
    )
    if district:
        live_qs = live_qs.filter(mpp__district_code=district)
    if scope is not None:
        live_qs = live_qs.filter(mpp__plant_code__in=scope)

    for completed_at in live_qs.values_list("completed_at", flat=True):
        day = local_day(completed_at)
        by_day[day] = by_day.get(day, 0) + 1

    # Pending payments are read live: they are by definition not yet aggregated, and the
    # number is small. Small enough that the day each one falls on is worked out here rather
    # than asked of the database, which cannot answer it without timezone tables.
    pending_qs = AIEvent.objects.filter(
        status=AIEvent.Status.PAYMENT_PENDING, created_at__gte=start_of_day(start)
    )
    if district:
        pending_qs = pending_qs.filter(mpp__district_code=district)
    if scope is not None:
        pending_qs = pending_qs.filter(mpp__plant_code__in=scope)

    pending_by_day: dict = {}
    for created_at in pending_qs.values_list("created_at", flat=True):
        day = local_day(created_at)
        pending_by_day[day] = pending_by_day.get(day, 0) + 1

    results = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        results.append(
            {
                "date": day.isoformat(),
                "label": day.strftime("%d %b"),
                "short_label": day.strftime("%a"),
                "completed": by_day.get(day, 0),
                "pending": pending_by_day.get(day, 0),
            }
        )

    return Response(
        {
            "days": days,
            "district_code": district,
            "results": results,
            "scope": scope_note(request),
        }
    )


#: The most GPS points one geo read returns. A map of where the work happened is a shape, not a
#: register — past a few thousand marks the belt is already drawn and the rest is weight on the
#: wire and the browser. The newest points are kept, so the map always shows the current picture.
MAX_GEO_POINTS = 6000
#: How far back the geo map reaches by default, and the furthest it will. Wider than the trend
#: chart because a belt is a season's shape, not a fortnight's.
GEO_DEFAULT_DAYS = 120
MAX_GEO_DAYS = 365


@extend_schema(
    tags=["dashboard"],
    summary="Where AI was made — GPS points for the map",
    description=(
        "The location of each completed insemination that carries one, for the dashboard's "
        "Uttar Pradesh map (SRS §6.7). The portal shades each district by how many points fall "
        "in it and overlays the points themselves, so the belts where the work is happening "
        "read at a glance.\n\n"
        "Points only — the district tally is computed in the browser against the bundled UP "
        "district outlines, from the same points the overlay draws, so the shading and the dots "
        "can never disagree. The newest `MAX_GEO_POINTS` in the window are returned; a capture "
        "with no GPS (a photo taken with location off) simply is not on the map."
    ),
    parameters=[
        OpenApiParameter(
            "days",
            description=f"Window, up to {MAX_GEO_DAYS}. Default {GEO_DEFAULT_DAYS}.",
            type=int,
        ),
    ],
    responses={200: dict},
)
@api_view(["GET"])
@permission_classes([IsAdmin, in_section(PortalSection.DASHBOARD)])
def ai_geo(request):
    try:
        days = min(MAX_GEO_DAYS, max(1, int(request.query_params.get("days", GEO_DEFAULT_DAYS))))
    except (TypeError, ValueError):
        days = GEO_DEFAULT_DAYS

    end = timezone.localdate()
    start = end - timedelta(days=days - 1)
    scope = scope_of(request)

    # Completed events that carry a pin. `gps_lat=0` is the "no fix" sentinel some handsets write
    # instead of null, so it is excluded alongside the nulls — a cluster of events pinned to the
    # Atlantic off Africa (0,0) is not a belt. Bounded by instants, never `completed_at__date`,
    # which is a CONVERT_TZ that returns nothing on a MySQL without timezone tables.
    qs = AIEvent.objects.filter(
        status=AIEvent.Status.COMPLETED,
        completed_at__gte=start_of_day(start),
        completed_at__lt=end_of_day(end),
        gps_lat__isnull=False,
        gps_lng__isnull=False,
    ).exclude(gps_lat=0, gps_lng=0)
    if scope is not None:
        qs = qs.filter(mpp__plant_code__in=scope)

    # Newest first, capped: the map is a shape, and the current shape is what the newest points
    # draw. Rounded to ~11 m — finer than a map of a state can show, and enough to keep two yards
    # in one village apart — which also collapses repeat visits to one pin on the wire.
    rows = qs.order_by("-completed_at").values_list("gps_lat", "gps_lng")[:MAX_GEO_POINTS]
    points = [[round(float(lat), 4), round(float(lng), 4)] for lat, lng in rows]

    return Response(
        {
            "days": days,
            "count": len(points),
            "capped": len(points) >= MAX_GEO_POINTS,
            # [lat, lng] pairs, the order Leaflet takes them in.
            "points": points,
            "scope": scope_note(request),
        }
    )


def _leaderboard_range(request) -> tuple[date, date]:
    """
    The days the board covers, as inclusive local dates.

    Three ways of asking, in order of precedence. An explicit `date_from`/`date_to` wins; then
    `days`, the older form, meaning the last N days ending today; then the default of thirty.

    Everything is clamped rather than refused. A leaderboard is a thing somebody scrubs a date
    picker across, and half-typed dates arrive constantly — answering for the nearest sensible
    window is better than a 400 that empties the screen mid-keystroke. The one thing not
    clamped away is the order: a range typed backwards is swapped, because that is what was
    meant, and returning nothing would look like a fortnight in which nobody worked.
    """
    params = request.query_params
    today = timezone.localdate()

    start = _parse_day(params.get("date_from"))
    end = _parse_day(params.get("date_to"))

    if start is None and end is None:
        try:
            days = int(params.get("days", 30))
        except (TypeError, ValueError):
            days = 30
        days = min(MAX_LEADERBOARD_DAYS, max(1, days))
        return today - timedelta(days=days - 1), today

    if start is None:
        start = end - timedelta(days=29)
    if end is None:
        end = min(today, start + timedelta(days=29))
    if start > end:
        start, end = end, start

    # Never past today: a range running into next week reads as a quiet fortnight rather than
    # as a question nobody can answer.
    end = min(end, today)
    start = min(start, end)
    if (end - start).days + 1 > MAX_LEADERBOARD_DAYS:
        start = end - timedelta(days=MAX_LEADERBOARD_DAYS - 1)
    return start, end


def _parse_day(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


#: The board is ranked, so it is bounded. Two hundred is past the point where anybody reads
#: down a ranking and well past the roster of working Maits; the response says how many there
#: were, so a truncated board can say so rather than look like the whole answer.
MAX_LEADERBOARD_ROWS = 200


@extend_schema(
    tags=["dashboard"],
    summary="Per-Mait performance",
    description=(
        "AI count and collections per Mait over a date range, ranked by count (SRS §6.7.4).\n\n"
        "`?date_from=` and `?date_to=` are inclusive local days. `?days=N` is the older form "
        "and still works, meaning the last N days ending today. Neither given means the last "
        "30 days.\n\n"
        "**The recent tail is counted live and only the older days come off the aggregate**, "
        "the same split `/dashboard/trends/` makes and for the same reason: the hourly job "
        "rewrites the last `AGGREGATE_LOOKBACK_DAYS` days wholesale, so a day inside that "
        "window is either missing, an hour behind, or about to change. This used to overlay "
        "only today, which left yesterday reading off a table that was still being written — "
        "and on a deployment with no worker running, every day since somebody last ran "
        "`rebuild_ai_aggregates` by hand.\n\n"
        "`count` is how many Maits worked in the range; `results` is the top "
        "`MAX_LEADERBOARD_ROWS` of them."
    ),
    parameters=[
        OpenApiParameter("date_from", description="YYYY-MM-DD, inclusive", type=str),
        OpenApiParameter("date_to", description="YYYY-MM-DD, inclusive", type=str),
        OpenApiParameter("days", description="Last N days ending today", type=int),
    ],
    responses={200: dict},
)
@api_view(["GET"])
@permission_classes([IsAdmin, in_section(PortalSection.LEADERBOARD)])
def mait_performance(request):
    start, end = _leaderboard_range(request)
    scope = scope_of(request)

    # The recent tail is read live and only the days before it come off the aggregate.
    #
    # `trends` sets this out at length and the reasoning is identical: the aggregate is
    # authoritative for a day only once the hourly job has stopped rewriting it, and that job
    # rewrites the last `AGGREGATE_LOOKBACK_DAYS` days wholesale. Overlaying only *today* —
    # which is what this did — fixed the visible half and left yesterday reading off a table
    # still being written.
    #
    # **The tail is anchored to today, not to the end of the range.** `trends` always ends
    # today so the two are the same thing there; here they are not, and taking the tail from
    # `end` silently dropped the last two days of every historical range — a board for August,
    # asked for in September, lost the 30th and the 31st to a live query that found nothing
    # because those days are long settled.
    today = timezone.localdate()
    live_from = max(start, today - timedelta(days=AGGREGATE_LOOKBACK_DAYS))
    # Half-open, and never past the end of the range: a range wholly inside the settled days
    # reads entirely off the aggregate, which is what it is for.
    settled_until = min(end + timedelta(days=1), live_from)

    settled_rows = DailyAIAggregate.objects.filter(date__gte=start, date__lt=settled_until)
    if scope is not None:
        settled_rows = settled_rows.filter(plant_code__in=scope)
    settled = settled_rows.values("mait_id", "mait__name", "mait__sahayak_vendor_code").annotate(
        ai_count=Sum("ai_count"),
        collected=Sum("amount_collected"),
        cod=Sum("cod_amount"),
        online=Sum("online_amount"),
    )

    totals: dict[int, dict] = {}
    for row in settled:
        totals[row["mait_id"]] = {
            "mait_id": row["mait_id"],
            "name": row["mait__name"],
            "sahayak_vendor_code": row["mait__sahayak_vendor_code"],
            "ai_count": row["ai_count"] or 0,
            "collected": row["collected"] or 0,
            "cod": row["cod"] or 0,
            "online": row["online"] or 0,
        }

    def slot(mait_id: int, name: str, code: str) -> dict:
        """The running total for one Mait, created on first sight."""
        return totals.setdefault(
            mait_id,
            {
                "mait_id": mait_id,
                "name": name,
                "sahayak_vendor_code": code,
                "ai_count": 0,
                "collected": 0,
                "cod": 0,
                "online": 0,
            },
        )

    # Bounded by instants rather than by `completed_at__date`, which compiles to a CONVERT_TZ
    # that is NULL on a MySQL without timezone tables loaded — the failure `apps.core.timeframe`
    # exists to prevent, and one that would silently drop every row rather than raise.
    # Only where the range actually reaches into the unsettled window. A range that ended a
    # month ago has no live part, and running the query anyway would be a table scan returning
    # nothing.
    live_qs = AIEvent.objects.filter(
        status=AIEvent.Status.COMPLETED,
        completed_at__gte=start_of_day(live_from),
        completed_at__lt=end_of_day(end),
    )
    if scope is not None:
        live_qs = live_qs.filter(mpp__plant_code__in=scope)
    live_events = (
        live_qs.values("mait_id", "mait__name", "mait__sahayak_vendor_code").annotate(n=Count("id"))
        if end >= live_from
        else []
    )
    for row in live_events:
        slot(row["mait_id"], row["mait__name"], row["mait__sahayak_vendor_code"])[
            "ai_count"
        ] += row["n"]

    # The same split the aggregate keeps, computed the same way as `_money_for_slice`: only
    # verified payments count, because an unconfirmed one is money nobody has yet agreed
    # changed hands.
    money_qs = Payment.objects.filter(
        status=Payment.Status.VERIFIED,
        ai_event__completed_at__gte=start_of_day(live_from),
        ai_event__completed_at__lt=end_of_day(end),
    )
    if scope is not None:
        money_qs = money_qs.filter(ai_event__mpp__plant_code__in=scope)
    live_money = (
        money_qs.values("ai_event__mait_id").annotate(
            total=Sum("amount"),
            cod=Sum("amount", filter=Q(mode=Payment.Mode.COD)),
            online=Sum("amount", filter=Q(mode=Payment.Mode.ONLINE)),
        )
        if end >= live_from
        else []
    )
    for row in live_money:
        entry = totals.get(row["ai_event__mait_id"])
        # No entry means a verified payment against an event this window does not hold, which
        # the join above makes impossible. Skipped rather than invented: a name is not
        # available here, and a row on the leaderboard with money and no inseminations would
        # be the worst kind of wrong.
        if entry is None:
            continue
        entry["collected"] += row["total"] or 0
        entry["cod"] += row["cod"] or 0
        entry["online"] += row["online"] or 0

    # Ordered here rather than in SQL, because the live tail is only merged in now and a Mait
    # who did twenty this morning has to be able to reach the top of the board. The vendor code
    # settles ties, so two Maits on the same count do not swap places between two loads of
    # unchanged data.
    ranked = sorted(totals.values(), key=lambda e: (-e["ai_count"], e["sahayak_vendor_code"] or ""))

    return Response(
        {
            "date_from": start.isoformat(),
            "date_to": end.isoformat(),
            "days": (end - start).days + 1,
            # Everyone who worked in the range, so a truncated board can say what it left out
            # rather than presenting the top two hundred as the whole roster.
            "count": len(ranked),
            "scope": scope_note(request),
            # Summed over everybody, not over the rows returned. The screen states what the
            # range holds, and a total that quietly stopped at the two-hundredth Mait would
            # be a smaller number presented in the same words.
            "totals": {
                "ai_count": sum(e["ai_count"] for e in ranked),
                "amount_collected": str(sum((e["collected"] for e in ranked), Decimal("0"))),
                "cod_amount": str(sum((e["cod"] for e in ranked), Decimal("0"))),
                "online_amount": str(sum((e["online"] for e in ranked), Decimal("0"))),
            },
            "results": [
                {
                    "mait_id": e["mait_id"],
                    "name": e["name"],
                    "sahayak_vendor_code": e["sahayak_vendor_code"],
                    "ai_count": e["ai_count"],
                    "amount_collected": str(e["collected"]),
                    "cod_amount": str(e["cod"]),
                    "online_amount": str(e["online"]),
                }
                for e in ranked[:MAX_LEADERBOARD_ROWS]
            ],
        }
    )


@extend_schema(
    tags=["dashboard"],
    summary="MPP coverage",
    description=(
        "Members served versus total members per MPP for a window (SRS §6.7.5). Coverage is "
        "what tells the business where the service is reaching people and where it is not: a "
        "member counts once however many inseminations they bought, so an MPP cannot look "
        "covered because one farmer is a heavy user.\n\n"
        "`summary` is the whole network — every active MPP that has members. `results` is the "
        "leaderboard's worth of that, the largest MPPs by member count, so the two must not be "
        "confused: totalling `results` describes the villages shown and nothing more."
    ),
    parameters=[
        OpenApiParameter(
            "days",
            int,
            description=(
                "Window in days, counted on `completed_at`. Default 30, capped at "
                f"{MAX_COVERAGE_DAYS}."
            ),
        )
    ],
    responses={200: dict},
)
@api_view(["GET"])
@permission_classes([IsAdmin, in_section(PortalSection.MPPS)])
def mpp_coverage(request):
    from apps.masterdata.models import MPP

    try:
        days = min(MAX_COVERAGE_DAYS, max(1, int(request.query_params.get("days", 30))))
    except (TypeError, ValueError):
        days = 30

    # An instant, never `completed_at__date` — see `apps.core.timeframe` for why that returns
    # nothing at all here, and why this is also the form the index can serve.
    window_start = start_of_day(timezone.localdate() - timedelta(days=days - 1))

    # Every active MPP with members, not a page of them. The tiles on the coverage screen speak
    # for the network, and a network total computed from the hundred biggest villages is a
    # different number wearing the same label.
    #
    # This does group over ai_event, which the rest of this module avoids — but it groups by
    # MPP, and there are thousands of MPPs rather than millions. The window is what keeps it
    # off the whole table, and `aievent_completed_idx` is what serves the window.
    scope = scope_of(request)
    covered = MPP.objects.filter(is_active=True)
    if scope is not None:
        covered = covered.filter(plant_code__in=scope)

    ranked = (
        covered.annotate(
            total_members=Count("members", distinct=True),
            served=Count(
                "ai_events__member",
                filter=Q(
                    ai_events__status=AIEvent.Status.COMPLETED,
                    ai_events__completed_at__gte=window_start,
                ),
                distinct=True,
            ),
        )
        .filter(total_members__gt=0)
        .select_related("mait")
        .order_by("-total_members")
    )

    network = list(ranked)
    members = sum(r.total_members for r in network)
    # A member belongs to exactly one MPP and is counted once within it, so this sums cleanly.
    served = sum(r.served for r in network)

    def as_row(r):
        return {
            "mpp_code": r.mpp_code,
            "mpp_name": r.mpp_name,
            "district_code": r.district_code,
            "total_members": r.total_members,
            "members_served": r.served,
            "coverage_percent": round(r.served / r.total_members * 100, 1),
            # Zero coverage has three different causes and three different fixes: nobody is
            # assigned, somebody is assigned but cannot log in, or they can and have not been.
            # The screen cannot tell them apart without being told which.
            "mait_code": r.mait.sahayak_vendor_code if r.mait_id else "",
            "mait_name": r.mait.name if r.mait_id else "",
            "mait_activated": bool(r.mait_id and r.mait.user_id),
        }

    return Response(
        {
            "days": days,
            "summary": {
                "mpps": len(network),
                "members": members,
                "members_served": served,
                "coverage_percent": round(served / members * 100, 1) if members else 0.0,
                "mpps_above_40": sum(1 for r in network if r.served / r.total_members >= 0.4),
                "mpps_at_zero": sum(1 for r in network if not r.served),
            },
            "rows_shown": min(len(network), MAX_COVERAGE_ROWS),
            "scope": scope_note(request),
            "results": [as_row(r) for r in network[:MAX_COVERAGE_ROWS]],
        }
    )


@extend_schema(
    tags=["dashboard"],
    summary="Maits awaiting a mobile number",
    description=(
        "2,886 of 3,110 Sahayak records arrive from SAP with no mobile number, and OTP is a "
        "Mait's only way in (docs/DATA_FINDINGS.md §1). Surfaced on the dashboard because it "
        "blocks rollout, not because it is a curiosity."
    ),
    responses={200: dict},
)
@api_view(["GET"])
@permission_classes([IsAdmin, in_section(PortalSection.DASHBOARD, PortalSection.MAITS)])
def activation_readiness(request):
    total = Mait.objects.filter(is_active=True).count()
    activated = Mait.objects.filter(is_active=True, user__isnull=False).count()
    no_mobile = Mait.objects.filter(is_active=True, mobile_no="").count()

    return Response(
        {
            "total_maits": total,
            "activated": activated,
            "awaiting_activation": total - activated,
            "without_mobile": no_mobile,
            "can_be_activated_now": total - activated - no_mobile,
        }
    )
