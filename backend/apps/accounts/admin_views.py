"""
Admin user management (SRS §6.8, §9.10).

Creating logins and handing out roles is the most privileged thing the API does, so every
action here is audit-logged with the acting admin — an account that appears without a trace
of who created it is exactly what an audit is meant to catch.
"""

from __future__ import annotations

from django.db import transaction
from django.db.models import Prefetch, Q
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import extend_schema
from rest_framework import filters, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.models import AuditLog
from apps.core.permissions import IsAdmin, in_section
from apps.core.services import record_audit
from apps.masterdata.models import MPP, Mait

from .admin_serializers import (
    AdminUserCreateSerializer,
    AdminUserSerializer,
    AdminUserUpdateSerializer,
    MaitActivationSerializer,
    MaitUpdateSerializer,
)
from .models import PortalSection, Role, User


@extend_schema(tags=["auth"])
class AdminUserViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Platform user administration (SRS §9.10)."""

    permission_classes = [IsAdmin]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["role", "is_active"]
    search_fields = ["username", "full_name", "mobile_no"]
    ordering_fields = ["created_at", "username", "last_login_at"]
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_queryset(self):
        return User.objects.select_related("mait_profile").prefetch_related(
            Prefetch("mait_profile__mpps", queryset=MPP.objects.only("id", "mait_id"))
        )

    def get_serializer_class(self):
        if self.action == "create":
            return AdminUserCreateSerializer
        if self.action in ("update", "partial_update"):
            return AdminUserUpdateSerializer
        return AdminUserSerializer

    # This viewset backs three sidebar sections, not one. The account list is Users & roles,
    # the roster and activation queue are Maits, and coverage is edited from both Maits and
    # Assignment — so the section is a property of the action rather than of the class.
    SECTION_BY_ACTION = {
        "maits": (PortalSection.MAITS, PortalSection.ASSIGNMENTS),
        "maits_export": (PortalSection.MAITS, PortalSection.ASSIGNMENTS),
        "update_mait": (PortalSection.MAITS, PortalSection.ASSIGNMENTS),
        "pending_maits": (PortalSection.MAITS,),
        "activate_mait": (PortalSection.MAITS,),
        # The activation screen reads the account list to show who already has a login, so
        # Maits reaches it too. Creating and amending accounts does not.
        "list": (PortalSection.USERS, PortalSection.MAITS),
        "retrieve": (PortalSection.USERS, PortalSection.MAITS),
        "portal_sections": (PortalSection.USERS,),
    }

    def get_permissions(self):
        sections = self.SECTION_BY_ACTION.get(self.action, (PortalSection.USERS,))
        return [IsAdmin(), in_section(*sections)()]

    @extend_schema(
        summary="Create an office account",
        description=(
            "Maits are not created here. They are activated from an existing Mait record via "
            "`/admin/users/activate-mait/`, so every field login traces back to a real one."
        ),
        request=AdminUserCreateSerializer,
        responses={201: AdminUserSerializer},
    )
    def create(self, request, *args, **kwargs):
        serializer = AdminUserCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()

        record_audit(
            action=AuditLog.Action.CREATE,
            entity_type="user",
            entity_id=user.id,
            request=request,
            meta={"username": user.username, "role": user.role},
        )
        return Response(AdminUserSerializer(user).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Update, activate or deactivate an account",
        request=AdminUserUpdateSerializer,
        responses={200: AdminUserSerializer},
    )
    def partial_update(self, request, *args, **kwargs):
        user = self.get_object()

        # Nobody edits their own access. An Admin holding Users & roles could otherwise
        # untick it and lock themselves out of the only screen that could put it back —
        # and the recovery is a Super Admin, who may be on leave.
        if "portal_sections" in request.data and user.id == request.user.id:
            return Response(
                {
                    "portal_sections": [
                        "You cannot change your own portal access. " "Ask another administrator."
                    ]
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Nor their own zones, and for the sharper version of the same reason. Access decides
        # which screens somebody opens; zones decide how much of the network they see through
        # them — so an account that could edit its own would simply untick every zone and read
        # the lot. Handing out reach is a thing done *to* an account by somebody else.
        if "app_sections" in request.data and user.id == request.user.id:
            return Response(
                {"app_sections": ["You cannot change your own app sections."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if "zones" in request.data and user.id == request.user.id:
            return Response(
                {"zones": ["You cannot change your own zones. Ask another administrator."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        before = {
            "username": user.username,
            "is_active": user.is_active,
            # The fixed-login switch is a sign-in bypass, so who turned it on or off for whom is
            # exactly the kind of thing the audit trail exists to answer.
            "fixed_otp_enabled": user.fixed_otp_enabled,
            "role": user.role,
            "mobile_no": user.mobile_no,
            "portal_sections": user.allowed_sections,
            # Recorded alongside the sections for the same reason: both decide what this
            # account can reach, and "their numbers changed last Tuesday" needs an answer.
            "zones": sorted(user.zones.values_list("code", flat=True)),
        }

        serializer = AdminUserUpdateSerializer(user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()

        record_audit(
            action=AuditLog.Action.UPDATE,
            entity_type="user",
            entity_id=user.id,
            request=request,
            meta={
                "before": before,
                "after": {
                    "username": user.username,
                    "is_active": user.is_active,
                    "fixed_otp_enabled": user.fixed_otp_enabled,
                    "role": user.role,
                    "mobile_no": user.mobile_no,
                    "portal_sections": user.allowed_sections,
                    "zones": sorted(user.zones.values_list("code", flat=True)),
                },
                # Never record whether a password was involved beyond the fact of it.
                "password_reset": "password" in request.data,
            },
        )
        return Response(AdminUserSerializer(user).data)

    @extend_schema(
        summary="The portal's sections",
        description=(
            "Every section an Admin account can be given, in sidebar order — the catalogue "
            "the access editor on Users & roles builds its list from.\n\n"
            "Served rather than hardcoded in the portal so the two cannot drift: a section "
            "added here appears in the editor without a second edit, and one the API has "
            "never heard of can never be ticked."
        ),
        responses={200: dict},
    )
    @action(detail=False, methods=["get"], url_path="portal-sections")
    def portal_sections(self, request):
        return Response(
            {
                "results": [{"key": key, "label": label} for key, label in PortalSection.choices],
                "count": len(PortalSection.values),
            }
        )

    @extend_schema(
        summary="Activate a Mait",
        description=(
            "Gives an existing Mait record a login and sets the mobile number their OTP will "
            "be sent to.\n\n"
            "The number is set here because SAP records routinely arrive without one, and "
            "OTP is a Mait's only way in. No password is created — that is what keeps OTP "
            "the sole route into a field account."
        ),
        request=MaitActivationSerializer,
        responses={201: AdminUserSerializer},
    )
    @action(detail=False, methods=["post"], url_path="activate-mait")
    def activate_mait(self, request):
        serializer = MaitActivationSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        user = serializer.save()

        record_audit(
            action=AuditLog.Action.CREATE,
            entity_type="user",
            entity_id=user.id,
            request=request,
            meta={
                "username": user.username,
                "role": Role.MAIT,
                "sahayak_vendor_code": request.data.get("sahayak_vendor_code"),
                "activated": True,
            },
        )
        return Response(AdminUserSerializer(user).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Maits awaiting activation",
        description=(
            "Maits with no login yet, so an admin can work through them. "
            "`needs_mobile` flags the ones whose SAP record has no number — those cannot "
            "receive an OTP until one is supplied at activation.\n\n"
            "Filter the list with `?search=<name or code>` — the queue runs to hundreds, and "
            "the activation form searches it so the right person is found without scrolling. "
            "The `summary` counts stay on the whole backlog, not the search."
        ),
        responses={200: dict},
    )
    @action(detail=False, methods=["get"], url_path="pending-maits")
    def pending_maits(self, request):
        base = Mait.objects.filter(user__isnull=True, is_active=True)
        # Counted over the whole backlog, before any search narrows it — the hint under the form
        # reports the size of the queue, which a search-filtered count would understate.
        pending_total = base.count()
        without_mobile = base.filter(mobile_no="").count()

        pending = base.order_by("name")
        search = (request.query_params.get("search") or "").strip()
        if search:
            pending = pending.filter(
                Q(name__icontains=search) | Q(sahayak_vendor_code__icontains=search)
            )

        page = self.paginate_queryset(pending)
        rows = [
            {
                "sahayak_vendor_code": m.sahayak_vendor_code,
                "name": m.name,
                "mobile_no": m.mobile_no,
                "needs_mobile": not m.mobile_no,
                "mpp_count": m.mpps.count(),
            }
            for m in page
        ]
        response = self.get_paginated_response(rows)
        response.data["summary"] = {
            "pending_total": pending_total,
            "without_mobile": without_mobile,
        }
        return response

    @extend_schema(
        summary="Correct one Mait's number or coverage",
        description=(
            "Mobile and MPP coverage together, because they are corrected together — an "
            "operator on the phone to a Sahayak fixes both in one conversation.\n\n"
            "`mpp_codes` is the complete set this Mait covers, not an addition: MPPs missing "
            "from it are unassigned. Every field is optional and absence leaves it alone.\n\n"
            "The assignment is what scopes a Mait's whole app, so this moves MPPs and their "
            "members between Maits (SRS §6.2.2–6.2.3).\n\n"
            "`exclude_from_payout` marks a training / demo account, which the Mait payment "
            "report and its workbook leave out."
        ),
        request=MaitUpdateSerializer,
        responses={200: dict},
    )
    @action(detail=False, methods=["patch"], url_path=r"maits/(?P<vendor_code>[^/.]+)")
    def update_mait(self, request, vendor_code=None):
        try:
            mait = Mait.objects.get(sahayak_vendor_code=vendor_code)
        except Mait.DoesNotExist:
            return Response({"detail": "No such Mait."}, status=status.HTTP_404_NOT_FOUND)

        serializer = MaitUpdateSerializer(data=request.data)
        serializer.instance = mait
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        before = {
            "mobile_no": mait.mobile_no,
            "exclude_from_payout": mait.exclude_from_payout,
            "mpp_codes": sorted(mpp.mpp_code for mpp in mait.mpps.all()),
        }

        with transaction.atomic():
            fields = []
            if data.get("name"):
                mait.name = data["name"]
                fields.append("name")
            if "mobile_no" in data:
                mait.mobile_no = data["mobile_no"]
                fields.append("mobile_no")
            if "exclude_from_payout" in data:
                # Somebody's pay hangs on this flag, so it is audited with the rest below.
                mait.exclude_from_payout = data["exclude_from_payout"]
                fields.append("exclude_from_payout")
            if fields:
                mait.save(update_fields=[*fields, "updated_at"])

            if "mpp_codes" in data:
                # Set semantics, not append: the screen sends what the Mait covers, so an MPP
                # dropped from the list is one they no longer work and must stop seeing.
                keep = set(data["mpp_codes"])
                MPP.objects.filter(mait=mait).exclude(mpp_code__in=keep).update(mait=None)
                MPP.objects.filter(mpp_code__in=keep).update(mait=mait)

        mait.refresh_from_db()
        after = {
            "mobile_no": mait.mobile_no,
            "exclude_from_payout": mait.exclude_from_payout,
            "mpp_codes": sorted(mpp.mpp_code for mpp in mait.mpps.all()),
        }

        record_audit(
            action=AuditLog.Action.UPDATE,
            entity_type="mait",
            entity_id=mait.id,
            request=request,
            meta={
                "sahayak_vendor_code": mait.sahayak_vendor_code,
                "before": before,
                "after": after,
            },
        )

        return Response(
            {
                "id": mait.id,
                "sahayak_vendor_code": mait.sahayak_vendor_code,
                "name": mait.name,
                "mobile_no": mait.mobile_no,
                "needs_mobile": not mait.mobile_no,
                "is_active": mait.is_active,
                "activated": mait.user_id is not None,
                "exclude_from_payout": mait.exclude_from_payout,
                "mpp_codes": after["mpp_codes"],
                "mpp_count": len(after["mpp_codes"]),
            }
        )

    def _filtered_roster(self, request):
        """
        The roster narrowed by the screen's filters — one place, so the Maits table and the
        export of it (`maits_export`) can never disagree about who is on it.

        Returns ``(roster, include_retired)``; the roster is ordered by name.
        """
        roster = Mait.objects.select_related("user").prefetch_related("mpps")

        # Retired records are out by default. The MPP master used to mint a Mait per village
        # from its Sahayak column, and those 3,108 rows are kept only so old AI events still
        # name somebody — counting them turns a roster of sixty-three into one of thousands
        # and reports an activation backlog that nobody is ever going to work through.
        include_retired = request.query_params.get("include_retired") in ("true", "1")
        if not include_retired:
            roster = roster.filter(is_active=True)

        search = (request.query_params.get("search") or "").strip()
        if search:
            roster = roster.filter(
                Q(name__icontains=search)
                | Q(sahayak_vendor_code__icontains=search)
                | Q(mobile_no__icontains=search)
            )

        needs_mobile = request.query_params.get("needs_mobile")
        if needs_mobile in ("true", "1"):
            roster = roster.filter(mobile_no="")

        activated = request.query_params.get("activated")
        if activated in ("true", "1"):
            roster = roster.filter(user__isnull=False)
        elif activated in ("false", "0"):
            roster = roster.filter(user__isnull=True)

        # A Mait who activated and then had their login switched off on the Users screen. This
        # is `User.is_active`, not `Mait.is_active` above: the SAP record is still live, but the
        # account cannot sign in. `user__is_active=False` only matches rows that have a user, so
        # it never sweeps in the never-activated — those are "Not activated", a different state.
        account_active = request.query_params.get("account_active")
        if account_active in ("true", "1"):
            roster = roster.filter(user__is_active=True)
        elif account_active in ("false", "0"):
            roster = roster.filter(user__is_active=False)

        mpp_code = request.query_params.get("mpp")
        if mpp_code:
            roster = roster.filter(mpps__mpp_code=mpp_code)

        return roster.order_by("name"), include_retired

    @extend_schema(
        summary="The Mait roster",
        description=(
            "Every Mait on the current roster, activated or not — the list the admin "
            "portal's Maits screen works from.\n\n"
            "Separate from `/admin/users/` because much of the roster has no login yet, and "
            "a user-only list would show the handful already activated and silently omit "
            "everyone still waiting.\n\n"
            "Filter with `?needs_mobile=true`, `?activated=false`, "
            "`?account_active=false` (activated but since deactivated), `?mpp=<code>` or "
            "`?search=<name or code>`.\n\n"
            "Retired records are excluded unless `?include_retired=true`. Those are the "
            "pseudo-Maits the MPP master used to mint from its Sahayak column, kept so old "
            "AI events still name somebody (SRS §18.2)."
        ),
        responses={200: dict},
    )
    @action(detail=False, methods=["get"], url_path="maits")
    def maits(self, request):
        roster, include_retired = self._filtered_roster(request)
        page = self.paginate_queryset(roster)

        # Counted over the whole roster rather than this page: the banner reports the size of
        # the activation backlog, which a filtered count would understate. Retired rows follow
        # whatever the caller asked for, so the banner and the table always agree.
        everyone = Mait.objects.all() if include_retired else Mait.objects.filter(is_active=True)
        rows = [
            {
                "id": mait.id,
                "sahayak_vendor_code": mait.sahayak_vendor_code,
                "name": mait.name,
                "mobile_no": mait.mobile_no,
                "needs_mobile": not mait.mobile_no,
                "is_active": mait.is_active,
                "activated": mait.user_id is not None,
                # Whether the login is switched on, or None for a Mait who never activated. The
                # Maits screen reads this to tell a working account from a deactivated one — both
                # of which have `activated: true`.
                "account_active": mait.user.is_active if mait.user_id else None,
                # A training account the Mait payment report leaves out.
                "exclude_from_payout": mait.exclude_from_payout,
                "mpp_codes": [mpp.mpp_code for mpp in covered],
                "mpp_count": len(covered),
                # Every MPP this Mait covers — active and deactivated alike. A deactivated MPP
                # (is_active False) still belongs to the Mait and still names the events recorded
                # there, so it is carried and marked, never dropped. Active first, then the
                # deactivated, each by name, so the table reads the live area before the retired
                # tail. Sorted in Python off the prefetched set so the ordering costs no query.
                "mpps": [
                    {
                        "code": mpp.mpp_code,
                        "name": mpp.mpp_name,
                        "is_active": mpp.is_active,
                    }
                    for mpp in covered
                ],
            }
            for mait in page
            for covered in [
                sorted(
                    mait.mpps.all(),
                    key=lambda mpp: (not mpp.is_active, mpp.mpp_name or "", mpp.mpp_code),
                )
            ]
        ]
        response = self.get_paginated_response(rows)
        response.data["summary"] = {
            "total": everyone.count(),
            "activated": everyone.filter(user__isnull=False).count(),
            "without_mobile": everyone.filter(mobile_no="").count(),
            "deactivated": everyone.filter(user__is_active=False).count(),
        }
        return response

    @extend_schema(
        summary="Export Maits with their mapped MPPs (xlsx)",
        description=(
            "The Maits roster as an Excel workbook, narrowed by the same filters as "
            "`/admin/users/maits/` (`search`, `needs_mobile`, `activated`, `account_active`, "
            "`mpp`, `include_retired`).\n\n"
            "Sheet *Maits & MPPs* has one row per Mait and mapped MPP (a Mait with no MPP still "
            "gets one row, with the MPP cells empty), ready to filter. Sheet *Maits* has one row "
            "per Mait with the count and the list of MPP codes. Codes are written as text so "
            "Excel keeps leading zeros. Every export is written to the audit log."
        ),
        responses={
            (200, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"): bytes
        },
    )
    @action(detail=False, methods=["get"], url_path="maits-export")
    def maits_export(self, request):
        from .mait_export import maits_workbook_response

        roster, include_retired = self._filtered_roster(request)
        filters_used = {
            key: request.query_params.get(key)
            for key in (
                "search",
                "needs_mobile",
                "activated",
                "account_active",
                "mpp",
                "include_retired",
            )
            if request.query_params.get(key)
        }
        response, count = maits_workbook_response(roster)
        record_audit(
            action=AuditLog.Action.PII_ACCESS,
            entity_type="mait_export",
            entity_id="roster",
            request=request,
            meta={"rows": count, "filters": filters_used},
        )
        return response
