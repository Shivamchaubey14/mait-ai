"""Serializers for AI service requests."""

from __future__ import annotations

from rest_framework import serializers

from apps.masterdata.models import Member

from .models import AIServiceRequest, PushDevice


class PushDeviceRegisterSerializer(serializers.Serializer):
    """Register (upsert) this handset's Expo push token for the signed-in user."""

    token = serializers.CharField(max_length=255)
    platform = serializers.ChoiceField(
        choices=PushDevice.Platform.choices,
        default=PushDevice.Platform.ANDROID,
        required=False,
    )

    def validate_token(self, value: str) -> str:
        value = (value or "").strip()
        if not value:
            raise serializers.ValidationError("A push token is required.")
        return value


class AIServiceRequestSerializer(serializers.ModelSerializer):
    """Read shape — what the desk and (phase 2) the Mait app see."""

    member_code = serializers.CharField(source="member.member_code", read_only=True)
    member_name = serializers.CharField(source="member.member_name", read_only=True)
    member_mobile = serializers.CharField(source="member.mobile_no", read_only=True)
    mpp_code = serializers.CharField(source="mpp.mpp_code", read_only=True)
    mpp_name = serializers.CharField(source="mpp.mpp_name", read_only=True)
    mait_name = serializers.CharField(source="mait.name", read_only=True, default=None)
    mait_code = serializers.CharField(
        source="mait.sahayak_vendor_code", read_only=True, default=None
    )
    mait_mobile = serializers.CharField(source="mait.mobile_no", read_only=True, default=None)
    reason_display = serializers.CharField(source="get_reason_display", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = AIServiceRequest
        fields = [
            "id",
            "member_code",
            "member_name",
            "member_mobile",
            "mpp_code",
            "mpp_name",
            "mait",
            "mait_name",
            "mait_code",
            "mait_mobile",
            "reason",
            "reason_display",
            "priority",
            "status",
            "status_display",
            "note",
            "caller_name",
            "caller_mobile",
            "source",
            "external_ref",
            "created_by_name",
            "ai_event",
            "acknowledged_at",
            "completed_at",
            "cancelled_reason",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class AIServiceRequestCreateSerializer(serializers.Serializer):
    """
    Write shape — the CRM desk raises a request by member code.

    MPP and Mait are not accepted from the caller: they are resolved from the member so a
    request can never name a Mait who does not actually cover her MPP.
    """

    member_code = serializers.CharField(max_length=20)
    reason = serializers.ChoiceField(
        choices=AIServiceRequest.Reason.choices, default=AIServiceRequest.Reason.HEAT
    )
    priority = serializers.ChoiceField(
        choices=AIServiceRequest.Priority.choices,
        default=AIServiceRequest.Priority.NORMAL,
    )
    note = serializers.CharField(required=False, allow_blank=True, default="")
    caller_name = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=150
    )
    caller_mobile = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=15
    )
    source = serializers.ChoiceField(
        choices=AIServiceRequest.Source.choices,
        default=AIServiceRequest.Source.CRM_TICKET,
    )
    external_ref = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=50
    )
    created_by_name = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=150
    )

    def validate_member_code(self, value):
        member = (
            Member.objects.select_related("mpp", "mpp__mait")
            .filter(member_code=value)
            .first()
        )
        if member is None:
            raise serializers.ValidationError("No member with that code.")
        self.context["member"] = member
        return value

    def create(self, validated_data):
        member = self.context["member"]
        mpp = member.mpp
        mait = getattr(mpp, "mait", None)
        return AIServiceRequest.objects.create(
            member=member,
            mpp=mpp,
            mait=mait,
            reason=validated_data["reason"],
            priority=validated_data["priority"],
            note=validated_data.get("note", ""),
            caller_name=validated_data.get("caller_name", ""),
            caller_mobile=validated_data.get("caller_mobile", ""),
            source=validated_data["source"],
            external_ref=validated_data.get("external_ref", ""),
            created_by_name=validated_data.get("created_by_name", ""),
        )


class AIServiceRequestStatusSerializer(serializers.Serializer):
    """Transition a request's status (acknowledge / cancel / complete)."""

    status = serializers.ChoiceField(choices=AIServiceRequest.Status.choices)
    cancelled_reason = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=255
    )
