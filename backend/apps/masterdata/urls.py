"""
URL routes for the masterdata domain.

Endpoints are specified in
``docs/API_CONTRACT.md`` (Master data upload, MPP/Member/Non-member).

The contract is frozen: add routes to match it rather than inventing new shapes. If a route
genuinely needs to change, update the contract and the OpenAPI schema in the same pull
request — CI fails on schema drift.
"""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .offline_pack import OfflinePackMppView, OfflinePackView
from .views import (
    AdminNonMemberViewSet,
    FarmerOTPOfficeView,
    FarmerOTPSendView,
    FarmerOTPVerifyView,
    MasterUploadViewSet,
    MemberViewSet,
    MPPViewSet,
    NonMemberViewSet,
    SapCategoryViewSet,
    SapMappingViewSet,
    SapMemberMasterView,
    SapOrderGenerateView,
    SugamCompileView,
)
from .zones import ZoneViewSet

app_name = "masterdata"

router = DefaultRouter()
router.register("admin/uploads", MasterUploadViewSet, basename="upload")
# The back office's view of the farmers Maits registered in the field. Separate from
# `non-members/` below, which is a Mait's own working set — see the viewset's docstring.
router.register("admin/non-members", AdminNonMemberViewSet, basename="admin-non-member")
router.register("admin/zones", ZoneViewSet, basename="admin-zone")
# SAP Sale Generator config: product->material mappings (full CRUD) and the three category
# files' constants (list + edit). Gated to the SAP-upload section, like the generator.
router.register("admin/sap-order/mappings", SapMappingViewSet, basename="sap-mapping")
router.register("admin/sap-order/categories", SapCategoryViewSet, basename="sap-category")
router.register("mpp", MPPViewSet, basename="mpp")
router.register("members", MemberViewSet, basename="member")
router.register("non-members", NonMemberViewSet, basename="non-member")

urlpatterns = [
    # Verification of the farmer, not of a payment: it comes before the capture proceeds and
    # charges nothing, so it lives with the people rather than with the money.
    path("farmers/otp/send/", FarmerOTPSendView.as_view(), name="farmer-otp-send"),
    path("farmers/otp/verify/", FarmerOTPVerifyView.as_view(), name="farmer-otp-verify"),
    path("farmers/otp/office/", FarmerOTPOfficeView.as_view(), name="farmer-otp-office"),
    # A Mait's working set, kept on the handset so the capture flow runs with no signal.
    # SUGAM Demand Compiler: value a demand against rates + each member's milk money, flag who
    # is over budget and recommend which products to remove. Uploaded fresh each run (nothing
    # persisted), the same shape as the SAP order generator.
    path("admin/sugam/compile/", SugamCompileView.as_view(), name="sugam-compile"),
    # SAP Sale (Order) Generator: SUGAM demand + member master -> the SAP sales-order .xlsx
    # files, zipped. Ported from the shwetDhara project.
    path("admin/sap-order/generate/", SapOrderGenerateView.as_view(), name="sap-order-generate"),
    # What member master the generator will reuse if none is uploaded (the latest SAP-upload one).
    path(
        "admin/sap-order/member-master/",
        SapMemberMasterView.as_view(),
        name="sap-order-member-master",
    ),
    path("mait/offline-pack/", OfflinePackView.as_view(), name="offline-pack"),
    path(
        "mait/offline-pack/<str:mpp_code>/",
        OfflinePackMppView.as_view(),
        name="offline-pack-mpp",
    ),
    path("", include(router.urls)),
]
