"""
Master-data sync feed — admin-only, read-only bulk endpoints for mirroring MAIT AI's
members, MPPs and Maits into a downstream system.

Each endpoint:
  * is ordered by ``id`` (a stable key for limit/offset paging over a changing table),
  * accepts ``?modified_since=<ISO8601>`` for incremental pulls (rows whose ``updated_at``
    is at or after the timestamp),
  * pages with ``limit`` (up to 2000) / ``offset`` and the standard
    ``{count, next, previous, results}`` envelope.

Admin-only because the feed carries the whole master, geo codes included.
"""

from __future__ import annotations

from django.utils.dateparse import parse_datetime
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import generics
from rest_framework.pagination import LimitOffsetPagination

from apps.core.permissions import IsAdmin
from apps.masterdata.models import Mait, Member, MPP

from .serializers import MaitFeedSerializer, MemberFeedSerializer, MppFeedSerializer


class SyncPagination(LimitOffsetPagination):
    """Higher cap than the app's standard pagination — these are bulk mirror pulls."""

    default_limit = 1000
    max_limit = 2000
    limit_query_param = "limit"
    offset_query_param = "offset"


class _FeedBase(generics.ListAPIView):
    permission_classes = [IsAdmin]
    pagination_class = SyncPagination

    def filter_modified_since(self, qs):
        raw = self.request.query_params.get("modified_since")
        if raw:
            ts = parse_datetime(raw)
            if ts is not None:
                qs = qs.filter(updated_at__gte=ts)
        return qs

    def filter_since_id(self, qs):
        """
        Keyset paging: return rows with ``id`` greater than ``since_id``, ordered by id.

        The client walks the feed by advancing ``since_id`` to the last id it received, so
        every page is an indexed ``WHERE id > ? LIMIT n`` lookup — fast at any depth, unlike
        ``LIMIT n OFFSET 120000`` which scans the whole prefix and times out on big tables.
        """
        raw = self.request.query_params.get("since_id")
        if raw:
            try:
                qs = qs.filter(id__gt=int(raw))
            except (TypeError, ValueError):
                pass
        return qs

    def filter_queryset(self, qs):
        return self.filter_since_id(self.filter_modified_since(qs))


@extend_schema(
    tags=["sync"],
    summary="Sync feed — Maits",
    parameters=[OpenApiParameter("modified_since", str, description="ISO8601; rows updated at/after this.")],
)
class MaitFeedView(_FeedBase):
    serializer_class = MaitFeedSerializer

    def get_queryset(self):
        return Mait.objects.all().order_by("id")


@extend_schema(
    tags=["sync"],
    summary="Sync feed — MPPs",
    parameters=[OpenApiParameter("modified_since", str, description="ISO8601; rows updated at/after this.")],
)
class MppFeedView(_FeedBase):
    serializer_class = MppFeedSerializer

    def get_queryset(self):
        return MPP.objects.select_related("mait").order_by("id")


@extend_schema(
    tags=["sync"],
    summary="Sync feed — Members",
    parameters=[OpenApiParameter("modified_since", str, description="ISO8601; rows updated at/after this.")],
)
class MemberFeedView(_FeedBase):
    serializer_class = MemberFeedSerializer

    def get_queryset(self):
        return Member.objects.select_related("mpp").order_by("id")
