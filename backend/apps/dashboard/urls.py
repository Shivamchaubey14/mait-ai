"""
URL routes for the dashboard domain.

Endpoints are specified in ``docs/API_CONTRACT.md`` (Dashboard and reports).

The contract is frozen: add routes to match it rather than inventing new shapes. If a route
genuinely needs to change, update the contract and the OpenAPI schema in the same pull
request — CI fails on schema drift.
"""

from django.urls import path

from apps.ai_events.verification_views import (
    VerificationListView,
)
from apps.ai_events.verification_views import (
    detail as verification_detail,
)
from apps.ai_events.verification_views import (
    duplicates as verification_duplicates,
)
from apps.ai_events.verification_views import (
    photo_check as verification_photo_check,
)
from apps.ai_events.verification_views import (
    review as verification_review,
)
from apps.ai_events.verification_views import (
    selfies as verification_selfies,
)
from apps.ai_events.verification_views import (
    summary as verification_summary,
)
from apps.masterdata.zones import zone_performance
from apps.payments.mait_settlement_views import settlements
from apps.payments.payment_summary_views import (
    payment_summaries,
    payment_summary_detail,
    payment_summary_export,
)
from apps.payments.reports import mait_payment, mait_payment_export, payout_scheme

from .exception_details import exception_detail
from .otp_failures import otp_failures
from .otp_pipeline import otp_pipeline
from .reports import (
    export_csv,
    export_pregnancy_csv,
    settled_export,
    sugam_export,
    unsettled_export,
)
from .views import (
    activation_readiness,
    ai_geo,
    carry_forward,
    mait_performance,
    mpp_coverage,
    summary,
    trends,
)

app_name = "dashboard"

urlpatterns = [
    path("dashboard/summary/", summary, name="summary"),
    # The unsettled-AI panel, split out of `summary` so the headline tiles never wait on its
    # seconds-long ledger rebuild; the dashboard loads it in parallel. Cached (see the view).
    path("dashboard/carry-forward/", carry_forward, name="carry-forward"),
    path("dashboard/trends/", trends, name="trends"),
    # Where the work happened: GPS points for the Uttar Pradesh map below the trend chart. The
    # browser shades districts from these and overlays the points as the "belt" layer.
    path("dashboard/ai-geo/", ai_geo, name="ai-geo"),
    path("dashboard/mait-performance/", mait_performance, name="mait-performance"),
    path("dashboard/mpp-coverage/", mpp_coverage, name="mpp-coverage"),
    # Zones ranked against each other, for the desk that reads all of them. Computed in
    # `apps.masterdata`, where a zone is defined, but routed here with the rest of the
    # dashboard — one file says what the dashboard surface is.
    path("dashboard/zones/", zone_performance, name="zone-performance"),
    path("dashboard/activation-readiness/", activation_readiness, name="activation-readiness"),
    # The detail behind the Exceptions card's Failed OTPs queue — who is stuck, and
    # which of the three quite different failures it was.
    path("admin/otp-failures/", otp_failures, name="otp-failures"),
    path("admin/otp-pipeline/", otp_pipeline, name="otp-pipeline"),
    # The detail behind the other five cards, one shape for all of them.
    path(
        "admin/exceptions/<slug:queue>/",
        exception_detail,
        name="exception-detail",
    ),
    # AI Service Verification & Fraud Monitoring — the admin surface over the proof-photo
    # verification results. Views live in `apps.ai_events` (where the data is) but route here with
    # the rest of the admin monitoring, so one file says what the dashboard surface is.
    path("admin/ai-verification/summary/", verification_summary, name="ai-verification-summary"),
    path("admin/ai-verification/", VerificationListView.as_view(), name="ai-verification-list"),
    path(
        "admin/ai-verification/photo-check/",
        verification_photo_check,
        name="ai-verification-photo-check",
    ),
    path(
        "admin/ai-verification/selfies/",
        verification_selfies,
        name="ai-verification-selfies",
    ),
    path(
        "admin/ai-verification/duplicates/",
        verification_duplicates,
        name="ai-verification-duplicates",
    ),
    path(
        "admin/ai-verification/<int:event_id>/",
        verification_detail,
        name="ai-verification-detail",
    ),
    path(
        "admin/ai-verification/<int:event_id>/review/",
        verification_review,
        name="ai-verification-review",
    ),
    path("reports/export/", export_csv, name="reports-export"),
    # A second export rather than a mode of the first: it is one row per *check*, not per
    # event, and the column an admin opens it for — who agreed to the visit — has no
    # meaning on an AI event at all.
    path("reports/pregnancy/", export_pregnancy_csv, name="reports-pregnancy"),
    # The SUGAM demand workbook — one row per finalised AI event in the window, in the dairy's
    # own fixed column order, eligible members first. Beside the other `/reports/` exports.
    path("reports/sugam/", sugam_export, name="reports-sugam"),
    # The Unsettled AI panel's download — every member carrying a carry-forward balance, the
    # whole list behind the three sample lines the dashboard card shows.
    path("reports/unsettled/", unsettled_export, name="reports-unsettled"),
    # The other side of the same card: the AI Finance settled from the MAITs' payment. Uploading
    # Finance's sheet records it (and drops those members off the Unsettled list); the export is
    # the record of what was settled, behind the card's second download button.
    path(
        "reports/unsettled/settlements/",
        settlements,
        name="reports-unsettled-settlements",
    ),
    path(
        "reports/unsettled/settlements/export/",
        settled_export,
        name="reports-unsettled-settlements-export",
    ),
    # Computed in `apps.payments`, where the money lives, but routed here with the rest of
    # `/reports/` — one file says what the reports surface is, rather than three apps each
    # adding a path to it and nobody able to see the whole list.
    path("reports/mait-payment/", mait_payment, name="reports-mait-payment"),
    path(
        "reports/mait-payment/export/",
        mait_payment_export,
        name="reports-mait-payment-export",
    ),
    # The terms the report is computed from, editable from the report's own screen. Under
    # `mait-payment/` rather than beside the other rate editors because these four figures
    # feed exactly one report and nothing else in the platform reads them.
    path("reports/mait-payment/scheme/", payout_scheme, name="reports-payout-scheme"),
    # The Payment Summary: Finance's payment for a month reconciled against the payout, frozen
    # when it is recorded, viewed and downloaded month by month.
    path("reports/mait-payment/summary/", payment_summaries, name="reports-mait-payment-summary"),
    path(
        "reports/mait-payment/summary/<str:month>/",
        payment_summary_detail,
        name="reports-mait-payment-summary-detail",
    ),
    path(
        "reports/mait-payment/summary/<str:month>/export/",
        payment_summary_export,
        name="reports-mait-payment-summary-export",
    ),
]
