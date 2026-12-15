"""
URL routes for AI service requests.

Mounted at ``service-requests/`` by ``config/urls.py``. Additive: a new branch of the API
tree that no existing route depends on.
"""

from django.urls import include, path
from rest_framework.routers import SimpleRouter

from .views import AIServiceRequestViewSet

app_name = "service_requests"

router = SimpleRouter()
router.register("", AIServiceRequestViewSet, basename="service-request")

urlpatterns = [
    path("", include(router.urls)),
]
