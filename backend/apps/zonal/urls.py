"""
URL routes for the zonal manager's app.

All under ``zonal/``, the way the keeper's app is all under ``store/`` and for the same
reason: one prefix, one audience, and nothing of the portal's write surface a path segment
away from it. The manager's decisions themselves post to ``indents/`` — see ``views``.
"""

from django.urls import path

from .coverage import (
    zonal_mait_mobile,
    zonal_member_mobile,
    zonal_mpp,
    zonal_mpps,
    zonal_unassign,
)
from .views import (
    zonal_approvals,
    zonal_assign,
    zonal_dashboard,
    zonal_event,
    zonal_events,
    zonal_history,
    zonal_home,
    zonal_lookup,
    zonal_maits,
    zonal_stock,
    zonal_transfer,
)

app_name = "zonal"

urlpatterns = [
    path("zonal/", zonal_home, name="zonal-home"),
    path("zonal/dashboard/", zonal_dashboard, name="zonal-dashboard"),
    path("zonal/approvals/", zonal_approvals, name="zonal-approvals"),
    path("zonal/stock/", zonal_stock, name="zonal-stock"),
    path("zonal/transfer/", zonal_transfer, name="zonal-transfer"),
    path("zonal/history/", zonal_history, name="zonal-history"),
    path("zonal/events/", zonal_events, name="zonal-events"),
    path("zonal/events/<int:event_id>/", zonal_event, name="zonal-event"),
    path("zonal/maits/", zonal_maits, name="zonal-maits"),
    path("zonal/lookup/", zonal_lookup, name="zonal-lookup"),
    path("zonal/assignments/", zonal_assign, name="zonal-assign"),
    # The zone's coverage map and the numbers behind it — see ``coverage``.
    path("zonal/mpps/", zonal_mpps, name="zonal-mpps"),
    path("zonal/mpps/<str:mpp_code>/", zonal_mpp, name="zonal-mpp"),
    path("zonal/mpps/<str:mpp_code>/unassign/", zonal_unassign, name="zonal-unassign"),
    path("zonal/maits/<str:vendor_code>/mobile/", zonal_mait_mobile, name="zonal-mait-mobile"),
    path(
        "zonal/members/<str:member_code>/mobile/",
        zonal_member_mobile,
        name="zonal-member-mobile",
    ),
]
