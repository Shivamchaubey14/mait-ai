"""
The zone's coverage map, for a zonal manager: which Mait holds which MPP, and the numbers
behind them.

The assign and search screens (``views.zonal_assign`` / ``views.zonal_lookup``) answer one
code at a time. A zonal doctor running a zone needs what the portal's MPPs screen gives the
office: **every collection point in the zone, each with the Mait it is mapped to**, the ones
nobody covers and the ones held by a Mait who cannot sign in, so they can see the whole round
and put it right from the handset.

Four writes come with it, each the handset twin of one the office already has:

* ``POST /zonal/assignments/`` (in ``views``) — hand a point to a Mait, unchanged.
* ``POST /zonal/mpps/{code}/unassign/`` — take a point off whoever holds it, so it shows as
  needing a Mait rather than sitting on the wrong one.
* ``POST /zonal/maits/{vendor_code}/mobile/`` — correct a Mait's number. It is their sign-in,
  so the same rules as the portal's editor: ten digits starting 6–9, and never a number
  another Mait already uses.
* ``POST /zonal/members/{member_code}/mobile/`` — correct a farmer's number, through the very
  service the portal's Members screen uses (``masterdata.member_mobile``): a reason, the
  number the manager was looking at, an audit entry, and SAP never taking it back.

**The zone is the whole scope.** A point, a Mait or a member outside it is a ``404`` — the
same silence a code that does not exist gets — so nothing here tells a manager what the next
zone along holds. A Mait is in reach when they cover at least one point in the zone.
"""

from __future__ import annotations

import re

from django.db import transaction
from django.db.models import Count, Q
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from apps.core.exceptions import InvalidStateTransition
from apps.core.models import AuditLog
from apps.core.permissions import IsZonalManager
from apps.core.scoping import scope_note, scope_of
from apps.core.services import record_audit
from apps.masterdata.member_mobile import MemberMobileChangeSerializer, change_member_mobile
from apps.masterdata.models import MPP, Mait, Member

#: How many points one page of the map carries. A zone is a few hundred; a phone scrolls 30.
PAGE = 30
PAGE_MAX = 100
#: How many members one point's sheet lists before it asks for a search.
MEMBERS_MAX = 200

FILTERS = ("all", "unassigned", "blocked")


def _int(params, key, default, *, low=0, high=10_000) -> int:
    try:
        return min(high, max(low, int(params.get(key, default))))
    except (TypeError, ValueError):
        return default


def _zone_mpps(request):
    """The zone's live collection points. ``None`` scope (never a manager) is everything."""
    codes = scope_of(request)
    mpps = MPP.objects.filter(is_active=True)
    if codes is not None:
        mpps = mpps.filter(plant_code__in=codes)
    return mpps


def _maits_in_reach(request):
    """Active Maits covering at least one point in the zone — the ones a manager may correct."""
    codes = scope_of(request)
    maits = Mait.objects.filter(is_active=True)
    if codes is not None:
        maits = maits.filter(mpps__plant_code__in=codes).distinct()
    return maits


def _holder(mait) -> dict | None:
    if mait is None:
        return None
    return {
        "id": mait.id,
        "name": mait.name,
        "sahayak_vendor_code": mait.sahayak_vendor_code,
        "mobile_no": mait.mobile_no,
        # Activated means there is a login behind the record. A point held by a Mait without
        # one records nothing while looking assigned — the state the map exists to surface.
        "activated": mait.user_id is not None,
    }


def _point(mpp) -> dict:
    return {
        "mpp_code": mpp.mpp_code,
        "mpp_name": mpp.mpp_name,
        "plant_name": mpp.plant_name,
        "mobile_no": mpp.mobile_no,
        "sahayak_name": mpp.sahayak_name,
        "member_count": getattr(mpp, "member_count", None),
        "mait": _holder(mpp.mait),
    }


def _member(member) -> dict:
    return {
        "id": member.id,
        "member_code": member.member_code,
        "member_name": member.member_name,
        "father_husband_name": member.father_husband_name,
        "mobile_no": member.mobile_no or "",
        "mobile_source": member.mobile_source,
    }


def _not_in_zone(field: str, message: str) -> Response:
    return Response({field: [message]}, status=status.HTTP_404_NOT_FOUND)


# --------------------------------------------------------------------------------------
# The map
# --------------------------------------------------------------------------------------
@extend_schema(
    tags=["zonal"],
    operation_id="zonal_mpps_list",
    summary="Every MPP in the zone, with the Mait it is mapped to",
    description=(
        "The handset twin of the portal's MPPs screen: the zone's live collection points, a "
        "page at a time, each with the Mait who holds it (or `null`) and how many members it "
        "has.\n\n"
        "`filter` is `all` (default), `unassigned` (held by nobody) or `blocked` (held by a "
        "Mait who has never been activated, so nothing can be recorded there). `q` matches "
        "the MPP's TR code or name, or the holder's name or vendor code. `summary` counts the "
        "whole zone, whatever the filter, so the chips can carry their numbers."
    ),
    parameters=[
        OpenApiParameter(name="q", required=False, type=str),
        OpenApiParameter(name="filter", required=False, type=str, enum=list(FILTERS)),
        OpenApiParameter(name="offset", required=False, type=int),
        OpenApiParameter(name="limit", required=False, type=int),
    ],
    responses={200: dict},
)
@api_view(["GET"])
@permission_classes([IsZonalManager])
def zonal_mpps(request):
    params = request.query_params
    zone = _zone_mpps(request)

    summary = zone.aggregate(
        total=Count("id"),
        unassigned=Count("id", filter=Q(mait__isnull=True)),
        blocked=Count("id", filter=Q(mait__isnull=False, mait__user__isnull=True)),
    )

    rows = zone.select_related("mait")
    query = (params.get("q") or "").strip()
    if query:
        rows = rows.filter(
            Q(mpp_code__icontains=query)
            | Q(mpp_name__icontains=query)
            | Q(mait__name__icontains=query)
            | Q(mait__sahayak_vendor_code__icontains=query)
        )
    chosen = params.get("filter") or "all"
    if chosen == "unassigned":
        rows = rows.filter(mait__isnull=True)
    elif chosen == "blocked":
        rows = rows.filter(mait__isnull=False, mait__user__isnull=True)

    count = rows.count()
    offset = _int(params, "offset", 0)
    limit = _int(params, "limit", PAGE, low=1, high=PAGE_MAX)
    page = rows.annotate(member_count=Count("members")).order_by("mpp_name", "mpp_code")[
        offset : offset + limit
    ]

    return Response(
        {
            "count": count,
            "offset": offset,
            "limit": limit,
            "summary": summary,
            "results": [_point(mpp) for mpp in page],
            "scope": scope_note(request),
        }
    )


@extend_schema(
    tags=["zonal"],
    operation_id="zonal_mpp_retrieve",
    summary="One MPP in the zone: its Mait and its members",
    description=(
        "Everything the point's sheet shows: the point, the Mait who holds it, and its "
        f"members with their mobile numbers (at most {MEMBERS_MAX}; `q` narrows by name, "
        "code or number). Outside the zone is a `404`."
    ),
    parameters=[OpenApiParameter(name="q", required=False, type=str)],
    responses={200: dict},
)
@api_view(["GET"])
@permission_classes([IsZonalManager])
def zonal_mpp(request, mpp_code: str):
    mpp = (
        _zone_mpps(request)
        .select_related("mait")
        .annotate(member_count=Count("members"))
        .filter(mpp_code__iexact=mpp_code)
        .first()
    )
    if mpp is None:
        return _not_in_zone("mpp_code", "No such MPP in your zone.")

    members = mpp.members.all()
    query = (request.query_params.get("q") or "").strip()
    if query:
        members = members.filter(
            Q(member_name__icontains=query)
            | Q(member_code__icontains=query)
            | Q(mobile_no__icontains=query)
        )
    members = members.order_by("member_name", "member_code")[:MEMBERS_MAX]

    return Response(
        {
            "mpp": _point(mpp),
            "members": [_member(member) for member in members],
            "members_shown_max": MEMBERS_MAX,
            "scope": scope_note(request),
        }
    )


@extend_schema(
    tags=["zonal"],
    operation_id="zonal_mpp_unassign",
    summary="Take an MPP off whoever holds it",
    description=(
        "Leaves the point with no Mait, so it shows as needing one rather than sitting on the "
        "wrong round. Its members leave the previous Mait's app with it. Audited, naming who "
        "held it. A point already held by nobody answers `already_unassigned: true`."
    ),
    request=None,
    responses={200: dict},
)
@api_view(["POST"])
@permission_classes([IsZonalManager])
def zonal_unassign(request, mpp_code: str):
    with transaction.atomic():
        mpp = (
            _zone_mpps(request)
            .select_for_update()
            .select_related("mait")
            .filter(mpp_code__iexact=mpp_code)
            .first()
        )
        if mpp is None:
            return _not_in_zone("mpp_code", "No such MPP in your zone.")

        previous = mpp.mait
        if previous is None:
            return Response({"mpp": _point(mpp), "moved_from": None, "already_unassigned": True})

        mpp.mait = None
        mpp.save(update_fields=["mait", "updated_at"])

    record_audit(
        action=AuditLog.Action.UPDATE,
        entity_type="mpp",
        entity_id=mpp.id,
        request=request,
        meta={
            "mpp_code": mpp.mpp_code,
            "to": None,
            "from": {"sahayak_vendor_code": previous.sahayak_vendor_code, "name": previous.name},
            "via": "zonal-app",
        },
    )
    return Response(
        {
            "mpp": _point(mpp),
            "moved_from": {
                "sahayak_vendor_code": previous.sahayak_vendor_code,
                "name": previous.name,
            },
            "already_unassigned": False,
        }
    )


# --------------------------------------------------------------------------------------
# Numbers
# --------------------------------------------------------------------------------------
class MaitMobileSerializer(serializers.Serializer):
    """A Mait's number, by the portal editor's rules — it is the number their OTP goes to."""

    mobile_no = serializers.CharField(max_length=20)
    #: The number the manager was looking at. If it has changed since, the save is refused.
    expected_mobile = serializers.CharField(max_length=20, required=False, allow_blank=True)

    def validate_mobile_no(self, value):
        digits = re.sub(r"\D", "", value or "")
        if digits.startswith("91") and len(digits) == 12:
            digits = digits[2:]
        if not re.fullmatch(r"[6-9]\d{9}", digits):
            raise serializers.ValidationError(
                "Indian mobile numbers are ten digits starting 6, 7, 8 or 9."
            )
        clash = Mait.objects.filter(mobile_no=digits)
        if self.context.get("mait") is not None:
            clash = clash.exclude(pk=self.context["mait"].pk)
        if clash.exists():
            # Two Maits on one number is an OTP reaching the wrong person, and the second of
            # them never signing in.
            raise serializers.ValidationError("Another Mait already uses this number.")
        return digits


class MaitMobileChanged(InvalidStateTransition):
    error_code = "mobile-changed"
    default_detail = "This Mait's number was changed while you were editing it."


@extend_schema(
    tags=["zonal"],
    operation_id="zonal_mait_mobile",
    summary="Correct a Mait's mobile number",
    description=(
        "The number is the Mait's sign-in — their OTP goes to it — so it is checked as the "
        "portal checks it: ten digits starting 6–9, and never a number another Mait already "
        "uses. Send `expected_mobile`, the number on screen; if it has changed since, the "
        "answer is `409`. Only a Mait covering at least one MPP in the manager's zone can be "
        "corrected here; anyone else is a `404`. Audited with both numbers."
    ),
    request=MaitMobileSerializer,
    responses={200: dict},
)
@api_view(["POST"])
@permission_classes([IsZonalManager])
def zonal_mait_mobile(request, vendor_code: str):
    mait = (
        _maits_in_reach(request)
        .filter(sahayak_vendor_code__iexact=vendor_code)
        .prefetch_related("mpps")
        .first()
    )
    if mait is None:
        return _not_in_zone("sahayak_vendor_code", "No such Mait in your zone.")

    payload = MaitMobileSerializer(data=request.data, context={"mait": mait})
    payload.is_valid(raise_exception=True)
    data = payload.validated_data

    with transaction.atomic():
        locked = Mait.objects.select_for_update().get(pk=mait.pk)
        before = locked.mobile_no or ""
        expected = data.get("expected_mobile")
        if expected is not None and re.sub(r"\D", "", expected)[-10:] != before[-10:]:
            raise MaitMobileChanged(
                f"Somebody changed this number while you were editing it — it is now "
                f"{before or 'blank'}. Reload and try again."
            )
        if data["mobile_no"] == before:
            raise serializers.ValidationError(
                {"mobile_no": ["That is already the number on file."]}
            )
        locked.mobile_no = data["mobile_no"]
        locked.save(update_fields=["mobile_no", "updated_at"])

    record_audit(
        action=AuditLog.Action.UPDATE,
        entity_type="mait",
        entity_id=locked.id,
        request=request,
        meta={
            "sahayak_vendor_code": locked.sahayak_vendor_code,
            "before": {"mobile_no": before},
            "after": {"mobile_no": locked.mobile_no},
            "via": "zonal-app",
        },
    )
    return Response(
        {
            "mait": {
                "id": locked.id,
                "name": locked.name,
                "sahayak_vendor_code": locked.sahayak_vendor_code,
                "mobile_no": locked.mobile_no,
                "activated": locked.user_id is not None,
            },
            "before": before,
        }
    )


@extend_schema(
    tags=["zonal"],
    operation_id="zonal_member_mobile",
    summary="Correct a member's mobile number",
    description=(
        "The portal's Members-screen change, from the handset: a `reason` is required, send "
        "`expected_mobile` (the number on screen; `409` if it has changed since), and the "
        "number becomes `mobile_source: office`, which no member-master upload replaces. "
        "Audited with both numbers masked. `shared_with` lists other members already on the "
        "number — a warning, since a household often shares a phone. A member outside the "
        "manager's zone is a `404`."
    ),
    request=MemberMobileChangeSerializer,
    responses={200: dict},
)
@api_view(["POST"])
@permission_classes([IsZonalManager])
def zonal_member_mobile(request, member_code: str):
    codes = scope_of(request)
    members = Member.objects.all()
    if codes is not None:
        members = members.filter(mpp__plant_code__in=codes)
    member = members.filter(member_code__iexact=member_code).first()
    if member is None:
        return _not_in_zone("member_code", "No such member in your zone.")

    payload = MemberMobileChangeSerializer(data=request.data)
    payload.is_valid(raise_exception=True)
    data = payload.validated_data
    change = change_member_mobile(
        member_id=member.id,
        mobile_no=data["mobile_no"],
        reason=data["reason"],
        expected_mobile=data.get("expected_mobile"),
        actor=request.user,
        request=request,
    )
    return Response({"member": _member(change.member), "shared_with": change.shared_with})
