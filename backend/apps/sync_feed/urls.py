"""
Master-data sync feed routes. Mounted at ``sync/`` by ``config/urls.py``. Additive and
read-only — no existing route depends on it.
"""

from django.urls import path

from .views import MaitFeedView, MemberFeedView, MppFeedView

app_name = "sync_feed"

urlpatterns = [
    path("maits/", MaitFeedView.as_view(), name="maits"),
    path("mpps/", MppFeedView.as_view(), name="mpps"),
    path("members/", MemberFeedView.as_view(), name="members"),
]
