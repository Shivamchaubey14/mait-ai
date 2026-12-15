"""
Push-registration route.

Mounted at ``push/`` by ``config/urls.py`` (so the full path is ``/api/v1/push/register/``).
Additive: a new branch of the API tree that no existing route depends on, and that a running
server on the old code never serves until it is restarted.
"""

from django.urls import path

from .views import PushDeviceRegisterView

app_name = "push"

urlpatterns = [
    path("register/", PushDeviceRegisterView.as_view(), name="register"),
]
