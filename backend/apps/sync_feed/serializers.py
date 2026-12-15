"""
Flat, read-only serializers for the master-data sync feed.

These exist so a downstream system (the KSTS ticket system) can mirror MAIT AI's master
data without being limited by the member/MPP serializers the mobile app uses — in
particular the full geo codes, which the app has no use for and does not receive. No PII
(Aadhaar, bank) is exposed here: the mirror only needs identity, location codes and the
MPP → Mait mapping.
"""

from __future__ import annotations

from rest_framework import serializers

from apps.masterdata.models import Mait, Member, MPP


class MaitFeedSerializer(serializers.ModelSerializer):
    is_activated = serializers.SerializerMethodField()

    class Meta:
        model = Mait
        fields = [
            "id",
            "sahayak_vendor_code",
            "name",
            "mobile_no",
            "mobile_no_alt",
            "is_active",
            "is_activated",
            "updated_at",
        ]

    def get_is_activated(self, obj) -> bool:
        return bool(obj.user_id)


class MppFeedSerializer(serializers.ModelSerializer):
    mait_code = serializers.CharField(
        source="mait.sahayak_vendor_code", read_only=True, default=""
    )
    mait_name = serializers.CharField(source="mait.name", read_only=True, default="")

    class Meta:
        model = MPP
        fields = [
            "id",
            "mpp_code",
            "mpp_name",
            "mpp_category",
            "plant_code",
            "plant_name",
            "state_code",
            "district_code",
            "tehsil_code",
            "panchayat_code",
            "village_code",
            "hamlet_code",
            "mobile_no",
            "address_line",
            "sahayak_vendor_code",
            "sahayak_name",
            "sahayak_mobile_no",
            "mait_id",
            "mait_code",
            "mait_name",
            "is_active",
            "updated_at",
        ]


class MemberFeedSerializer(serializers.ModelSerializer):
    mpp_code = serializers.CharField(source="mpp.mpp_code", read_only=True, default="")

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
            "mobile_no",
            "mpp_id",
            "mpp_code",
            "cattle_holding",
            "activation_status",
            "updated_at",
        ]
