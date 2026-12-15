"""Serializers for master data and the SAP upload pipeline (SRS §6.1, §9.2, §9.3)."""

from __future__ import annotations

from decimal import Decimal

from rest_framework import serializers

from apps.animals.serializers import MAX_PHOTO_BYTES, AnimalSerializer

from .identity import aadhaar_clash
from .models import MAX_ERRORS_STORED, MPP, DataUploadLog, Mait, Member, NonMember
from .procurement import ai_deducted_from_periods, decide_from_periods

# openpyxl only reads the OOXML format. Rejecting other types up front gives a clear error
# instead of an unhandled parser exception inside a Celery worker.
ALLOWED_CONTENT_TYPES = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/octet-stream",  # what some browsers send for .xlsx
)
MAX_UPLOAD_BYTES = 64 * 1024 * 1024  # Member.xlsx is ~28 MB; leave headroom for growth


class MasterUploadSerializer(serializers.Serializer):
    """Validates the uploaded workbook before anything is queued."""

    file = serializers.FileField(write_only=True)

    def validate_file(self, value):
        if not value.name.lower().endswith(".xlsx"):
            raise serializers.ValidationError(
                "Only .xlsx files are supported. Export from SAP as Excel 2007+ format."
            )
        if value.size > MAX_UPLOAD_BYTES:
            raise serializers.ValidationError(
                f"File is {value.size / 1024 / 1024:.1f} MB; the limit is "
                f"{MAX_UPLOAD_BYTES // 1024 // 1024} MB."
            )
        if value.size == 0:
            raise serializers.ValidationError("The file is empty.")
        return value


class DataUploadLogSerializer(serializers.ModelSerializer):
    """
    Upload status, polled by the admin UI while a large import runs (SRS §6.1.6).

    ``error_report`` is excluded here on purpose — it can hold thousands of rows, and the
    history list would become enormous. It has its own endpoint.
    """

    upload_type_display = serializers.CharField(source="get_upload_type_display", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    uploaded_by_name = serializers.CharField(source="uploaded_by.full_name", read_only=True)
    progress_percent = serializers.IntegerField(read_only=True)
    error_count = serializers.SerializerMethodField()

    class Meta:
        model = DataUploadLog
        fields = [
            "id",
            "upload_type",
            "upload_type_display",
            "file_name",
            "status",
            "status_display",
            "uploaded_by",
            "uploaded_by_name",
            "total_rows",
            "processed_rows",
            "success_rows",
            "skipped_rows",
            "kept_rows",
            "failed_rows",
            "progress_percent",
            "error_count",
            "started_at",
            "finished_at",
            "created_at",
        ]
        read_only_fields = fields

    def get_error_count(self, obj) -> int:
        """
        How many rows the report holds, without loading the report to find out.

        The history list defers `error_report` — see `MasterUploadViewSet.get_queryset` — so
        touching it here would fetch a megabyte of JSON per row, one query at a time. The
        length is derivable instead: one entry per rejected row up to the cap, and a whole-file
        failure stores a single explanation having rejected no rows at all.
        """
        if "error_report" not in obj.get_deferred_fields():
            return len(obj.error_report or [])
        if obj.status == DataUploadLog.Status.FAILED:
            return 1
        return min(obj.failed_rows, MAX_ERRORS_STORED)


class UploadErrorRowSerializer(serializers.Serializer):
    """One rejected row in the downloadable error report (SRS §6.1.4)."""

    row = serializers.IntegerField(allow_null=True)
    error = serializers.CharField()
    # The identifying cells as they were read, keyed by the labels the same response sends in
    # `columns`. Absent on reports written before this was captured, and on a whole-file
    # failure, which has no row to identify.
    fields = serializers.DictField(child=serializers.CharField(allow_blank=True), required=False)


class MaitSerializer(serializers.ModelSerializer):
    """
    Mait detail.

    PII is masked by default (SRS §16). The unmasked values are reachable only from the
    restricted, audit-logged admin endpoint — never from here.
    """

    aadhar_no = serializers.CharField(source="masked_aadhar", read_only=True)
    bank_account_no = serializers.CharField(source="masked_bank_account", read_only=True)
    has_login = serializers.SerializerMethodField()
    can_receive_otp = serializers.SerializerMethodField()

    class Meta:
        model = Mait
        fields = [
            "id",
            "sahayak_vendor_code",
            "name",
            "mobile_no",
            "aadhar_no",
            "bank_account_no",
            "ifsc_code",
            "is_active",
            "has_login",
            "can_receive_otp",
        ]
        read_only_fields = fields

    def get_has_login(self, obj) -> bool:
        return obj.user_id is not None

    def get_can_receive_otp(self, obj) -> bool:
        """
        Whether this Mait can actually log in.

        Surfaced explicitly because the SAP export leaves ~93% of Sahayak mobile numbers
        blank, and a Mait without one cannot receive the OTP that is their only way in
        (docs/DATA_FINDINGS.md §1).
        """
        return bool(obj.mobile_no)


class MPPListSerializer(serializers.ModelSerializer):
    mait_name = serializers.CharField(source="mait.name", read_only=True, default=None)
    mait_code = serializers.CharField(
        source="mait.sahayak_vendor_code", read_only=True, default=None
    )
    # An MPP whose Mait exists in SAP but has never been activated records nothing at all,
    # and looks identical to a working one unless the portal is told the difference.
    mait_activated = serializers.SerializerMethodField()
    member_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = MPP
        fields = [
            "id",
            "mpp_code",
            "mpp_name",
            # The plant is the dairy this collection point reports into, and unlike the geo
            # codes beside it, it has a name. It is what an admin narrows the directory by.
            "plant_code",
            "plant_name",
            "district_code",
            "tehsil_code",
            "village_code",
            "mobile_no",
            "is_active",
            "mait",
            "mait_name",
            "mait_code",
            "mait_activated",
            # The person who staffs this collection point, straight from the SAP master. Not
            # the Mait — a Sahayak takes the milk in at one MPP, a Mait covers many — but the
            # only contact an office has for an MPP nobody is assigned to yet.
            "sahayak_name",
            "sahayak_mobile_no",
            "member_count",
        ]
        read_only_fields = fields

    def get_mait_activated(self, obj) -> bool:
        mait = obj.mait
        return bool(mait and mait.user_id)


class MPPDetailSerializer(MPPListSerializer):
    mait = MaitSerializer(read_only=True)
    member_count = serializers.IntegerField(read_only=True)

    class Meta(MPPListSerializer.Meta):
        fields = [
            *MPPListSerializer.Meta.fields,
            "plant_code",
            "plant_name",
            "mpp_category",
            "state_code",
            "panchayat_code",
            "hamlet_code",
            "address_line",
            "start_date",
            "end_date",
            "member_count",
        ]
        read_only_fields = fields


class ProcurementFieldsMixin:
    """
    A member's milk procurement and the insemination-code eligibility it decides.

    Shared by the picker row (the pill) and the member detail (the milk panel), so both read
    eligibility the one way the backend defines it (``masterdata.procurement``). The threshold
    and whether the gate is live are computed once per request and handed in through the
    serializer context (``procurement_threshold`` / ``procurement_gated``), so a page of members
    costs no extra query for them. The latest period is read from the prefetched
    ``procurements`` (ordered newest-first), so there is no per-row query either.
    """

    def _latest_procurement(self, obj):
        rows = obj.procurements.all()  # prefetched, newest first (model Meta ordering)
        return rows[0] if rows else None

    def _eligibility(self, obj):
        # The whole prefetched list, so eligibility reads her latest open decadal cycle (possibly
        # uploaded in pieces) net of the AI already drawn against it — `decide_from_periods`.
        periods = list(obj.procurements.all())  # prefetched, newest first (model Meta ordering)
        ai_map = self.context.get("ai_deducted_map")
        ai_deducted = (
            ai_map.get(obj.id, Decimal("0"))
            if ai_map is not None
            else ai_deducted_from_periods(obj.id, periods)
        )
        return decide_from_periods(
            periods=periods,
            threshold=self.context.get("procurement_threshold", 0),
            gated=self.context.get("procurement_gated", False),
            ai_deducted=ai_deducted,
        )

    def get_procurement_eligible(self, obj) -> bool:
        return self._eligibility(obj).eligible

    def get_procurement_eligible_sexed(self, obj) -> bool:
        """Eligible for a **sex-sorted** insemination: the same open-cycle credit, measured
        against the sexed member rate (₹500) instead of the conventional bar. True while the gate
        is off, exactly like the conventional verdict."""
        from apps.payments.pricing import sex_sorted_member_rate

        decision = self._eligibility(obj)
        if not decision.gated:
            return True
        return decision.amount is not None and decision.amount >= sex_sorted_member_rate()

    def _viewer_is_admin(self) -> bool:
        """Only the office (a portal admin) is shown the milk figures; a Mait, the verdict alone."""
        request = self.context.get("request")
        user = getattr(request, "user", None)
        return bool(user and getattr(user, "is_admin", False))

    def get_procurement(self, obj):
        """
        Her insemination-code eligibility, and — for the office only — the milk behind it.

        A Mait is sent the **verdict alone**: whether the gate is live (``gated``) and whether
        she clears it (``eligible``), and nothing more. A member's milk — how much she poured,
        the bar, her latest period — is the dairy's private record; it is never put on a Mait's
        handset, so the figures are not merely hidden in the app but not sent from the server at
        all. The office reads them on the portal, where this block carries the full detail (the
        **same shape the AI-events row and the Super OTP panel read**).

        Returned for every member, even one with no milk on record: the front end reads ``gated``
        to decide whether to show anything, so a dairy that has uploaded no procurement still sees
        nothing new.
        """
        decision = self._eligibility(obj)
        block = {
            "eligible": decision.eligible,
            "gated": decision.gated,
        }
        # A Mait gets the verdict and stops there — the figures below are the office's.
        if not self._viewer_is_admin():
            return block
        latest = decision.latest
        block["threshold"] = str(decision.threshold)
        block["amount"] = str(decision.amount) if decision.amount is not None else None
        # The share EMI estimated for this cycle and recovered before the AI — so the screens
        # can show why ``amount`` is below the gross milk (``amount`` is the credit left after
        # it). Zero when she has no open cycle to estimate from.
        block["share"] = str(decision.share)
        if latest is not None:
            block["period"] = {
                # ISO strings, never raw `date` objects — see the matching note in
                # `ai_events.serializers`. The idempotency layer stores this `.data` as JSON
                # before DRF renders it, and a raw `date` there 500s the write; the mobile
                # contract is a string, so this is also simply correct.
                "from_date": latest.from_date.isoformat(),
                "to_date": latest.to_date.isoformat(),
                "qty": str(latest.qty),
                "avg_fat": str(latest.avg_fat),
                "avg_snf": str(latest.avg_snf),
                "amount": str(latest.amount),
                "no_of_pouring_days": latest.no_of_pouring_days,
                "no_of_pouring_shift": latest.no_of_pouring_shift,
            }
        return block


class MemberListSerializer(ProcurementFieldsMixin, serializers.ModelSerializer):
    """
    Trimmed for the mobile app's member picker (SRS §6.3 step 2).

    A Mait standing at an MPP needs a name, a code and a number to confirm identity — not 54
    columns over a rural connection.
    """

    mpp_code = serializers.CharField(source="mpp.mpp_code", read_only=True)
    mobile_updated_by_name = serializers.SerializerMethodField()
    # Masked, always — the portal's Members table shows the last four, never the number
    # (SRS §16). Sent to an Admin only: the Mait's picker has no use for it, and a field the
    # app does not need is personal data on a handset for no reason.
    aadhar_masked = serializers.CharField(source="masked_aadhar", read_only=True)
    # The picker-row pill: can she be sent an insemination code, and her latest milk detail.
    procurement_eligible = serializers.SerializerMethodField()
    procurement_eligible_sexed = serializers.SerializerMethodField()
    procurement = serializers.SerializerMethodField()

    class Meta:
        model = Member
        fields = [
            "id",
            "member_code",
            "sap_vendor_code",
            "member_name",
            "father_husband_name",
            "aadhar_masked",
            "mobile_no",
            # Where the number came from — `office` is protected from the SAP master.
            "mobile_source",
            "mobile_updated_at",
            "mobile_updated_by_name",
            "mpp_code",
            "activation_status",
            "procurement_eligible",
            "procurement_eligible_sexed",
            "procurement",
        ]
        read_only_fields = fields

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if not (user and getattr(user, "is_admin", False)):
            data.pop("aadhar_masked", None)
        return data

    def get_mobile_updated_by_name(self, obj) -> str:
        user = obj.mobile_updated_by
        return (user.full_name or user.username) if user else ""


class MemberDetailSerializer(ProcurementFieldsMixin, serializers.ModelSerializer):
    aadhar_no = serializers.CharField(source="masked_aadhar", read_only=True)
    mpp_code = serializers.CharField(source="mpp.mpp_code", read_only=True)
    mpp_name = serializers.CharField(source="mpp.mpp_name", read_only=True)
    can_receive_otp = serializers.SerializerMethodField()
    # Her milk for the latest period, and whether it clears the code-eligibility bar.
    procurement_eligible = serializers.SerializerMethodField()
    procurement_eligible_sexed = serializers.SerializerMethodField()
    procurement = serializers.SerializerMethodField()
    # Every cycle she has on record, newest first — what she poured, what she was paid and what
    # was recovered — so the office can read her pouring history, not only the latest window.
    procurement_history = serializers.SerializerMethodField()
    # Step 3 of the capture flow picks from these (SRS §6.3). Nested rather than a second
    # request because the Mait is standing in a yard with one bar of signal — two round trips
    # to show one screen is one too many.
    animals = AnimalSerializer(many=True, read_only=True)

    class Meta:
        model = Member
        fields = [
            "id",
            "member_code",
            "sap_vendor_code",
            "member_name",
            "father_husband_name",
            "gender",
            "age",
            "category",
            "education",
            "mobile_no",
            "aadhar_no",
            "cattle_holding",
            "bank_name",
            "ifsc_code",
            "folio_no",
            "activation_status",
            "activation_date",
            "mpp_code",
            "mpp_name",
            "can_receive_otp",
            "procurement_eligible",
            "procurement_eligible_sexed",
            "procurement",
            "procurement_history",
            "animals",
        ]
        read_only_fields = fields

    def get_procurement_history(self, obj):
        """
        Her milk procurement, cycle by cycle, newest first — the pouring history the office reads.

        Capped at the last two years of cycles so a long-standing member's detail stays a single
        quick response. Each row carries what she poured and, on a settled cycle (its final
        payment uploaded), what she was paid — ``amount - net_value`` is the recovery. The front
        end shows the deduction only where the cycle is ``is_final``; an open cycle has not been
        paid yet, so there is nothing to deduct from.

        The office only. Like the milk figures on ``procurement``, a member's pouring history is
        the dairy's private record and is never sent to a Mait's handset — a Mait who opens a
        member on the field app gets an empty history, not her cycle-by-cycle milk.
        """
        if not self._viewer_is_admin():
            return []
        rows = obj.procurements.order_by("-to_date", "-from_date")[:24]
        return [
            {
                "from_date": row.from_date.isoformat(),
                "to_date": row.to_date.isoformat(),
                "qty": str(row.qty),
                "amount": str(row.amount),
                "net_value": str(row.net_value),
                "avg_fat": str(row.avg_fat),
                "avg_snf": str(row.avg_snf),
                "no_of_pouring_days": row.no_of_pouring_days,
                "is_final": row.is_final,
            }
            for row in rows
        ]

    def get_can_receive_otp(self, obj) -> bool:
        """
        Whether a payment can be authorised for this member (SRS §6.5).

        1.5% of members have an unusable number. The app checks this before starting the
        flow, rather than stranding the Mait at the payment step with a completed
        insemination and no way to close the event (docs/DATA_FINDINGS.md §2).
        """
        return bool(obj.mobile_no)


class FarmerIdentityCheckSerializer(serializers.Serializer):
    """
    What the registration form asks while the Mait is still typing.

    One of the two, not both: the form asks about the mobile number as it is entered and about
    the Aadhaar as the twelfth digit lands, and they are two different questions with two
    different consequences.
    """

    aadhar_no = serializers.CharField(required=False, allow_blank=True, max_length=20)
    mobile_no = serializers.CharField(required=False, allow_blank=True, max_length=15)

    def validate(self, attrs):
        if not (attrs.get("aadhar_no") or attrs.get("mobile_no")):
            raise serializers.ValidationError("Supply an aadhar_no or a mobile_no to check.")
        return attrs


class FarmerRosterRowSerializer(serializers.Serializer):
    """
    One farmer, as thin as the offline duplicate check can be made.

    A name, a number and which of the two she is — and nothing else. This is downloaded and
    kept on the handset so the registration form can warn about a number already on file with
    no signal, so every extra column would be one more thing sitting in a village on a phone
    that gets shared and lost.

    **No Aadhaar, and there never can be.** The Aadhaar match is the check that actually
    decides, and it stays on the server permanently: twelve digits is small enough that anyone
    holding the app could try all of them against a downloaded set, whatever it was hashed
    with (see `identity.py`). What travels here is a mobile number the app is already given
    unmasked, because a Mait has to be able to ring a farmer.
    """

    name = serializers.CharField()
    mobile_no = serializers.CharField()
    #: `member` or `non_member` — the Mait's next move differs, so the app has to know which.
    kind = serializers.CharField()


class NonMemberSerializer(serializers.ModelSerializer):
    """Quick-capture registration by a Mait in the field (SRS §6.3 step 2)."""

    # Written once, read back masked (SRS §16), the same treatment members and Maits get. The
    # write field is separate from the read one so the number can never travel back to a
    # handset that has already stored it — a phone in a field is the last place it belongs.
    aadhar_no = serializers.CharField(write_only=True, max_length=20)
    masked_aadhar = serializers.CharField(read_only=True)
    # Optional on the wire — the back office registers non-members too and has no handset to
    # mint one — and always sent by the app. It is what makes a retry after a dropped response
    # a no-op rather than a second farmer who can be charged again (ADR 0003).
    client_uuid = serializers.UUIDField(required=False, allow_null=True)

    # She agreed, and the agreement is the record — not the disabled button on the handset
    # that made her agree before the Mait could tap Save (SRS §7 Compliance). The app has
    # always collected this tick and always dropped it, so `consent_captured_at` was null on
    # every non-member ever registered. Timed server-side, because a device clock is not
    # evidence of when anything happened.
    consent = serializers.BooleanField(write_only=True, required=False, default=False)

    # Whether each face of the card is on file — not where it is. The images are identity
    # documents, and a URL to one has no business sitting in a handset's response cache. The
    # app needs to know the step is done; that is all this says.
    aadhar_front_captured = serializers.SerializerMethodField()
    aadhar_back_captured = serializers.SerializerMethodField()

    # Her herd, and what it gives. Recorded, never enforced — see the note on the model.
    #
    # Capped rather than left open, because the only thing standing between this and a wild
    # figure is somebody's thumb on a handset in a yard: a stray digit turns eight litres into
    # eighty and, once it is averaged across a district, into a number an operator has no way
    # of unpicking. The ceilings are far above any smallholder and low enough to catch a slip.
    cattle_cows = serializers.IntegerField(required=False, min_value=0, max_value=500)
    cattle_buffaloes = serializers.IntegerField(required=False, min_value=0, max_value=500)
    daily_yield_litres = serializers.DecimalField(
        required=False, max_digits=6, decimal_places=2, min_value=0, max_value=9999
    )
    cattle_total = serializers.IntegerField(read_only=True)

    class Meta:
        model = NonMember
        fields = [
            "id",
            "name",
            "father_husband_name",
            "relation",
            "mobile_no",
            "address",
            "aadhar_no",
            "masked_aadhar",
            "client_uuid",
            "aadhar_front_captured",
            "aadhar_back_captured",
            "consent",
            "cattle_cows",
            "cattle_buffaloes",
            "cattle_total",
            "daily_yield_litres",
            "mpp",
            "created_by_mait",
            "consent_captured_at",
            "created_at",
        ]
        read_only_fields = ["id", "created_by_mait", "consent_captured_at", "created_at"]
        # DRF builds a UniqueTogetherValidator from the model's uniqueness constraint, and it
        # runs before `validate()` — so it, not the message below, is what a Mait used to get:
        # "The fields mobile_no, mpp must make a unique set", filed under `non_field_errors`,
        # which no screen renders. Dropped in favour of a sentence keyed to the field that
        # caused it. The database constraint is untouched and is still the actual guarantee.
        validators: list = []

    def get_aadhar_front_captured(self, obj) -> bool:
        return bool(obj.aadhar_front_url)

    def get_aadhar_back_captured(self, obj) -> bool:
        return bool(obj.aadhar_back_url)

    def validate_aadhar_no(self, value: str) -> str:
        """
        Twelve digits, and belonging to nobody already on file — member or non-member.

        The rule itself lives in `identity.aadhaar_clash`, because the app now asks it twice:
        once while the Mait is still typing the number, and again here when the form is
        submitted. Two implementations would be worse than one inline check fewer — a form
        that says the number is free and a create that then refuses it is a Mait who stops
        believing either.

        This remains the authority. The inline check is a courtesy that happens before the
        farmer is asked for money; this is what actually decides.
        """
        digits = "".join(c for c in value if c.isdigit())
        if len(digits) != 12:
            raise serializers.ValidationError("Aadhaar is 12 digits.")

        clash = aadhaar_clash(digits, exclude_non_member=self.instance)
        if clash is not None:
            raise serializers.ValidationError(clash.detail)

        return digits

    def validate_mobile_no(self, value: str) -> str:
        """
        A non-member's number is not optional.

        Unlike members, whose numbers come from SAP, this is captured live — and it is the
        only channel for the payment OTP, so accepting a blank would create a record that
        can never complete an AI event.
        """
        digits = "".join(c for c in value if c.isdigit())
        if len(digits) != 10 or digits[0] not in "6789":
            raise serializers.ValidationError("Enter a valid 10-digit Indian mobile number.")
        return digits

    def validate(self, attrs):
        """
        The MPP must be one of this Mait's, and the farmer must not already be at it.

        Both refusals used to arrive as ``non_field_errors`` or not at all, and the app had no
        box for that key — so a Mait registering a woman who was already on file tapped Save
        and watched nothing happen. The message is now keyed to ``mobile_no``, which is the
        field they would have to change, and it names her, because the right next action is to
        go back and pick the record that already exists rather than invent a second one.
        """
        mpp = attrs.get("mpp") or getattr(self.instance, "mpp", None)
        mobile_no = attrs.get("mobile_no") or getattr(self.instance, "mobile_no", "")

        # SRS §16 — a Mait may only register at their own MPPs. The app can only offer them
        # their own, because /mpp/ is scoped, but the endpoint took whatever id it was handed.
        mait = self.context.get("mait")
        if mait is not None and mpp is not None and mpp.mait_id != mait.id:
            raise serializers.ValidationError({"mpp": "This is not one of your MPPs."})

        if mpp is not None and mobile_no:
            existing = NonMember.objects.filter(mobile_no=mobile_no, mpp=mpp)
            if self.instance is not None:
                existing = existing.exclude(pk=self.instance.pk)
            already = existing.first()
            if already is not None:
                raise serializers.ValidationError(
                    {
                        "mobile_no": (
                            f"{already.name} is already registered at this MPP on this "
                            "number. Go back and pick her from the list instead of "
                            "registering her again."
                        )
                    }
                )

        return attrs


class AdminNonMemberListSerializer(serializers.ModelSerializer):
    """
    The back office's view of the farmers Maits registered in the field (W10b).

    A different shape from the app's, because a different question is being asked. A Mait
    already knows who they just registered; an admin is looking at rows they have never seen,
    entered by somebody else, on a form that ends with cash changing hands. So the columns are
    the ones that make a row auditable without opening it: who she is, who registered her, and
    whether the two things that keep the path honest — her card and her consent — are on file.
    """

    relation_display = serializers.CharField(source="get_relation_display", read_only=True)
    mpp_code = serializers.CharField(source="mpp.mpp_code", read_only=True, default="")
    mpp_name = serializers.CharField(source="mpp.mpp_name", read_only=True, default="")
    registered_by = serializers.CharField(source="created_by_mait.name", read_only=True, default="")
    registered_by_code = serializers.CharField(
        source="created_by_mait.sahayak_vendor_code", read_only=True, default=""
    )
    masked_aadhar = serializers.CharField(read_only=True)
    aadhar_front_captured = serializers.SerializerMethodField()
    aadhar_back_captured = serializers.SerializerMethodField()
    animal_count = serializers.IntegerField(read_only=True, default=0)
    ai_event_count = serializers.IntegerField(read_only=True, default=0)
    # What she reported keeping, as against `animal_count` — the animals actually on file
    # because one of them has been served. The two are different questions and the gap between
    # them is the useful part: a farmer with nine cattle and one registered animal is eight
    # inseminations nobody has asked her about.
    cattle_total = serializers.IntegerField(read_only=True)

    class Meta:
        model = NonMember
        fields = [
            "id",
            "name",
            "father_husband_name",
            "relation",
            "relation_display",
            "mobile_no",
            "address",
            "masked_aadhar",
            "aadhar_front_captured",
            "aadhar_back_captured",
            "mpp",
            "mpp_code",
            "mpp_name",
            "registered_by",
            "registered_by_code",
            "animal_count",
            "ai_event_count",
            "cattle_cows",
            "cattle_buffaloes",
            "cattle_total",
            "daily_yield_litres",
            "consent_captured_at",
            "created_at",
        ]
        read_only_fields = fields

    def get_aadhar_front_captured(self, obj) -> bool:
        return bool(obj.aadhar_front_url)

    def get_aadhar_back_captured(self, obj) -> bool:
        return bool(obj.aadhar_back_url)


class NonMemberPaymentSerializer(serializers.Serializer):
    """
    What she paid, and — where she paid online — what proves it.

    A non-member pays her Mait directly, which is the whole reason this path is watched: there
    is no milk payment to reconcile against and no SAP record of the transaction. For cash the
    farmer's own authorisation code is the only evidence there is. For an online payment there
    is more, and it is the evidence somebody actually checks: the UTR reconciles against a bank
    statement, and the screenshot is what says the reference was not simply typed in.

    Both travel together or neither is worth much — a reference with no screenshot is a number
    a Mait could have invented, and a screenshot with no reference cannot be looked up.
    """

    ai_event = serializers.IntegerField(source="ai_event_id", read_only=True)
    amount = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    mode = serializers.CharField(read_only=True)
    mode_display = serializers.CharField(source="get_mode_display", read_only=True)
    status = serializers.CharField(read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    is_verified = serializers.BooleanField(read_only=True)
    utr_number = serializers.CharField(read_only=True)
    #: Readable here and nowhere else, for the same reason the card images are — the handset
    #: is told a boolean. See the note on the detail view about the read being audit-logged.
    payment_screenshot_url = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)


class AdminNonMemberDetailSerializer(AdminNonMemberListSerializer):
    """
    One farmer, with everything the back office would open her record to settle.

    **This is the only place the card images are readable**, and the only place they should be.
    A Mait's own app is told a boolean, because a link to somebody's Aadhaar has no business in
    a handset's cache; an admin verifying that the number typed matches the card has to see the
    card, and that is what the whole image is for. The view records the read against the
    operator's account, the same promise the Members screen already makes about unmasking.
    """

    aadhar_front_url = serializers.CharField(read_only=True)
    aadhar_back_url = serializers.CharField(read_only=True)
    animals = AnimalSerializer(many=True, read_only=True)
    payments = serializers.SerializerMethodField()

    class Meta(AdminNonMemberListSerializer.Meta):
        fields = [
            *AdminNonMemberListSerializer.Meta.fields,
            "aadhar_front_url",
            "aadhar_back_url",
            "animals",
            "payments",
        ]
        read_only_fields = fields

    def get_payments(self, obj) -> list:
        """
        Every payment she has made, newest first.

        Read through the AI events rather than stored against her, because a payment belongs to
        one insemination — the amount, the mode and the proof are facts about that visit, not
        about the farmer.
        """
        from apps.payments.models import Payment

        payments = (
            Payment.objects.filter(ai_event__non_member=obj)
            .select_related("ai_event")
            .order_by("-created_at")
        )
        return NonMemberPaymentSerializer(payments, many=True).data


class NonMemberPickerSerializer(serializers.ModelSerializer):
    """
    One row in the list a Mait picks from before a capture (SRS §6.3 step 2, C4b).

    Deliberately not the registration shape. That one is a form being filled in; this is a
    roster being read in a yard, and the question it has to answer is "which of these is the
    woman in front of me". A name does not answer it — the same names repeat in a village —
    so the row carries the household and whose name that is, her number, and the two facts
    that identify her by her animals: how many are on her record and when she was last served.

    No Aadhaar, masked or otherwise. It is what proves she is not already a member, and that
    check happens at registration; a picker does not need it, and a screen full of them is a
    screen full of identity numbers being held up in a public place.
    """

    relation_display = serializers.CharField(source="get_relation_display", read_only=True)
    animal_count = serializers.IntegerField(read_only=True, default=0)
    ai_event_count = serializers.IntegerField(read_only=True, default=0)
    # Annotated: `Max` over her events, so a farmer who has never been served comes back null
    # rather than absent.
    last_ai_at = serializers.DateTimeField(read_only=True, allow_null=True, default=None)

    class Meta:
        model = NonMember
        fields = [
            "id",
            "name",
            "father_husband_name",
            "relation",
            "relation_display",
            "mobile_no",
            "animal_count",
            "ai_event_count",
            "last_ai_at",
            "created_at",
        ]
        read_only_fields = fields


class NonMemberAadhaarSerializer(serializers.Serializer):
    """
    Both faces of her Aadhaar card, photographed at registration.

    Sent after the record exists rather than as part of creating it, the same way an animal's
    portrait and a proof photo are. A registration that has already succeeded must not be
    undone by a village connection dropping a JPEG — the flow is standing on her id by then,
    and losing it costs the Mait the whole form again with the farmer waiting.

    Either face may be sent alone, so a retry only re-sends what failed, but at least one must
    be present: an empty request is a Mait who thinks they have uploaded something.
    """

    front = serializers.ImageField(required=False)
    back = serializers.ImageField(required=False)

    def validate(self, attrs):
        if not attrs.get("front") and not attrs.get("back"):
            raise serializers.ValidationError("Send the front of the card, the back, or both.")
        return attrs

    def _check_size(self, value):
        if value.size > MAX_PHOTO_BYTES:
            raise serializers.ValidationError(
                f"That image is {value.size // 1024 // 1024} MB. "
                f"Keep it under {MAX_PHOTO_BYTES // 1024 // 1024} MB."
            )
        return value

    def validate_front(self, value):
        return self._check_size(value)

    def validate_back(self, value):
        return self._check_size(value)


class NonMemberDetailSerializer(NonMemberSerializer):
    """
    A non-member with the animals already registered to them (SRS §6.3 step 3).

    Non-members are captured on the spot, so the first visit finds nothing here. The second
    one does, and a Mait who has to re-register the same buffalo every visit will stop
    trusting the list.
    """

    animals = AnimalSerializer(many=True, read_only=True)

    class Meta(NonMemberSerializer.Meta):
        fields = [*NonMemberSerializer.Meta.fields, "animals"]


# --------------------------------------------------------------------------
# SAP Sale (Order) Generator config — admin-editable mappings
# --------------------------------------------------------------------------
class SapCategorySerializer(serializers.ModelSerializer):
    """One SAP output file's header constants + material-code columns. The category key itself
    is fixed (the three seeded files), so only the constants and the column list are editable."""

    category_display = serializers.CharField(source="get_category_display", read_only=True)
    columns = serializers.SerializerMethodField()

    class Meta:
        from .models import SapCategoryConfig

        model = SapCategoryConfig
        fields = [
            "id", "category", "category_display", "order_type", "vkorg", "vtweg", "spart",
            "sheet_name", "filename", "material_columns", "columns", "is_active",
        ]
        read_only_fields = ["id", "category", "category_display", "columns"]

    def get_columns(self, obj) -> list:
        return obj.column_codes()


class SapMappingSerializer(serializers.ModelSerializer):
    """One demand-product -> SAP-material link. `indent_product_name` is unique (DRF enforces it
    with a friendly message), and the category must be one of the three configured ones."""

    class Meta:
        from .models import SapMaterialMapping

        model = SapMaterialMapping
        fields = [
            "id", "category", "indent_product_name", "indent_product_code",
            "sap_material_code", "sap_material_desc", "is_active", "notes",
        ]

    def validate_category(self, value):
        from .models import SapCategoryConfig

        if value not in dict(SapCategoryConfig.CATEGORY_CHOICES):
            raise serializers.ValidationError("Not one of the configured SAP categories.")
        return value
