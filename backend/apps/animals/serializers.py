"""Animal and breed serializers (SRS §6.3 step 3, §9.4)."""

from __future__ import annotations

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.masterdata.models import Member, NonMember

from .models import Animal, AnimalType, BreedConfig

# The same ceiling a proof photo has. A handset camera writes two to four megabytes; anything
# far past that is a phone misconfigured, not a picture of a cow.
MAX_PHOTO_BYTES = 8 * 1024 * 1024


class BreedConfigSerializer(serializers.ModelSerializer):
    """
    One breed option for the picker.

    Carries the Hindi label alongside the English so the app never has to hold a second
    mapping of its own — the list a Mait sees comes entirely from here.
    """

    class Meta:
        model = BreedConfig
        fields = [
            "code",
            "name",
            "name_hi",
            "animal_type",
            "rate",
            "non_member_rate",
            "display_order",
            "is_sex_sorted",
        ]
        read_only_fields = fields


class BreedConfigWriteSerializer(serializers.ModelSerializer):
    """
    The admin's edit shape for the semen list (SRS §6.3 step 3, §6.6.1).

    ``code`` and ``animal_type`` are set once together: they are the pair every straw, indent
    and stock row keys on, and changing either would orphan the lot. Everything a Mait reads
    — both labels, the rate, the ordering — stays editable.
    """

    class Meta:
        model = BreedConfig
        fields = [
            "id",
            "code",
            "name",
            "name_hi",
            "animal_type",
            "rate",
            "non_member_rate",
            "display_order",
            "is_active",
            "is_sex_sorted",
        ]

    def validate(self, attrs):
        code = (attrs.get("code") or "").strip().upper()
        if self.instance is None:
            if not code:
                raise serializers.ValidationError({"code": "A code is required."})
            # Globally unique, not per animal type: straws, indents and stock all key on the
            # bare code and never record the animal type, so a cow breed and a buffalo breed
            # sharing one code pools their stock and makes every lookup ambiguous. See the
            # ``uniq_breed_code`` constraint and migration 0009.
            if BreedConfig.objects.filter(code=code).exists():
                raise serializers.ValidationError(
                    {"code": "This code is already used by another breed. Codes must be unique."}
                )
            attrs["code"] = code
        return attrs

    def update(self, instance, validated_data):
        # Ignored rather than rejected: the portal sends the whole object back, and an
        # unchanged key in the payload is not an attempt to re-key the breed.
        validated_data.pop("code", None)
        validated_data.pop("animal_type", None)
        return super().update(instance, validated_data)


class AnimalSerializer(serializers.ModelSerializer):
    """Read shape for an animal."""

    animal_type_display = serializers.CharField(source="get_animal_type_display", read_only=True)
    owner_name = serializers.SerializerMethodField()
    # Both are annotations (apps.animals.queries), not columns. The defaults cover the one
    # caller that has neither: the freshly created animal echoed back from POST /animals/,
    # which by definition has no history yet.
    ai_event_count = serializers.IntegerField(read_only=True, default=0)
    last_ai_at = serializers.DateTimeField(read_only=True, default=None)
    # Whether she may be served today (`ai_events.rules`): one semen, then 21 days, and never
    # while pregnant. Sent with every animal so the phone can say so before a straw is drawn —
    # offline too, from the copy in its pack.
    next_ai_block = serializers.SerializerMethodField()
    next_ai_on = serializers.SerializerMethodField()

    class Meta:
        model = Animal
        fields = [
            "id",
            "owner_type",
            "member",
            "non_member",
            "owner_name",
            "animal_type",
            "animal_type_display",
            "breed",
            "ear_tag_no",
            "photo_url",
            "ai_event_count",
            "last_ai_at",
            "next_ai_block",
            "next_ai_on",
            "created_at",
        ]
        read_only_fields = fields

    def _next(self, obj):
        from apps.ai_events.rules import next_service

        return next_service(
            last_served_at=getattr(obj, "last_served_at", None),
            open_count=getattr(obj, "open_ai_count", 0) or 0,
            pregnant_until=getattr(obj, "pregnant_until", None),
        )

    def get_next_ai_block(self, obj) -> str:
        """'' when she may be served today; else `open`, `too_soon` or `pregnant`."""
        return self._next(obj).block

    @extend_schema_field(serializers.DateField(allow_null=True))
    def get_next_ai_on(self, obj):
        """The first day she may be served, where something holds her back until then."""
        return self._next(obj).from_day

    def get_owner_name(self, obj) -> str:
        owner = obj.owner
        return getattr(owner, "member_name", None) or getattr(owner, "name", "")


class AnimalCreateSerializer(serializers.Serializer):
    """
    Register an animal against a member or a non-member (SRS §6.3 step 3).

    Ownership is a nullable pair rather than a generic relation, so exactly one of the two
    must be supplied — enforced here for a readable error and again by a database constraint
    so no code path can create an orphan.
    """

    member_code = serializers.CharField(required=False, allow_blank=True)
    non_member_id = serializers.IntegerField(required=False, allow_null=True)
    # Optional, unlike the AI event's: the portal registers animals too, and it has no handset
    # to mint one. Sent by the app on every registration, and it is what makes a retry after a
    # dropped response a no-op rather than a second identical cow (ADR 0003).
    client_uuid = serializers.UUIDField(required=False, allow_null=True)
    animal_type = serializers.ChoiceField(choices=AnimalType.choices)
    # Optional: step 4 of the capture flow registers the animal in front of the Mait from what
    # they can see — cow or buffalo, and the tag if she carries one. Her breed is a judgement
    # they often cannot make, and asking anyway would fill the column with guesses. The breed
    # asked for later in the flow is the straw's, which is a different fact about a different
    # thing.
    breed = serializers.CharField(max_length=30, required=False, allow_blank=True)
    ear_tag_no = serializers.CharField(
        max_length=20, required=False, allow_blank=True, allow_null=True
    )

    def validate(self, attrs):
        member_code = (attrs.get("member_code") or "").strip()
        non_member_id = attrs.get("non_member_id")

        if bool(member_code) == bool(non_member_id):
            raise serializers.ValidationError("Supply exactly one of member_code or non_member_id.")

        mait = self.context["mait"]

        if member_code:
            member = Member.objects.filter(member_code=member_code).select_related("mpp").first()
            if member is None:
                raise serializers.ValidationError({"member_code": "No such member."})
            # SRS §16 — a Mait may only act at their own MPPs. Checked here as well as in
            # the queryset because this endpoint takes a code rather than filtering a list.
            if member.mpp.mait_id != mait.id:
                raise serializers.ValidationError(
                    {"member_code": "This member is not at one of your MPPs."}
                )
            attrs["owner"] = member
            attrs["owner_type"] = Animal.OwnerType.MEMBER
        else:
            non_member = NonMember.objects.filter(pk=non_member_id).select_related("mpp").first()
            if non_member is None:
                raise serializers.ValidationError({"non_member_id": "No such non-member."})
            if non_member.mpp.mait_id != mait.id:
                raise serializers.ValidationError(
                    {"non_member_id": "This non-member is not at one of your MPPs."}
                )
            attrs["owner"] = non_member
            attrs["owner_type"] = Animal.OwnerType.NON_MEMBER

        return attrs

    def validate_breed(self, value: str) -> str:
        """
        Blank, or one the admin has configured.

        Free text here would make the dashboard's breed breakdown meaningless within a
        month — "Gir", "gir" and "GIR" would all be different breeds. Blank is not free text:
        it is the honest record of a breed nobody established.
        """
        code = (value or "").strip().upper()
        if not code:
            return ""
        if not BreedConfig.objects.filter(code__iexact=code, is_active=True).exists():
            raise serializers.ValidationError("Unknown breed. Use a code from /config/breeds/.")
        return code

    def validate_ear_tag_no(self, value):
        """
        Optional, but unique across the platform when present (SRS §6.3 step 3).

        Checked here for a message that names the clash; the database constraint is what
        actually guarantees it.
        """
        tag = (value or "").strip()
        if not tag:
            return None
        clash = Animal.objects.filter(ear_tag_no=tag).first()
        if clash is not None:
            raise serializers.ValidationError(
                f"Ear tag {tag} is already registered to another animal."
            )
        return tag

    def create(self, validated_data):
        owner = validated_data["owner"]
        owner_type = validated_data["owner_type"]
        return Animal.objects.create(
            owner_type=owner_type,
            member=owner if owner_type == Animal.OwnerType.MEMBER else None,
            non_member=owner if owner_type == Animal.OwnerType.NON_MEMBER else None,
            animal_type=validated_data["animal_type"],
            breed=validated_data.get("breed", ""),
            ear_tag_no=validated_data.get("ear_tag_no"),
            # Stored so a retry after a lost response is recognised as one. Null from the
            # portal, which has no handset to mint a key and no queue to retry from.
            client_uuid=validated_data.get("client_uuid"),
        )


class AnimalPhotoSerializer(serializers.Serializer):
    """
    Her portrait, taken at registration.

    No GPS and no timestamp, unlike a proof photo: this is not evidence of anything that
    happened, it is how a Mait recognises the animal on the next visit. Most animals in this
    data carry no ear tag, and "the black one at the back" is not a record.
    """

    photo = serializers.ImageField()

    def validate_photo(self, value):
        if value.size > MAX_PHOTO_BYTES:
            raise serializers.ValidationError(
                f"The photo is {value.size // 1024 // 1024} MB. "
                f"Keep it under {MAX_PHOTO_BYTES // 1024 // 1024} MB."
            )
        return value


class AnimalUpdateSerializer(serializers.Serializer):
    """Correct a breed or add an ear tag later (SRS §9.4)."""

    breed = serializers.CharField(max_length=30, required=False)
    ear_tag_no = serializers.CharField(
        max_length=20, required=False, allow_blank=True, allow_null=True
    )

    validate_breed = AnimalCreateSerializer.validate_breed

    def validate_ear_tag_no(self, value):
        tag = (value or "").strip()
        if not tag:
            return None
        clash = Animal.objects.filter(ear_tag_no=tag).exclude(pk=self.instance.pk).first()
        if clash is not None:
            raise serializers.ValidationError(
                f"Ear tag {tag} is already registered to another animal."
            )
        return tag

    def update(self, instance, validated_data):
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save()
        return instance
