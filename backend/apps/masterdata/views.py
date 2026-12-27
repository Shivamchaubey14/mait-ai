"""
Master data and SAP upload endpoints (SRS §9.2, §9.3).

Uploads are accepted, persisted and queued — never parsed inline. The Member Master is
105,484 rows and takes roughly fifteen minutes; holding an HTTP request open for that would
time out at the proxy long before it finished (SRS §6.1.6).
"""

from __future__ import annotations

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Count, Max, Q
from django.http import FileResponse, Http404, HttpResponse
from django.utils import timezone
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import filters, mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.admin_serializers import MPPAssignmentSerializer
from apps.accounts.models import PortalSection
from apps.animals.queries import animals_with_history
from apps.core.dispatch import run_in_background
from apps.core.models import AuditLog
from apps.core.permissions import IsAdmin, IsAdminOrMaitReadOnly, IsMait, in_section
from apps.core.scoping import apply_scope
from apps.core.services import record_audit
from apps.payments.models import OTPLog
from apps.payments.services import issue_otp, verify_otp

from . import columns as cols
from . import sap_order, sugam_compile
from .exports import COLUMNS as export_columns
from .exports import non_member_workbook_response, with_last_known_position
from .identity import aadhaar_clash, mobile_clash
from .member_mobile import MemberMobileChangeSerializer, change_member_mobile
from .member_mobile import mobile_history as history_of_mobile
from .models import MPP, DataUploadLog, Member, NonMember
from .procurement import code_block_reason
from .procurement import serializer_context as procurement_serializer_context
from .serializers import (
    AdminNonMemberDetailSerializer,
    AdminNonMemberListSerializer,
    DataUploadLogSerializer,
    FarmerIdentityCheckSerializer,
    FarmerRosterRowSerializer,
    MasterUploadSerializer,
    MemberDetailSerializer,
    MemberListSerializer,
    MPPDetailSerializer,
    MPPListSerializer,
    NonMemberAadhaarSerializer,
    NonMemberDetailSerializer,
    NonMemberPickerSerializer,
    NonMemberSerializer,
    UploadErrorRowSerializer,
)
from .snapshots import has_snapshot, latest_upload, snapshot_bytes
from .storage import store_aadhaar_image
from .tasks import process_master_upload
from .templates_xlsx import assignment_template_response
from .verification import (
    FarmerKeySerializer,
    FarmerOTPVerifySerializer,
    mask_mobile,
    resolve_farmer,
)

#: How long a progress record outlives its poll. Long enough that a slow client still finds it,
#: short enough that a download nobody watched does not sit in the cache for the afternoon.
PROGRESS_TTL_SECONDS = 120


def _progress_key(token: str) -> str:
    # Namespaced and bounded. The token comes from a client, so it is never interpolated into
    # a key at whatever length it happens to arrive.
    return f"master-snapshot-progress:{token[:64]}"


@extend_schema(tags=["master-data"])
class MasterUploadViewSet(
    mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    """SAP master-data upload and its history (SRS §6.1)."""

    queryset = DataUploadLog.objects.select_related("uploaded_by").all()
    serializer_class = DataUploadLogSerializer
    # Assignment uploads its own workbook through this viewset and reads the same history,
    # so it opens it too — see `uploadAssignments` in the portal's api.js.
    permission_classes = [IsAdmin, in_section(PortalSection.UPLOADS, PortalSection.ASSIGNMENTS)]
    parser_classes = [MultiPartParser, FormParser]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ["upload_type", "status"]

    def get_queryset(self):
        """
        Keep the error reports out of the history list.

        `error_report` holds up to 5,000 rejected rows, and the list is ordered by
        `-created_at`: MySQL drags every selected column through the sort buffer, so a page of
        fifteen uploads that includes one large report is sorted with a megabyte of JSON in
        tow. That is an "Out of sort memory" 500 on the screen an operator opens to find out
        what went wrong — worst exactly when a file has just gone badly.

        Counting them in SQL does not help — `JSON_LENGTH(error_report)` in the select list
        makes MySQL carry the column through the sort to evaluate it, which is the same
        megabyte by another route. The serializer derives the count from `failed_rows`
        instead, so nothing on this path reads the reports at all. They stay where they
        belong, behind `/errors/`.
        """
        queryset = super().get_queryset()
        return queryset.defer("error_report") if self.action == "list" else queryset

    def _accept(self, request, upload_type: str, *, is_final_payment: bool = False) -> Response:
        """
        Validate, store and queue one workbook.

        Returns 202 rather than 201: the row exists, but the work it describes has not
        happened yet. The client polls the detail endpoint for progress.

        ``is_final_payment`` marks a procurement upload as the cycle's settling ZRPAYTM report, so
        the rows it imports are flagged final and fall out of current eligibility.
        """
        serializer = MasterUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        uploaded = serializer.validated_data["file"]

        upload = DataUploadLog.objects.create(
            upload_type=upload_type,
            is_final_payment=is_final_payment,
            file_name=uploaded.name,
            file=uploaded,
            uploaded_by=request.user,
            status=DataUploadLog.Status.QUEUED,
        )

        record_audit(
            action=AuditLog.Action.UPLOAD,
            entity_type="data_upload_log",
            entity_id=upload.id,
            request=request,
            meta={"upload_type": upload_type, "file_name": uploaded.name, "size": uploaded.size},
        )

        # Not `.delay()` directly: with CELERY_TASK_ALWAYS_EAGER, which is how this runs without
        # a broker, `.delay()` imports the whole workbook inline and this 202 arrives minutes
        # late — after the import it is announcing has already finished.
        run_in_background(process_master_upload, upload.id)

        return Response(DataUploadLogSerializer(upload).data, status=status.HTTP_202_ACCEPTED)

    @extend_schema(
        summary="Upload the SAP Member Master",
        description=(
            "Accepts Member.xlsx and queues it for asynchronous import. The real export is "
            "~105,000 rows with the header on row 6; both are handled. Upload the MPP master "
            "first — member rows referencing an unknown MPP are rejected individually."
        ),
        request=MasterUploadSerializer,
        responses={202: DataUploadLogSerializer},
    )
    @action(detail=False, methods=["post"], url_path="members")
    def members(self, request):
        return self._accept(request, DataUploadLog.UploadType.MEMBER)

    @extend_schema(
        summary="Upload the SAP Mait/Vendor Master",
        request=MasterUploadSerializer,
        responses={202: DataUploadLogSerializer},
    )
    @action(detail=False, methods=["post"], url_path="maits")
    def maits(self, request):
        return self._accept(request, DataUploadLog.UploadType.MAIT)

    @extend_schema(
        summary="Upload the SAP MPP/Sahayak Master",
        description=(
            "Accepts Sahyak.xlsx. This file carries both the MPP and its assigned Sahayak "
            "(Mait), so it creates or refreshes both, and it is what establishes the "
            "MPP-to-Mait link. Upload it before the Member master."
        ),
        request=MasterUploadSerializer,
        responses={202: DataUploadLogSerializer},
    )
    @action(detail=False, methods=["post"], url_path="mpp")
    def mpp(self, request):
        return self._accept(request, DataUploadLog.UploadType.MPP)

    @extend_schema(
        summary="Upload the Mait ↔ MPP assignment sheet",
        description=(
            "The round-trip workbook from `assignment-template`, edited and sent back.\n\n"
            "Only the assignment moves. MPPs are never created here — they come from SAP, and "
            "an unknown code is reported as a bad row rather than quietly brought into "
            "existence. A Mait may be created when the row names them, since a new Sahayak "
            "has to start somewhere. A blank Sahayak column unassigns the MPP.\n\n"
            "Partial success, like every other upload: good rows commit, bad rows come back "
            "with their spreadsheet row number."
        ),
        request=MasterUploadSerializer,
        responses={202: DataUploadLogSerializer},
    )
    @action(detail=False, methods=["post"], url_path="assignments")
    def assignments(self, request):
        return self._accept(request, DataUploadLog.UploadType.ASSIGNMENT)

    @extend_schema(
        summary="Upload the Member-wise Procurement report",
        description=(
            "Accepts the SAP MemberWiseProcurementReport — each row is a member's milk for a "
            "date window (from_date–to_date): quantity, average fat and SNF, and the amount the "
            "dairy owes her for it.\n\n"
            "Unlike the identity masters, this **updates** rather than only inserts: re-uploading "
            "a window that is already on file refreshes it, because a corrected report is meant "
            "to replace the period, not add a second copy of it. Rows are keyed to a member by "
            "`member_tr_code`; a line for a member not on record is reported as a bad row — "
            "upload the member master first.\n\n"
            "The latest window decides whether a member can be sent an insemination code: the AI "
            "charge is recovered from her milk payout, so she qualifies only once she has poured "
            "at least the standard AI rate."
        ),
        request=MasterUploadSerializer,
        responses={202: DataUploadLogSerializer},
    )
    @action(detail=False, methods=["post"], url_path="procurement")
    def procurement(self, request):
        return self._accept(request, DataUploadLog.UploadType.PROCUREMENT)

    @extend_schema(
        summary="Upload the cycle's Final Payment (ZRPAYTM) report",
        description=(
            "The same SAP MemberWiseProcurementReport shape, but sent as a cycle's **final "
            "payment** (the ZRPAYTM export). Importing it settles that cycle: its rows are "
            "flagged final, so the milk no longer counts toward current AI eligibility — the "
            "charges were already recovered when the cycle was paid.\n\n"
            "Eligibility then reads the latest **open** cycle instead: the ongoing daily "
            "procurement whose final payment has not been uploaded yet."
        ),
        request=MasterUploadSerializer,
        responses={202: DataUploadLogSerializer},
    )
    @action(detail=False, methods=["post"], url_path="procurement-final")
    def procurement_final(self, request):
        return self._accept(request, DataUploadLog.UploadType.PROCUREMENT, is_final_payment=True)

    @extend_schema(
        summary="Download the assignment sheet, already filled in",
        description=(
            "Every MPP, one per row, with whichever Mait currently covers it — so an admin "
            "edits what is there instead of composing a file and guessing at the headers.\n\n"
            "Unassigned MPPs are included with the Sahayak columns blank: they are the rows "
            "most likely to need filling, and a template that omitted them would hide the "
            "work."
        ),
        responses={200: bytes},
    )
    @action(detail=False, methods=["get"], url_path="assignment-template")
    def assignment_template(self, request):
        return assignment_template_response()

    @extend_schema(
        summary="Which masters have a copy to download",
        description=(
            "One entry per SAP master, saying whether there is a landed upload behind it, "
            "what it was, and whether its workbook is already built."
            "\n\n"
            "Sent as a list rather than left for the screen to assemble from the history, "
            "because the screen would have to know which statuses count as landed — and a "
            "portal offering a download of a failed upload is a portal handing back a file "
            "that never became the master."
        ),
        responses={200: dict},
    )
    @action(detail=False, methods=["get"], url_path="snapshots")
    def snapshots(self, request):
        masters = [
            DataUploadLog.UploadType.MEMBER,
            DataUploadLog.UploadType.MAIT,
            DataUploadLog.UploadType.MPP,
        ]

        results = []
        for upload_type in masters:
            upload = latest_upload(upload_type)
            results.append(
                {
                    "upload_type": upload_type,
                    "label": DataUploadLog.UploadType(upload_type).label,
                    "available": upload is not None,
                    "file_name": upload.file_name if upload else "",
                    "uploaded_at": (
                        (upload.finished_at or upload.created_at).isoformat() if upload else None
                    ),
                    "uploaded_by": (
                        (upload.uploaded_by.full_name or upload.uploaded_by.username)
                        if upload
                        else ""
                    ),
                    # Whether this one is already built. The Member master takes minutes to
                    # rebuild from scratch, and a button that looks identical whether it will
                    # answer in a second or in three is a button an operator gives up on.
                    "ready": bool(upload and has_snapshot(upload)),
                    "total_rows": upload.total_rows if upload else 0,
                    "success_rows": upload.success_rows if upload else 0,
                    "failed_rows": upload.failed_rows if upload else 0,
                }
            )

        return Response({"results": results})

    @extend_schema(
        summary="How far a master download has got",
        description=(
            "Polled while `snapshots/{master}/` is in flight, keyed by the token the client "
            "sent with it."
            "\n\n"
            "The wait on that endpoint is almost entirely the workbook being rebuilt, and "
            "until it is finished there is not one byte to send — so a client measuring the "
            "transfer sees nothing, then everything. This is the part that can honestly be "
            "measured: rows copied, out of rows to copy."
            "\n\n"
            "Zeroes where the token is unknown, which is the ordinary state for the first poll "
            "or two before the builder has reached its first checkpoint."
        ),
        parameters=[
            OpenApiParameter("token", description="The token sent with the download", type=str)
        ],
        responses={200: dict},
    )
    @action(detail=False, methods=["get"], url_path="snapshots-progress")
    def snapshot_progress(self, request):
        # A path that cannot collide with `snapshots/{master}/` rather than one that has to be
        # declared before it and stay there. Route order is not the sort of thing anybody
        # checks when adding an action.
        token = request.query_params.get("token") or ""
        return Response(cache.get(_progress_key(token)) or {"rows": 0, "total": 0})

    @extend_schema(
        summary="Download the last upload of a master, locked",
        description=(
            "The workbook this platform is currently running on, rebuilt and protected."
            "\n\n"
            "Not a blank template — the templates are the SAP exports themselves, which this "
            "portal has always said. This is *what we last loaded*, so an admin about to "
            "re-upload a corrected master can open the one in force and check a column "
            "against it."
            "\n\n"
            "**Protected, not sealed.** The sheet carries Excel's own protection, which stops "
            "the accidental edit — a stray keystroke, a dragged column — and can be removed by "
            "anyone who means to. It is not encryption, and one of these files is not "
            "evidence."
            "\n\n"
            "404 where nothing has landed for that master yet."
        ),
        responses={200: bytes},
    )
    @action(detail=False, methods=["get"], url_path=r"snapshots/(?P<upload_type>[a-z]+)")
    def snapshot(self, request, upload_type=None):
        masters = {
            DataUploadLog.UploadType.MEMBER,
            DataUploadLog.UploadType.MAIT,
            DataUploadLog.UploadType.MPP,
        }
        if upload_type not in masters:
            raise Http404("No such master.")

        upload = latest_upload(upload_type)
        if upload is None:
            raise Http404("Nothing has been uploaded for this master yet.")

        # The masters carry names, mobile numbers and member codes, so handing one back is a
        # PII read and is logged as one — the same treatment the exports get.
        record_audit(
            action=AuditLog.Action.PII_ACCESS,
            entity_type="master_snapshot",
            entity_id=str(upload.id),
            request=request,
            meta={"upload_type": upload_type, "file_name": upload.file_name},
        )

        # The client mints a token and polls `snapshots-progress/` with it while this request
        # is in flight. Optional: a caller that does not want progress simply omits it, and a
        # download that nobody is watching writes nothing.
        token = request.query_params.get("progress") or ""
        on_row = None
        if token:
            key = _progress_key(token)

            def on_row(written, total):
                cache.set(key, {"rows": written, "total": total}, PROGRESS_TTL_SECONDS)

        payload = snapshot_bytes(upload, on_row=on_row)

        if token:
            # Cleared rather than left to expire. The next download with a recycled token would
            # otherwise open on the last one's finished position and count backwards.
            cache.delete(_progress_key(token))
        stamp = timezone.localtime(upload.finished_at or upload.created_at).strftime("%Y-%m-%d")

        # One body, with its length stated.
        #
        # An xlsx is a zip and is not valid until its central directory is written, so there is
        # no honest way to stream one as it is assembled: the build has to finish first. Sending
        # the finished bytes in chunks *was* tried, to give the browser's reader more than one
        # reading to draw a bar from — and it made this endpoint take **12.6 seconds** for a
        # 482 KB file. `runserver` is wsgiref, which does a blocking write per chunk, so
        # fifteen chunks cost about eight tenths of a second each. Behind gunicorn it would be
        # fine and here it is unusable, and the development path is the one people run.
        #
        # So the framing is left to TCP, which delivers it in several reads anyway, and the
        # part of the wait that was actually invisible — the server building the workbook — is
        # reported by the client as its own phase instead. `Content-Length` matters either way:
        # it is what makes the bar a fraction rather than a stripe that only says "working".
        response = HttpResponse(
            payload,
            content_type=("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        )
        response["Content-Disposition"] = (
            f'attachment; filename="{upload_type}-master-{stamp}.xlsx"'
        )
        response["Content-Length"] = str(len(payload))
        # Readable cross-origin. On the no-Docker development path the portal is served on
        # :8080 and the API on :8000, and `Content-Length` is not a CORS-safelisted response
        # header — without this the browser hides it, `measured()` finds no total, and the
        # percentage silently becomes a stripe. Behind nginx the two share an origin and this
        # header is redundant; it costs nothing and the dev path is where it is noticed.
        response["Access-Control-Expose-Headers"] = "Content-Length, Content-Disposition"
        return response

    @extend_schema(
        summary="Download the original uploaded file",
        description=(
            "The exact file an operator uploaded for this import, streamed back unchanged — "
            "not the rebuilt master (`snapshots/`), but the raw SAP export as it was sent, so "
            "the office can open what was actually loaded on a given day.\n\n"
            "The file carries names, numbers and codes, so handing it back is a PII read and is "
            "audit-logged as one. 404 where the stored file is no longer on disk."
        ),
        responses={200: bytes},
    )
    @action(detail=True, methods=["get"], url_path="file")
    def file(self, request, pk=None):
        # `get_object` runs through `get_queryset`, so an operator can only download a file from
        # an upload inside their own zones — the download inherits the list's scoping.
        upload = self.get_object()
        if not upload.file:
            raise Http404("The uploaded file is no longer stored.")

        record_audit(
            action=AuditLog.Action.PII_ACCESS,
            entity_type="upload_file",
            entity_id=str(upload.id),
            request=request,
            meta={"upload_type": upload.upload_type, "file_name": upload.file_name},
        )

        # Streamed straight from storage (local disk or S3), as the bytes that were stored — no
        # rebuild, so the download starts at once and `FileResponse` states the length for the
        # client's progress bar. The stored name is handed back so the saved file reads as the
        # one that was uploaded.
        response = FileResponse(
            upload.file.open("rb"),
            as_attachment=True,
            filename=upload.file_name or f"upload-{upload.id}.xlsx",
        )
        # Local dev serves the portal and the API on different ports; without this the browser
        # hides Content-Length/Content-Disposition cross-origin and the progress bar and filename
        # are lost. Redundant behind a shared-origin proxy, harmless there.
        response["Access-Control-Expose-Headers"] = "Content-Length, Content-Disposition"
        return response

    @extend_schema(
        summary="Row-level error report",
        description=(
            "Rows rejected during import, with the spreadsheet row number so they can be "
            "corrected at source (SRS §6.1.4). Valid rows from the same file are already "
            "committed."
        ),
        responses={200: UploadErrorRowSerializer(many=True)},
    )
    @action(detail=True, methods=["get"], url_path="errors")
    def errors(self, request, pk=None):
        upload = self.get_object()
        return Response(
            {
                "upload_id": upload.id,
                "file_name": upload.file_name,
                "upload_type": upload.upload_type,
                "failed_rows": upload.failed_rows,
                "truncated": len(upload.error_report or []) < upload.failed_rows,
                # Which identifying columns this file's rows carry. Sent rather than hardcoded
                # in the page: a Member rejection and an assignment rejection are identified by
                # different cells, and the report is one screen for all four.
                "columns": cols.identity_labels(upload.upload_type),
                "results": upload.error_report or [],
            }
        )


@extend_schema(tags=["master-data"])
@extend_schema_view(
    list=extend_schema(
        parameters=[
            OpenApiParameter(
                name="network",
                type=bool,
                required=False,
                description=(
                    "`1` to search every zone rather than the caller's own — the Mait "
                    "editor's MPP picker. Honoured only for an office account holding the "
                    "Maits or Assignment section; ignored for anyone else."
                ),
            )
        ]
    )
)
class MPPViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """MPP directory (SRS §9.3)."""

    permission_classes = [IsAdminOrMaitReadOnly]
    lookup_field = "mpp_code"
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["plant_code", "district_code", "tehsil_code", "mait", "is_active"]
    search_fields = ["mpp_code", "mpp_name"]

    def get_queryset(self):
        # `mait__user` is selected because the list reports whether the assigned Mait has ever
        # been activated — without it that is one extra query per row.
        queryset = MPP.objects.select_related("mait", "mait__user")
        user = self.request.user
        # SRS §6.2.3 — a Mait only ever sees their own MPPs. Enforced in the queryset rather
        # than by a filter the client supplies, so it cannot be bypassed by omitting one.
        #
        # The Mait sees the *whole* set they are assigned, active and retired alike. A point the
        # SAP master has marked inactive is not hidden: in a young deployment the master lags the
        # ground, and a Mait who still visits a point the sheet calls retired must be able to
        # record there — hiding it stranded exactly that work. The `is_active` flag rides along on
        # each row (so the app can mark a retired one), but it no longer decides what the Mait can
        # see or serve.
        mait = getattr(user, "mait_profile", None)
        if mait is not None and not user.is_admin:
            queryset = queryset.filter(mait=mait)
        # And an office account to its zones. `plant_code` on the MPP itself, so this is the
        # one model where the scope needs no join at all — unless the Mait editor is asking
        # (`_network_wide`): coverage can be handed out across zones, so its picker must be
        # able to find an MPP in any of them.
        if not self._network_wide():
            queryset = apply_scope(queryset, self.request, "plant_code")
        if self.action in ("retrieve", "list"):
            # A Mait sees the count of *active* members, matching the active-only member list
            # the field app opens for an MPP; an admin sees the full count for management.
            if mait is not None and not user.is_admin:
                member_filter = Count(
                    "members", filter=Q(members__activation_status=Member.ACTIVE_STATUS)
                )
            else:
                member_filter = Count("members")
            queryset = queryset.annotate(member_count=member_filter)
        return queryset

    def _network_wide(self) -> bool:
        """
        Whether this read skips the zone scope: ``?network=1``, from an account that assigns.

        The Mait editor (Maits and Assignment screens) already saves any MPP code, whatever
        zone it reports into — a zonal user hands a village across the boundary when a Mait's
        round crosses it. Its picker was scoped all the same, so an MPP in another zone could
        be typed but never found. Only an office account holding Maits or Assignment may ask,
        and only for reading the directory; everything else stays zone-scoped.
        """
        if self.request.query_params.get("network") not in ("1", "true"):
            return False
        user = self.request.user
        return bool(
            user.is_authenticated
            and user.is_admin
            and user.can_view_section(PortalSection.MAITS, PortalSection.ASSIGNMENTS)
        )

    def get_serializer_class(self):
        if self.action == "assign_mait":
            return MPPAssignmentSerializer
        return MPPDetailSerializer if self.action == "retrieve" else MPPListSerializer

    @extend_schema(
        summary="The plants, for the directory's filter",
        description=(
            "Every distinct plant with its name and how many MPPs report into it.\n\n"
            "A plant is the dairy a collection point reports into. There is no plant master "
            "to read from — the code and the name arrive on each MPP row in the SAP export — "
            "so they are grouped here rather than derived in the browser from whatever page "
            "of the directory happened to load."
        ),
        responses={200: dict},
    )
    @action(detail=False, methods=["get"], url_path="plants")
    def plants(self, request):
        # `get_queryset` is used rather than the model, so a Mait asking sees only the plants
        # their own MPPs report into — the same scoping the directory itself is under.
        rows = (
            self.get_queryset()
            .exclude(plant_code="")
            .values("plant_code", "plant_name")
            .annotate(mpp_count=Count("id"))
            .order_by("plant_code")
        )
        return Response({"results": list(rows)})

    @extend_schema(
        summary="Reassign this MPP to a different Mait",
        description=(
            "Overrides the SAP-derived default (SRS §6.2.2). The assignment is what scopes "
            "a Mait's app, so this moves the MPP and its members out of one Mait's view and "
            "into another's. Pass null to unassign."
        ),
        request=MPPAssignmentSerializer,
        responses={200: MPPDetailSerializer},
    )
    @action(
        detail=True,
        methods=["patch"],
        url_path="assign-mait",
        permission_classes=[IsAdmin, in_section(PortalSection.ASSIGNMENTS)],
    )
    def assign_mait(self, request, mpp_code=None):
        mpp = self.get_object()
        serializer = MPPAssignmentSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)

        previous = mpp.mait
        mpp.mait = serializer.context.get("mait")
        mpp.save(update_fields=["mait", "updated_at"])

        record_audit(
            action=AuditLog.Action.UPDATE,
            entity_type="mpp",
            entity_id=mpp.id,
            request=request,
            meta={
                "mpp_code": mpp.mpp_code,
                "before": previous.sahayak_vendor_code if previous else None,
                "after": mpp.mait.sahayak_vendor_code if mpp.mait else None,
            },
        )
        mpp = (
            MPP.objects.select_related("mait")
            .annotate(member_count=Count("members"))
            .get(pk=mpp.pk)
        )
        return Response(MPPDetailSerializer(mpp).data)


@extend_schema(tags=["master-data"])
class MemberViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """
    Member search (SRS §9.3).

    Backed by the ``member_mpp_name_idx`` composite index — the table holds 105k+ rows, so an
    unindexed search here would be the slowest thing a Mait does all day.
    """

    permission_classes = [IsAdminOrMaitReadOnly, in_section(PortalSection.MEMBERS)]
    # Declared so the Aadhaar reveal can set its own; unset, the scoped throttle leaves every
    # other action here exactly as it was.
    throttle_scope = None
    lookup_field = "member_code"
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["mpp__mpp_code", "activation_status", "mobile_no", "mobile_source"]
    # The SAP vendor too: it is what the dairy's own systems know a member by, and unlike the
    # member code it does not change when she moves to another MPP.
    search_fields = ["member_name", "member_code", "sap_vendor_code", "mobile_no"]

    def get_queryset(self):
        queryset = Member.objects.select_related("mpp", "mobile_updated_by")
        # The member's procurement periods, newest first — the picker pill and the milk panel
        # both read the latest from the prefetch, so a page of members costs one extra query,
        # not one per row. A member has at most a handful of periods.
        queryset = queryset.prefetch_related("procurements")
        if self.action == "retrieve":
            # Only on detail: the list serializer has no animals, and prefetching for a
            # 105k-row search would cost a second query per page for nothing.
            queryset = queryset.prefetch_related(animals_with_history())
        user = self.request.user
        mait = getattr(user, "mait_profile", None)
        if mait is not None and not user.is_admin:
            # A Mait only ever works with their own MPPs' *active* members. An inactive ("No")
            # member has left the rolls; the office still needs her, so the portal (admins)
            # keeps seeing everyone, but the field app's search never surfaces her.
            queryset = queryset.filter(mpp__mait=mait, activation_status=Member.ACTIVE_STATUS)
        # The members who cannot authorise a payment, asked for by name. `?mobile_no=` cannot
        # say it: the filter backend treats an empty value as no filter at all, so the screen
        # asking for "no number" was handed every member.
        if self.request.query_params.get("no_mobile") in ("true", "1"):
            queryset = queryset.filter(mobile_no="")
        return apply_scope(queryset, self.request, "mpp__plant_code")

    def get_serializer_class(self):
        if self.action == "mobile":
            return MemberMobileChangeSerializer
        return MemberDetailSerializer if self.action == "retrieve" else MemberListSerializer

    def get_serializer_context(self):
        # The eligibility threshold and whether the gate is live, computed once for the page.
        context = super().get_serializer_context()
        context.update(procurement_serializer_context())
        return context

    def get_serializer(self, *args, **kwargs):
        # The AI each member on the page has drawn against this cycle's milk, in a handful of
        # queries rather than one per row — so eligibility nets it off without a per-member hit.
        if kwargs.get("many") and args and self.action == "list":
            from .procurement import ai_deducted_by_member

            members = list(args[0])
            args = (members, *args[1:])
            periods_by_member = {member.id: list(member.procurements.all()) for member in members}
            kwargs["context"] = {
                **self.get_serializer_context(),
                "ai_deducted_map": ai_deducted_by_member(periods_by_member),
            }
        return super().get_serializer(*args, **kwargs)

    @extend_schema(
        summary="Change a member's mobile number (Admin only)",
        description=(
            "The number payment and verification OTPs go to, so an Admin's job alone, with a "
            "`reason`, and audited with both numbers masked. The number becomes "
            "`mobile_source: office` and **no member-master upload replaces it**.\n\n"
            "Send `expected_mobile` — the number you were looking at. If it has changed since, "
            "the answer is `409` with the number now on file, rather than one correction "
            "silently replacing another. `shared_with` lists other members already on this "
            "number: a warning, because a household often shares one phone."
        ),
        request=MemberMobileChangeSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="mobile",
        permission_classes=[IsAdmin, in_section(PortalSection.MEMBERS)],
    )
    def mobile(self, request, member_code=None):
        # Through the scoped queryset: a member outside this admin's zones is a 404.
        member = self.get_object()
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
        fresh = Member.objects.select_related("mpp", "mobile_updated_by").get(pk=member.pk)
        return Response(
            {
                "member": MemberListSerializer(fresh).data,
                "shared_with": change.shared_with,
            }
        )

    @extend_schema(
        summary="A member's full Aadhaar, for an Admin to check it (audited)",
        description=(
            "The list carries the Aadhaar masked to its last four (SRS §16). This is the one "
            "place the whole number comes from, so an Admin on the phone can check that the "
            "caller is who they say they are. "
            "**One member at a time, logged against the operator's account** as a personal "
            "data read, never cached, and rate-limited — a reveal is a deliberate act about one "
            "person, not a way to read the roll."
        ),
        responses={200: OpenApiTypes.OBJECT},
    )
    @action(
        detail=True,
        methods=["get"],
        url_path="aadhaar",
        permission_classes=[IsAdmin, in_section(PortalSection.MEMBERS)],
        throttle_scope="aadhaar_reveal",
    )
    def aadhaar(self, request, member_code=None):
        # Through the scoped queryset: a member outside this admin's zones is a 404.
        member = self.get_object()
        number = member.aadhar_no or ""
        record_audit(
            action=AuditLog.Action.PII_ACCESS,
            entity_type="member",
            entity_id=member.id,
            request=request,
            meta={"aadhaar_viewed": True, "member_code": member.member_code},
        )
        response = Response(
            {"member_code": member.member_code, "aadhar_no": number, "on_file": bool(number)}
        )
        # Not for a browser cache or a proxy: this is one person's identity number.
        response["Cache-Control"] = "no-store"
        return response

    @extend_schema(
        summary="Every change the office made to a member's number",
        responses={200: OpenApiTypes.OBJECT},
    )
    @action(
        detail=True,
        methods=["get"],
        url_path="mobile-history",
        permission_classes=[IsAdmin, in_section(PortalSection.MEMBERS)],
    )
    def mobile_history(self, request, member_code=None):
        member = self.get_object()
        return Response({"results": history_of_mobile(member)})

    @extend_schema(
        summary="Every member code she has had, and the inseminations under each",
        description=(
            "A member who moves to another MPP is given a new member code there; her SAP "
            "vendor code stays the same. So the member master holds her twice — the old code "
            "and the new — and her inseminations are split between them. This puts them back "
            "together by the vendor code: `codes` is every member code that vendor has had "
            "(`current` marks the one asked about), and `events` is every AI event under any of "
            "them, newest first, each saying which code it was recorded against. A member with "
            "no vendor code on file has only her own code. Capped at the latest 500 events."
        ),
        responses={200: OpenApiTypes.OBJECT},
    )
    @action(
        detail=True,
        methods=["get"],
        url_path="history",
        permission_classes=[IsAdmin, in_section(PortalSection.MEMBERS)],
    )
    def history(self, request, member_code=None):
        from apps.ai_events.models import AIEvent

        # Through the scoped queryset: a member outside this admin's zones is a 404. Her other
        # codes are then shown wherever they are — it is her history, and a member who moved
        # in from another zone did not leave half of it behind.
        member = self.get_object()
        vendor = (member.sap_vendor_code or "").strip()
        codes = (
            Member.objects.filter(sap_vendor_code=vendor).select_related("mpp")
            if vendor
            else Member.objects.filter(pk=member.pk).select_related("mpp")
        )
        codes = list(codes.order_by("activation_date", "member_code"))
        # Counted apart from the list: the list is capped, a count under each code is not.
        counts = dict(
            AIEvent.objects.filter(member__in=codes)
            .values_list("member_id")
            .annotate(n=Count("id"))
            .values_list("member_id", "n")
        )
        events = list(
            AIEvent.objects.filter(member__in=codes)
            .select_related("member", "mpp", "mait", "animal", "semen_batch")
            .order_by("-created_at")[:500]
        )
        return Response(
            {
                "sap_vendor_code": vendor,
                "codes": [
                    {
                        "member_code": row.member_code,
                        "member_name": row.member_name,
                        "mpp_code": row.mpp.mpp_code,
                        "mpp_name": row.mpp.mpp_name,
                        "activation_status": row.activation_status,
                        "activation_date": row.activation_date,
                        "deactivation_date": row.deactivation_date,
                        "current": row.pk == member.pk,
                        "ai_count": counts.get(row.pk, 0),
                    }
                    for row in codes
                ],
                "events": [
                    {
                        "id": event.id,
                        "status": event.status,
                        "status_display": event.get_status_display(),
                        "at": event.performed_at or event.completed_at or event.created_at,
                        "member_code": event.member.member_code,
                        "mpp_code": event.mpp.mpp_code,
                        "mpp_name": event.mpp.mpp_name,
                        "mait_name": event.mait.name,
                        "animal_type": event.animal.animal_type,
                        "breed": event.animal.breed,
                        "ear_tag_no": event.animal.ear_tag_no or "",
                        "semen_breed": getattr(event.semen_batch, "breed", "") or "",
                    }
                    for event in events
                ],
            }
        )

    @extend_schema(
        summary="A member's milk procurement, as clean decadal cycles",
        description=(
            "Her stored procurement is SAP's overlapping cumulative snapshots; this returns them "
            "grouped into the dairy's three decadal payment cycles (1st–10th, 11th–20th, "
            "21st–end), each de-duplicated so the overlapping windows are not summed. Newest "
            "first: the first cycle (`is_current`) is the open, running one — `available` is its "
            "milk net of the AI already drawn from it — and a `settled` cycle carries a final "
            "ZRPAYTM payment, so it reports `net_value` and the `deduction` recovered. The "
            "procurement-history screen reads this."
        ),
        responses={200: OpenApiTypes.OBJECT},
    )
    @action(
        detail=True,
        methods=["get"],
        url_path="procurement",
        permission_classes=[IsAdmin, in_section(PortalSection.MEMBERS)],
    )
    def procurement(self, request, member_code=None):
        from .procurement import gate_active, procurement_cycles, standard_ai_rate

        member = self.get_object()
        return Response(
            {
                "member_code": member.member_code,
                "member_name": member.member_name,
                "sap_vendor_code": member.sap_vendor_code,
                "mpp_code": member.mpp.mpp_code if member.mpp_id else "",
                "mpp_name": member.mpp.mpp_name if member.mpp_id else "",
                "gated": gate_active(),
                "threshold": str(standard_ai_rate()),
                "cycles": procurement_cycles(member),
            }
        )

    @extend_schema(
        summary="Search members",
        parameters=[
            OpenApiParameter(
                "search",
                description="Matches member name, member code, SAP vendor code or mobile number.",
                required=False,
                type=str,
            ),
            OpenApiParameter(
                "mpp__mpp_code",
                description="Restrict to one MPP. The mobile app always sends this.",
                required=False,
                type=str,
            ),
            OpenApiParameter(
                "no_mobile",
                description="`true` for only the members with no usable number on file.",
                required=False,
                type=bool,
            ),
        ],
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)


@extend_schema(tags=["master-data"])
class NonMemberViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """
    The non-members a Mait works with in the field (SRS §9.3).

    **Scoped by MPP, not by who typed the row in.** It used to be `created_by_mait`, which was
    wrong in two ways that only showed up once registering the same woman twice became
    impossible. A Mait who registered her in March and returns in August could still find her;
    a Mait who took over that MPP could not see her at all, and the only thing the app offered
    them was the registration form — which now refuses the Aadhaar as a duplicate and leaves
    them with a farmer they cannot serve and cannot re-create.

    An MPP is the unit of work here, the same way it is for members (`MemberViewSet` has always
    scoped this way), so the rule is the same rule: a Mait sees the farmers at the collection
    points they cover, and nothing else (SRS §16).
    """

    serializer_class = NonMemberSerializer
    permission_classes = [IsMait]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_fields = ["mpp__mpp_code"]
    # A Mait is told a name in the yard and reads a number off a phone. Both find her.
    search_fields = ["name", "mobile_no", "father_husband_name"]

    def get_queryset(self):
        mait = getattr(self.request.user, "mait_profile", None)
        if mait is None:
            return NonMember.objects.none()

        queryset = NonMember.objects.filter(mpp__mait=mait)
        if self.action == "list":
            # What the picker needs to tell two women in one village apart, counted in SQL:
            # a page of rows that each queried for their own animals would be a query per row.
            queryset = queryset.annotate(
                animal_count=Count("animals", distinct=True),
                ai_event_count=Count("ai_events", distinct=True),
                last_ai_at=Max("ai_events__created_at"),
            ).order_by("name")
        if self.action == "retrieve":
            queryset = queryset.prefetch_related(animals_with_history())
        return queryset

    def get_serializer_class(self):
        # The detail shape carries the animals already registered to this farmer, which is
        # what step 4 of the capture flow picks from.
        if self.action == "aadhaar":
            return NonMemberAadhaarSerializer
        if self.action == "list":
            return NonMemberPickerSerializer
        return NonMemberDetailSerializer if self.action == "retrieve" else NonMemberSerializer

    @extend_schema(
        summary="The non-members already registered at an MPP",
        description=(
            "What the capture flow offers a Mait once they have said *non-member* and picked "
            "the collection point. Without it the only path was the registration form, so a "
            "farmer served a second time was registered a second time — and since one Aadhaar "
            "is now one farmer, that path simply refuses.\n\n"
            "Scoped to the MPPs the requesting Mait covers. Pass `mpp__mpp_code` for one of "
            "them, and `search` for her name, her number or the household name.\n\n"
            "Each row carries how many animals are on her record and when she was last "
            "served, because a Mait picking from a list of names in one village needs "
            "something other than the name to tell two of them apart."
        ),
        responses={200: NonMemberPickerSerializer},
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(
        summary="Is this farmer already on file?",
        description=(
            "Asked by the registration form while the Mait is still typing, so a farmer who "
            "should not be registered as a non-member is caught **before** she is asked for "
            "cash. It answers with the same rule the create enforces "
            "(`masterdata.identity`) — there is one implementation, because a form that "
            "promised an answer the create then contradicted would be worse than no inline "
            "check.\n\n"
            "Send one of `aadhar_no` or `mobile_no`.\n\n"
            "`blocking` is the difference between the two. An Aadhaar match **is** the same "
            "person and the form must not go on. A mobile match is a question — a mother and "
            "a daughter share a handset, and a household often has one phone — so it is "
            "surfaced as a warning the Mait can look at and continue past.\n\n"
            "Throttled, and it answers only about farmers at the requesting Mait's own MPPs "
            "for the mobile lookup. The Aadhaar lookup is platform-wide because that is the "
            "whole point of it — a member at another collection point is still a member."
        ),
        request=FarmerIdentityCheckSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    @action(detail=False, methods=["post"], url_path="check")
    def check(self, request):
        """
        Answer, without ever putting the number in a log or a response.

        What comes back names the farmer it clashed with, which is the one thing a Mait needs
        in order to act — but the number they typed is never echoed, and nothing here writes
        it anywhere. The audit trail is deliberately not touched: this is a read a Mait makes
        several times per registration as the digits go in, and a trail of them would bury the
        registrations themselves.
        """
        serializer = FarmerIdentityCheckSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        aadhaar = "".join(c for c in (data.get("aadhar_no") or "") if c.isdigit())
        if len(aadhaar) == 12:
            clash = aadhaar_clash(aadhaar)
            return Response(
                {
                    "available": clash is None,
                    # An Aadhaar match is the same person. There is nothing to weigh.
                    "blocking": clash is not None,
                    "kind": clash.kind if clash else "",
                    "detail": clash.detail if clash else "",
                }
            )

        clash = mobile_clash(data.get("mobile_no") or "")
        return Response(
            {
                "available": clash is None,
                # Never blocking: see `mobile_clash`. One phone per household is normal.
                "blocking": False,
                "kind": clash.kind if clash else "",
                "detail": clash.detail if clash else "",
            }
        )

    @extend_schema(
        summary="The farmers at an MPP, as thin as a duplicate check can be",
        description=(
            "A name, a mobile number and whether she is a member — for every farmer at one of "
            "the requesting Mait's collection points, members and non-members together.\n\n"
            "Downloaded and kept on the handset so the registration form can warn about a "
            "number already on file **with no signal**, which is when a farmer is most likely "
            "to be registered a second time. It carries no Aadhaar and never will: the "
            "Aadhaar match is the check that decides, and twelve digits is small enough that "
            "a downloaded set could be brute-forced whatever it was hashed with "
            "(`masterdata.identity`). The mobile number is already served to the app "
            "unmasked, because a Mait has to be able to ring a farmer.\n\n"
            "Not paginated. A collection point is a village: the largest on this data has a "
            "few hundred farmers, and a roster delivered in pages is a roster that is "
            "incomplete on the handset exactly when the network is gone."
        ),
        parameters=[
            OpenApiParameter(
                "mpp__mpp_code",
                str,
                required=True,
                description="The collection point whose farmers to list.",
            )
        ],
        responses={200: FarmerRosterRowSerializer(many=True)},
    )
    @action(detail=False, methods=["get"])
    def roster(self, request):
        mait = getattr(request.user, "mait_profile", None)
        mpp_code = (request.query_params.get("mpp__mpp_code") or "").strip()
        if mait is None or not mpp_code:
            return Response([])

        # Scoped the same way every other read here is: a Mait sees the farmers at the
        # collection points they cover, and nothing else (SRS §16).
        mpp = MPP.objects.filter(mpp_code=mpp_code, mait=mait).first()
        if mpp is None:
            return Response([])

        rows = [
            {"name": name, "mobile_no": mobile, "kind": "member"}
            for name, mobile in Member.objects.filter(mpp=mpp)
            .exclude(mobile_no="")
            .values_list("member_name", "mobile_no")
        ] + [
            {"name": name, "mobile_no": mobile, "kind": "non_member"}
            for name, mobile in NonMember.objects.filter(mpp=mpp)
            .exclude(mobile_no="")
            .values_list("name", "mobile_no")
        ]
        return Response(FarmerRosterRowSerializer(rows, many=True).data)

    def _replay(self, client_uuid):
        """
        The non-member this ``client_uuid`` already registered, if there is one.

        The same rule the AI event and the animal have, and the reason is sharpest here: the
        offline queue retries blindly (ADR 0003), and a duplicate non-member is a farmer who
        can be asked for cash a second time for one service. Answering with the row that
        already exists turns the retry into a no-op.

        Scoped to what this caller may see, so a key — which is `Math.random` on a handset,
        not a secret — cannot fish another Mait's farmer out of the database.
        """
        if not client_uuid:
            return None
        try:
            return self.get_queryset().filter(client_uuid=client_uuid).first()
        except (DjangoValidationError, ValueError, TypeError):
            # Not a UUID at all. Let the serializer produce the readable field error.
            return None

    def create(self, request, *args, **kwargs):
        replayed = self._replay(request.data.get("client_uuid"))
        if replayed is not None:
            return Response(NonMemberDetailSerializer(replayed).data, status=status.HTTP_200_OK)
        return super().create(request, *args, **kwargs)

    def get_serializer_context(self):
        # The serializer needs to know whose MPPs are whose before it accepts one.
        context = super().get_serializer_context()
        context["mait"] = getattr(self.request.user, "mait_profile", None)
        return context

    def perform_create(self, serializer):
        """
        Stamp the creating Mait, and the moment she consented, server-side.

        Neither is taken from the request body as a value — the Mait because that would let one
        attribute a registration to another (SRS §16), and the consent time because a handset
        clock is not evidence of when anything happened. The app sends `consent` as the fact
        that she agreed; the server decides what time it is.
        """
        mait = getattr(self.request.user, "mait_profile", None)
        consented = serializer.validated_data.pop("consent", False)
        non_member = serializer.save(
            created_by_mait=mait,
            consent_captured_at=timezone.now() if consented else None,
        )
        record_audit(
            action="create",
            entity_type="non_member",
            entity_id=non_member.id,
            request=self.request,
            meta={"mpp_id": non_member.mpp_id},
        )

    @extend_schema(
        summary="Attach her Aadhaar card",
        description=(
            "Multipart: `front`, `back`, or both. Photographed at registration, as evidence "
            "behind the number that was typed.\n\n"
            "Separate from registration rather than part of it, like an animal's portrait: "
            "the record must survive a village connection dropping a JPEG, because the flow "
            "is standing on her id by then and losing it costs the whole form again.\n\n"
            "The stored URLs are never returned. The response says whether each face is on "
            "file — `aadhar_front_captured` and `aadhar_back_captured` — because a Mait needs "
            "to know the step is done and a link to somebody's identity card has no business "
            "in a handset's cache."
        ),
        request=NonMemberAadhaarSerializer,
        responses={200: NonMemberSerializer},
    )
    @action(detail=True, methods=["patch"], parser_classes=[MultiPartParser, FormParser])
    def aadhaar(self, request, pk=None):
        non_member = self.get_object()

        serializer = NonMemberAadhaarSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        # Outside any transaction: an upload holds the connection for as long as the village
        # network takes, and a transaction held open that long blocks whatever sits behind it.
        changed = []
        if serializer.validated_data.get("front"):
            non_member.aadhar_front_url = store_aadhaar_image(
                non_member, serializer.validated_data["front"], face="front"
            )
            changed.append("aadhar_front_url")
        if serializer.validated_data.get("back"):
            non_member.aadhar_back_url = store_aadhaar_image(
                non_member, serializer.validated_data["back"], face="back"
            )
            changed.append("aadhar_back_url")

        non_member.save(update_fields=[*changed, "updated_at"])

        record_audit(
            action=AuditLog.Action.UPDATE,
            entity_type="non_member",
            entity_id=non_member.id,
            request=request,
            # Which faces arrived, never where they landed. An audit row is read by more
            # people than the record is.
            meta={"aadhaar_faces": [f.replace("aadhar_", "").replace("_url", "") for f in changed]},
        )
        return Response(NonMemberSerializer(non_member).data)


@extend_schema(tags=["master-data"])
class AdminNonMemberViewSet(
    mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    """
    The farmers Maits registered in the field, for the back office (SRS §9.3, W10b).

    Separate from ``NonMemberViewSet`` rather than a permission branch on it, because the two
    answer different questions. That one is a Mait's own working set — scoped to what they
    created, because a Mait has no business reading another's farmers (SRS §16). This one is
    the whole population, and it exists because until now nobody outside the app could see it
    at all: a non-member is registered on a form that ends with cash changing hands, and the
    only oversight of that was the row's absence from every admin screen.

    Counts are annotated rather than serialised per row. A farmer with four animals and eleven
    inseminations is one row here, and a property that queried for each would be a page of
    fifty rows costing a hundred queries.
    """

    permission_classes = [IsAdmin, in_section(PortalSection.NON_MEMBERS)]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["mpp__mpp_code", "created_by_mait", "relation"]
    search_fields = ["name", "mobile_no", "father_husband_name"]
    ordering_fields = ["created_at", "name"]
    ordering = ["-created_at"]

    def get_queryset(self):
        queryset = NonMember.objects.select_related("mpp", "created_by_mait").annotate(
            animal_count=Count("animals", distinct=True),
            ai_event_count=Count("ai_events", distinct=True),
        )
        if self.action == "retrieve":
            # Only on detail: the list has no animals column, and prefetching for a page of
            # fifty would buy a second query for nothing.
            queryset = queryset.prefetch_related(animals_with_history())
        return apply_scope(queryset, self.request, "mpp__plant_code")

    def get_serializer_class(self):
        if self.action == "retrieve":
            return AdminNonMemberDetailSerializer
        return AdminNonMemberListSerializer

    @extend_schema(
        summary="Search the non-members Maits have registered",
        parameters=[
            OpenApiParameter(
                "search",
                description="Matches her name, her mobile number, or the household name.",
                required=False,
                type=str,
            ),
            OpenApiParameter(
                "no_card",
                description=(
                    "`true` returns only the farmers missing one or both faces of their "
                    "Aadhaar card — the rows the back office has to chase."
                ),
                required=False,
                type=bool,
            ),
        ],
        responses={200: AdminNonMemberListSerializer},
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        # A queue, not a filter: these are the registrations that cannot be checked against
        # anything, and they are the reason an operator opens this screen twice.
        if str(self.request.query_params.get("no_card", "")).lower() in ("true", "1"):
            queryset = queryset.filter(Q(aadhar_front_url="") | Q(aadhar_back_url=""))
        return queryset

    @extend_schema(
        summary="Export the non-member roster as a workbook",
        description=(
            "The same rows the list returns, as an .xlsx — the whole filtered set, not the "
            "page. `search`, `mpp__mpp_code`, `created_by_mait`, `relation`, `no_card` and "
            "`ordering` all apply, so the file matches the screen it was taken from.\n\n"
            "**Carries full Aadhaar and mobile numbers**, unlike the AI-event and Pregnancy "
            "exports, which mask them. This file is what a farmer is verified *against* — an "
            "operator reads the row beside her card — and a masked number cannot be checked "
            "against anything. The same people can already read the number off the card "
            "images on the detail endpoint, so this opens no new door; every export is "
            "audit-logged against the admin who ran it, with the filters they used, and the "
            "workbook's first row says what it holds."
        ),
        parameters=[
            OpenApiParameter(
                "no_card",
                description="`true` exports only the farmers missing a face of their Aadhaar.",
                required=False,
                type=bool,
            ),
        ],
        responses={200: bytes},
    )
    @action(detail=False, methods=["get"])
    def export(self, request):
        # Through `filter_queryset`, not a fresh query, so there is exactly one definition of
        # what this screen is showing. An export that built its own filters is one that drifts
        # from the list the first time either side is touched.
        #
        # The position columns are annotated here rather than in `get_queryset`, because only
        # the file has them: the list screen shows no coordinates, and four correlated
        # subqueries on every page of fifty would be paid for nothing.
        queryset = with_last_known_position(self.filter_queryset(self.get_queryset()))

        record_audit(
            action=AuditLog.Action.PII_ACCESS,
            entity_type="report",
            entity_id="non_members_export",
            request=request,
            meta={
                "filters": dict(request.query_params.items()),
                "columns": [title for title, _width, _text in export_columns],
            },
        )

        return non_member_workbook_response(queryset)

    @extend_schema(
        summary="One non-member, with her card and her animals",
        description=(
            "The only endpoint that returns the Aadhaar card image URLs. The Mait's own app is "
            "told a boolean instead, because a link to an identity document has no business in "
            "a handset's cache — an admin checking that the number typed matches the card has "
            "to see the card. **The read is audit-logged against the operator's account.**"
        ),
        responses={200: AdminNonMemberDetailSerializer},
    )
    def retrieve(self, request, *args, **kwargs):
        non_member = self.get_object()

        # Logged in the same spirit as unmasking a member's Aadhaar: this response carries
        # photographs of a government identity document, and who looked at one is part of
        # holding them at all (SRS §7, §16).
        if non_member.aadhar_front_url or non_member.aadhar_back_url:
            record_audit(
                action=AuditLog.Action.PII_ACCESS,
                entity_type="non_member",
                entity_id=non_member.id,
                request=request,
                meta={"aadhaar_card_viewed": True},
            )

        return Response(self.get_serializer(non_member).data)


@extend_schema(tags=["master-data"])
class FarmerOTPSendView(APIView):
    """Send a verification code to a farmer's own number (SRS §6.5)."""

    permission_classes = [IsMait]
    throttle_scope = "otp_send"

    @extend_schema(
        summary="Send a farmer verification code",
        description=(
            "The code goes to the number on the farmer's record, never to a number in the "
            "request. A Mait who could nominate the destination could nominate their own "
            "phone, and a verification a Mait can satisfy alone verifies nothing.\n\n"
            "A farmer whose record carries no mobile number cannot be verified at all, and "
            "is refused here rather than at the end of the capture."
        ),
        request=FarmerKeySerializer,
        responses={200: dict},
    )
    def post(self, request):
        serializer = FarmerKeySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        mait = getattr(request.user, "mait_profile", None)
        farmer, mobile_no = resolve_farmer(mait=mait, **serializer.validated_data)
        if farmer is None:
            return Response(
                {"detail": "No such farmer at your MPPs."}, status=status.HTTP_404_NOT_FOUND
            )
        if not mobile_no:
            return Response(
                {"detail": "No mobile number on record — she must add it at the collection point."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # The eligibility gate: a member is sent a code only once she has poured enough milk to
        # cover the AI charge the dairy will deduct. A non-member pays cash and is never gated.
        blocked = code_block_reason(farmer)
        if blocked:
            return Response(
                {"detail": blocked, "code": "not-eligible"}, status=status.HTTP_409_CONFLICT
            )

        issue_otp(mobile_no=mobile_no, purpose=OTPLog.Purpose.FARMER_VERIFY)
        return Response(
            {
                "mobile_no": mask_mobile(mobile_no),
                "expires_in_seconds": settings.OTP_EXPIRY_SECONDS,
            }
        )


class FarmerOfficeCodeSerializer(FarmerKeySerializer):
    reason = serializers.CharField(max_length=200, required=False, allow_blank=True)


@extend_schema(tags=["master-data"])
class FarmerOTPOfficeView(APIView):
    """The farmer's code did not reach her: ask the office to phone it to her instead."""

    permission_classes = [IsMait]
    throttle_scope = "super_otp_request"

    @extend_schema(
        summary="Ask the office to phone the farmer her verification code",
        description=(
            "For when the SMS from `/farmers/otp/send/` does not reach her. The office "
            "generates a code on the portal and calls **her**, on the number on her record — "
            "never the Mait — and she reads it to the Mait as she would have read the SMS. It "
            "is then checked at `/farmers/otp/verify/` like any other code.\n\n"
            "Refused until the SMS has actually been tried for her within the hour."
        ),
        request=FarmerOfficeCodeSerializer,
        responses={200: dict},
    )
    def post(self, request):
        from apps.accounts.super_otp import request_farmer_code

        serializer = FarmerOfficeCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        mait = getattr(request.user, "mait_profile", None)
        farmer, mobile_no = resolve_farmer(
            mait=mait,
            member_code=data["member_code"],
            non_member_id=data.get("non_member_id"),
        )
        if farmer is None or not mobile_no:
            return Response(
                {"detail": "No such farmer at your MPPs."}, status=status.HTTP_404_NOT_FOUND
            )
        # Same gate as the SMS send: the office is not asked to phone a code to a member who is
        # not yet eligible for one.
        blocked = code_block_reason(farmer)
        if blocked:
            return Response(
                {"detail": blocked, "code": "not-eligible"}, status=status.HTTP_409_CONFLICT
            )
        name = getattr(farmer, "member_name", "") or getattr(farmer, "name", "")
        request_farmer_code(
            requester=request.user,
            mobile_no=mobile_no,
            purpose=OTPLog.Purpose.FARMER_VERIFY,
            farmer_name=name,
            context=f"Checking her at {farmer.mpp.mpp_name}" if farmer.mpp_id else "",
            reason=data.get("reason", ""),
            request=request,
        )
        return Response(
            {
                "detail": "The office has been asked. They will call her on the number on her "
                "record and read her a code — type in what she tells you.",
                "mobile_no": mask_mobile(mobile_no),
                "expires_in_seconds": settings.SUPER_OTP_EXPIRY_SECONDS,
            }
        )


@extend_schema(tags=["master-data"])
class FarmerOTPVerifyView(APIView):
    """Check the code the farmer read out (SRS §6.5.1)."""

    permission_classes = [IsMait]
    throttle_scope = "otp_verify"

    @extend_schema(
        summary="Verify a farmer verification code",
        description=(
            "Expires after five minutes; three wrong attempts force a resend. Expired, "
            "wrong and out-of-attempts are distinct problem types, because each needs a "
            "different action from a Mait standing in a yard."
        ),
        request=FarmerOTPVerifySerializer,
        responses={200: dict},
    )
    def post(self, request):
        serializer = FarmerOTPVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        mait = getattr(request.user, "mait_profile", None)
        farmer, mobile_no = resolve_farmer(
            mait=mait,
            member_code=data["member_code"],
            non_member_id=data.get("non_member_id"),
        )
        if farmer is None or not mobile_no:
            return Response(
                {"detail": "No such farmer at your MPPs."}, status=status.HTTP_404_NOT_FOUND
            )

        # Raises OTPInvalid / OTPExpired / OTPAttemptsExceeded, each its own problem type.
        verify_otp(mobile_no=mobile_no, purpose=OTPLog.Purpose.FARMER_VERIFY, code=data["otp"])

        record_audit(
            action=AuditLog.Action.UPDATE,
            entity_type="member" if data["member_code"] else "non_member",
            entity_id=farmer.id,
            request=request,
            meta={"farmer_verified": True},
        )
        return Response({"verified": True, "mobile_no": mask_mobile(mobile_no)})


class SugamCompileView(APIView):
    """Compile a SUGAM demand against product rates and each member's milk money.

    Three sheets are uploaded per run — the product rate master, the member money sheet (the SAP
    MemberWise procurement report) and the SUGAM demand sheet(s). Nothing is persisted. The
    response is the compiled workbook, with a compact JSON summary (URL-encoded) in the
    ``X-Sugam-Summary`` header so the portal can render it without reading the file. A
    ``dry_run`` request returns the summary as JSON only, for an on-page preview before the
    download. Mirrors the SAP order generator's upload/stream shape.
    """

    permission_classes = [IsAdmin, in_section(PortalSection.SUGAM_COMPILE)]
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(
        summary="Compile a SUGAM demand and flag members over their milk money",
        request={"multipart/form-data": OpenApiTypes.OBJECT},
        responses={200: OpenApiTypes.BINARY},
    )
    def post(self, request):
        demand_files = request.FILES.getlist("demand_files") or request.FILES.getlist("demand_file")
        rate_file = request.FILES.get("rate_file")
        money_file = request.FILES.get("money_file")
        approved_only = str(request.data.get("approved_only", "1")) not in (
            "0",
            "false",
            "False",
            "",
        )
        dry_run = str(request.data.get("dry_run", "0")) not in ("0", "false", "False", "")

        if not demand_files:
            return Response(
                {"detail": "Please upload at least one SUGAM demand sheet."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not rate_file:
            return Response(
                {"detail": "Please upload the product rate master."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not money_file:
            return Response(
                {"detail": "Please upload the procurement sheet (from Sarthak)."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Member code -> SAP Vendor (KUNNR), so the compiled sheet can carry the vendor code the
        # office matches a SAP order against. Read from the member master already in the DB.
        vendor_by_code = dict(
            Member.objects.exclude(sap_vendor_code="").values_list("member_code", "sap_vendor_code")
        )

        try:
            xlsx_bytes, summary = sugam_compile.compile_demand(
                demand_files,
                rate_file,
                money_file,
                approved_only=approved_only,
                vendor_by_code=vendor_by_code,
            )
        except ValueError as exc:
            # A bad/renamed .xlsx, named for the operator (sugam_compile raises these).
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        record_audit(
            action=AuditLog.Action.UPLOAD,
            entity_type="sugam_compile",
            entity_id=0,
            request=request,
            meta={
                "members": summary.get("members", 0),
                "over_budget": summary.get("over_budget", 0),
                "total_deficit": summary.get("total_deficit", 0),
            },
        )

        if dry_run:
            return Response({"summary": summary})

        stamp = timezone.now().strftime("%Y%m%d_%H%M%S")
        response = HttpResponse(
            xlsx_bytes,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = f'attachment; filename="SUGAM_Compiled_{stamp}.xlsx"'
        response["Content-Length"] = str(len(xlsx_bytes))
        # The summary rides a header so the page renders it without parsing the workbook; both
        # custom headers are exposed for the no-Docker dev path where portal and API differ by port.
        import json as _json
        from urllib.parse import quote as _urlquote

        response["X-Sugam-Summary"] = _urlquote(_json.dumps(summary))
        response["Access-Control-Expose-Headers"] = (
            "Content-Length, Content-Disposition, X-Sugam-Summary"
        )
        return response


def _sap_summary_for_header(summary):
    """Compact, header-safe version of the SAP generation summary (long lists truncated)."""
    unmapped = [
        {"name": rec["name"], "code": rec["code"], "count": rec["count"]}
        for rec in list(summary.get("unmapped_products", {}).values())[:50]
    ]
    unknown = [
        {"member_code": mc, "count": c}
        for mc, c in list(summary.get("unknown_members", {}).items())[:50]
    ]
    return {
        "total_lines": summary.get("total_lines", 0),
        "written": summary.get("written", 0),
        "merged_duplicates": summary.get("merged_duplicates", 0),
        "skipped_status": summary.get("skipped_status", 0),
        "bad_qty": summary.get("bad_qty", 0),
        "member_count": summary.get("member_count", 0),
        "material_master_count": summary.get("material_master_count", 0),
        "per_category": summary.get("per_category", {}),
        "files": summary.get("files", []),
        "unmapped_products": unmapped,
        "unmapped_total": len(summary.get("unmapped_products", {})),
        "unknown_members": unknown,
        "unknown_total": len(summary.get("unknown_members", {})),
    }


def _latest_member_master_log():
    """The most recent completed Member-master upload that still has its original file."""
    return (
        DataUploadLog.objects.filter(
            upload_type=DataUploadLog.UploadType.MEMBER,
            status__in=[
                DataUploadLog.Status.COMPLETED,
                DataUploadLog.Status.COMPLETED_WITH_ERRORS,
            ],
        )
        .exclude(file="")
        .order_by("-created_at")
        .first()
    )


def _latest_member_master_file():
    """The stored member master as an in-memory, openpyxl-readable file (with a name), or None.

    Read into a BytesIO so the generator can seek it freely and the storage handle is not left
    open across the request.
    """
    import io as _io

    log = _latest_member_master_log()
    if not log or not log.file:
        return None
    try:
        log.file.open("rb")
        data = log.file.read()
    finally:
        log.file.close()
    buf = _io.BytesIO(data)
    buf.name = log.file_name or "member-master.xlsx"
    return buf


class SapMemberMasterView(APIView):
    """What member master the SAP Sale Generator will reuse if none is uploaded — the latest one
    imported on the SAP upload page. The page shows this so the office need not re-upload it."""

    permission_classes = [IsAdmin, in_section(PortalSection.SAP_SALE)]

    def get(self, request):
        log = _latest_member_master_log()
        if not log:
            return Response({"available": False})
        return Response(
            {
                "available": True,
                "file_name": log.file_name,
                "uploaded_at": log.created_at,
                "rows": getattr(log, "row_count", None),
            }
        )


class SapOrderGenerateView(APIView):
    """Build the SAP sales-order files from the SUGAM demand + member master.

    Ported from the shwetDhara project (main_app/sap_order.py): one or more demand sheets plus
    the member (vendor) master become up to three .xlsx files (Cattle Feed / Ghee / AI) in a ZIP,
    laid out from the admin-editable SapCategoryConfig / SapMaterialMapping. Nothing is persisted.
    The ZIP streams back with a compact JSON summary (URL-encoded) in ``X-Sap-Summary``; a
    ``dry_run`` request returns that summary as JSON only.
    """

    permission_classes = [IsAdmin, in_section(PortalSection.SAP_SALE)]
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(
        summary="Generate the SAP sales-order files from a SUGAM demand",
        request={"multipart/form-data": OpenApiTypes.OBJECT},
        responses={200: OpenApiTypes.BINARY},
    )
    def post(self, request):
        demand_files = (
            request.FILES.getlist("demand_files")
            or request.FILES.getlist("zone_files")
            or request.FILES.getlist("demand_file")
        )
        member_file = request.FILES.get("member_file")
        material_file = request.FILES.get("material_file")  # optional
        order_date = (request.data.get("order_date") or "").strip()
        approved_only = str(request.data.get("approved_only", "1")) not in (
            "0",
            "false",
            "False",
            "",
        )
        dry_run = str(request.data.get("dry_run", "0")) not in ("0", "false", "False", "")

        if not demand_files:
            return Response(
                {"detail": "Please upload at least one SUGAM demand sheet."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # No upload this run? Reuse the member master already uploaded on the SAP upload page —
        # its original file is kept, so the exact SAP Vendor / BMC-MCC columns are preserved. A
        # fresh upload (above) always wins over the stored one.
        if not member_file:
            member_file = _latest_member_master_file()
        if not member_file:
            return Response(
                {
                    "detail": "No member master found. Upload one here, or import it on the "
                    "SAP upload page first."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not order_date:
            return Response(
                {"detail": "Please choose the SAP order date."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            zip_bytes, summary = sap_order.generate(
                demand_files,
                member_file,
                material_file,
                approved_only=approved_only,
                order_date=order_date,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        compact = _sap_summary_for_header(summary)

        record_audit(
            action=AuditLog.Action.UPLOAD,
            entity_type="sap_order",
            entity_id=0,
            request=request,
            meta={"written": compact["written"], "total_lines": compact["total_lines"]},
        )

        if summary.get("written", 0) == 0:
            # Nothing to download — hand back the summary so the operator sees why.
            return Response(
                {"detail": "No rows were generated. Check the summary.", "summary": compact},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if dry_run:
            return Response({"summary": compact})

        import json as _json
        import re as _re
        from urllib.parse import quote as _urlquote

        safe_date = _re.sub(r"[^0-9A-Za-z._-]+", "_", order_date)
        response = HttpResponse(zip_bytes, content_type="application/zip")
        response["Content-Disposition"] = f'attachment; filename="SAP_Orders_{safe_date}.zip"'
        response["Content-Length"] = str(len(zip_bytes))
        response["X-Sap-Summary"] = _urlquote(_json.dumps(compact))
        response["Access-Control-Expose-Headers"] = (
            "Content-Length, Content-Disposition, X-Sap-Summary"
        )
        return response


class SapMappingViewSet(viewsets.ModelViewSet):
    """CRUD for the demand-product -> SAP-material mappings the SAP Sale Generator reads.

    Admin + SAP-upload section, like the generator itself. Seeded with the dairy's known links
    (one flagged for the admin to confirm — the Ghee pack); fully editable here.
    """

    permission_classes = [IsAdmin, in_section(PortalSection.SAP_MAPPINGS)]

    def get_queryset(self):
        from .models import SapMaterialMapping

        return SapMaterialMapping.objects.all().order_by("category", "indent_product_name")

    def get_serializer_class(self):
        from .serializers import SapMappingSerializer

        return SapMappingSerializer


class SapCategoryViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Read + edit the three SAP category files' constants and column layout. No create/delete —
    the three categories (Cattle Feed / Ghee / AI) are fixed; only their fields are editable."""

    permission_classes = [IsAdmin, in_section(PortalSection.SAP_MAPPINGS)]

    def get_queryset(self):
        from .models import SapCategoryConfig

        return SapCategoryConfig.objects.all().order_by("display_order", "category")

    def get_serializer_class(self):
        from .serializers import SapCategorySerializer

        return SapCategorySerializer
