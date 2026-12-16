"""
API for AI service requests.

- The CRM desk (a back-office / admin account — in practice the KSTS ticket system's
  service account) **creates** requests and sees all of them.
- A Mait sees and acts on **only their own** requests. The scoping is on the queryset, not
  on hidden buttons, so a request that is not a Mait's own is a 404 to them, never editable.

All writes leave an immutable audit entry (SRS §7).
"""

from __future__ import annotations

import logging

from django.db.models import Q
from django.utils import timezone
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import PortalSection, Role
from apps.core.models import AuditLog
from apps.core.permissions import IsAdmin
from apps.core.services import record_audit

from .models import AIServiceRequest, PushDevice
from .push import send_push_for_request
from .serializers import (
    AIServiceRequestCreateSerializer,
    AIServiceRequestSerializer,
    AIServiceRequestStatusSerializer,
    PushDeviceRegisterSerializer,
)

logger = logging.getLogger(__name__)

_ADMIN_ROLES = (Role.SUPER_ADMIN, Role.ADMIN, Role.NORMAL_USER)


class _OfficeNeedsSection(BasePermission):
    """An office account reaches requests only with the AI service requests section."""

    message = "Your account has not been given access to this part of the portal."

    def has_permission(self, request, view) -> bool:
        user = request.user
        if getattr(user, "role", None) in _ADMIN_ROLES:
            return user.can_view_section(PortalSection.AI_SERVICE_REQUESTS)
        return True


def _apply_open(qs, params):
    """Narrow to unfulfilled requests when ``?open=true`` is asked. A no-op otherwise.

    "Open" is :attr:`AIServiceRequest.OPEN_STATUSES` — pending / acknowledged / in-progress — so
    this list and the home bell it feeds never disagree with the auto-close on capture.
    """
    value = (params.get("open") or "").strip().lower()
    if value in ("1", "true", "yes"):
        return qs.filter(status__in=AIServiceRequest.OPEN_STATUSES)
    return qs


@extend_schema_view(
    list=extend_schema(
        summary="List AI service requests",
        description=(
            "Back-office accounts see every request (filterable by `status`, `mpp_code`, "
            "`mait`, `member_code`). A Mait sees only the requests mapped to them. `open=true` "
            "narrows either view to unfulfilled requests (pending / acknowledged / in progress) — "
            "what the handset's home bell counts, so acknowledging does not clear it."
        ),
    ),
    retrieve=extend_schema(summary="Retrieve one AI service request"),
    create=extend_schema(summary="Raise an AI service request (back-office only)"),
)
class AIServiceRequestViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    queryset = AIServiceRequest.objects.none()  # for schema; see get_queryset
    http_method_names = ["get", "post", "head", "options"]

    def get_permissions(self):
        # An office account needs the AI service requests section for every action here; a Mait
        # or a zonal manager on the handset passes, scoped by get_queryset as before.
        if self.action == "create":
            return [IsAdmin(), _OfficeNeedsSection()]
        # list / retrieve / status: any known role, scoped by get_queryset.
        return [*super().get_permissions(), _OfficeNeedsSection()]

    def get_serializer_class(self):
        if self.action == "create":
            return AIServiceRequestCreateSerializer
        if self.action == "set_status":
            return AIServiceRequestStatusSerializer
        return AIServiceRequestSerializer

    def get_queryset(self):
        base = AIServiceRequest.objects.select_related(
            "member", "mpp", "mait", "ai_event"
        ).order_by("-created_at")
        user = self.request.user
        role = getattr(user, "role", None)

        if role in _ADMIN_ROLES:
            qs = base
            params = self.request.query_params
            qs = _apply_open(qs, params)
            if params.get("status"):
                qs = qs.filter(status=params["status"])
            if params.get("mpp_code"):
                qs = qs.filter(mpp__mpp_code=params["mpp_code"])
            if params.get("mait"):
                qs = qs.filter(mait_id=params["mait"])
            if params.get("member_code"):
                qs = qs.filter(member__member_code=params["member_code"])
            if params.get("priority"):
                qs = qs.filter(priority=params["priority"])
            if params.get("external_ref"):
                qs = qs.filter(external_ref=params["external_ref"])
            search = (params.get("search") or "").strip()
            if search:
                # The office types a member/MPP code, a name, a mobile or a Mait — one box, the
                # same spread of columns the list shows. Kept to the fields the desk can read off
                # a card so a search never promises a match on something the row does not display.
                qs = qs.filter(
                    Q(member__member_code__icontains=search)
                    | Q(member__member_name__icontains=search)
                    | Q(member__mobile_no__icontains=search)
                    | Q(mpp__mpp_code__icontains=search)
                    | Q(mpp__mpp_name__icontains=search)
                    | Q(mait__name__icontains=search)
                    | Q(mait__sahayak_vendor_code__icontains=search)
                    | Q(caller_mobile__icontains=search)
                    | Q(external_ref__icontains=search)
                )
            return qs

        mait = getattr(user, "mait_profile", None)
        if mait is None:
            return base.none()
        qs = base.filter(mait=mait)
        qs = _apply_open(qs, self.request.query_params)
        if self.request.query_params.get("status"):
            qs = qs.filter(status=self.request.query_params["status"])
        return qs

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        record_audit(
            action=AuditLog.Action.CREATE,
            entity_type="AIServiceRequest",
            entity_id=instance.pk,
            request=request,
            meta={
                "member_code": instance.member.member_code,
                "mpp_code": instance.mpp.mpp_code,
                "mait_id": instance.mait_id,
                "reason": instance.reason,
                "source": instance.source,
                "external_ref": instance.external_ref,
                "created_by_name": instance.created_by_name,
            },
        )
        # Notify the mapped Mait in Hindi. Best-effort and non-blocking by construction — it
        # never raises and never delays this response — but wrapped again here so that even a
        # programming error in the push path cannot turn a saved request into a 500.
        try:
            send_push_for_request(instance)
        except Exception:  # pragma: no cover
            logger.warning("push: notify on create failed (non-fatal)", exc_info=True)

        out = AIServiceRequestSerializer(instance, context=self.get_serializer_context())
        return Response(out.data, status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Transition a request's status",
        request=AIServiceRequestStatusSerializer,
        responses=AIServiceRequestSerializer,
    )
    @action(detail=True, methods=["post"], url_path="status")
    def set_status(self, request, pk=None):
        instance = self.get_object()  # already role-scoped by get_queryset
        serializer = AIServiceRequestStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        new_status = serializer.validated_data["status"]
        from_status = instance.status

        instance.status = new_status
        if new_status == AIServiceRequest.Status.ACKNOWLEDGED and not instance.acknowledged_at:
            instance.acknowledged_at = timezone.now()
        if new_status == AIServiceRequest.Status.COMPLETED and not instance.completed_at:
            instance.completed_at = timezone.now()
        if new_status == AIServiceRequest.Status.CANCELLED:
            instance.cancelled_reason = serializer.validated_data.get("cancelled_reason", "")
        instance.save()

        record_audit(
            action=AuditLog.Action.STATE_CHANGE,
            entity_type="AIServiceRequest",
            entity_id=instance.pk,
            request=request,
            meta={"from": from_status, "to": new_status},
        )
        out = AIServiceRequestSerializer(instance, context=self.get_serializer_context())
        return Response(out.data)


@extend_schema(
    summary="Register this handset for push notifications",
    request=PushDeviceRegisterSerializer,
    responses={200: None},
)
class PushDeviceRegisterView(APIView):
    """
    Upsert the caller's Expo push token (POST /push/register/).

    Any signed-in account may register; a Mait's device is the one that matters, but gating by
    role here would only make the client guess who is allowed. Idempotent: the token is the
    key, so a device that moves to a new user is re-pointed rather than duplicated, and a
    re-registered token is simply reactivated. New, additive endpoint — nothing depends on it.
    """

    def post(self, request, *args, **kwargs):
        serializer = PushDeviceRegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        token = serializer.validated_data["token"]
        platform = serializer.validated_data.get("platform", PushDevice.Platform.ANDROID)

        PushDevice.objects.update_or_create(
            token=token,
            defaults={"user": request.user, "platform": platform, "is_active": True},
        )
        return Response({"ok": True})
