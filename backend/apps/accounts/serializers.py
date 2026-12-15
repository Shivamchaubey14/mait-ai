"""Authentication serializers (SRS §9.1, §6.8)."""

from __future__ import annotations

from django.contrib.auth import authenticate
from rest_framework import serializers
from rest_framework_simplejwt.tokens import RefreshToken

from .models import Role, User, mobile_validator


class TokenPairSerializer(serializers.Serializer):
    """The JWT pair every successful login returns."""

    access = serializers.CharField(read_only=True)
    refresh = serializers.CharField(read_only=True)

    @staticmethod
    def for_user(user: User) -> dict[str, str]:
        refresh = RefreshToken.for_user(user)
        # Carried in the token so the mobile app can branch on role without a second
        # round trip at startup. Authorisation still re-checks server-side on every
        # request — this is a convenience, never the basis for a permission decision.
        refresh["role"] = user.role
        refresh["full_name"] = user.full_name
        return {"access": str(refresh.access_token), "refresh": str(refresh)}


class PasswordLoginSerializer(serializers.Serializer):
    """
    Username/password login for Admin accounts (SRS §9.1).

    Maits are excluded by design: they authenticate by mobile OTP and their accounts carry
    an unusable password. Allowing a password here would create a second, weaker way into a
    field account.
    """

    username = serializers.CharField()
    password = serializers.CharField(write_only=True, style={"input_type": "password"})

    def validate(self, attrs):
        user = authenticate(
            request=self.context.get("request"),
            username=attrs["username"],
            password=attrs["password"],
        )
        # One message for every failure mode. Distinguishing "no such user" from "wrong
        # password" hands an attacker a way to enumerate valid usernames.
        if user is None:
            raise serializers.ValidationError("Incorrect username or password.")
        if not user.is_active:
            raise serializers.ValidationError("This account has been deactivated.")
        if user.role == Role.MAIT:
            raise serializers.ValidationError(
                "Maits sign in with a mobile OTP. Use the app, or ask an administrator."
            )

        attrs["user"] = user
        return attrs


class OTPSendSerializer(serializers.Serializer):
    """Request a login OTP for a Mait (SRS §6.8.2)."""

    mobile_no = serializers.CharField(validators=[mobile_validator])


class SuperOTPRequestSerializer(serializers.Serializer):
    """Ask the office for a sign-in code. The reason is optional and shown to the office."""

    mobile_no = serializers.CharField(validators=[mobile_validator])
    reason = serializers.CharField(max_length=200, required=False, allow_blank=True)


class OTPVerifySerializer(serializers.Serializer):
    """Verify the login OTP and exchange it for tokens."""

    mobile_no = serializers.CharField(validators=[mobile_validator])
    otp = serializers.CharField(min_length=4, max_length=8)


class PasswordResetRequestSerializer(serializers.Serializer):
    """
    Ask for a password-reset OTP by username (SRS §6.8.1).

    Only the username is taken: the code is sent to the number already on the account, never
    to one the caller supplies, so a reset cannot be aimed at a phone the account holder does
    not hold. Whether the username exists is never revealed — see the view.
    """

    username = serializers.CharField(max_length=64)


class PasswordResetVerifySerializer(serializers.Serializer):
    """
    Verify the reset OTP and set a new password.

    ``min_length`` matches the account serializers (``admin_serializers.py``) so a password set
    here is held to the same bar as one an administrator would set.
    """

    username = serializers.CharField(max_length=64)
    otp = serializers.CharField(min_length=4, max_length=8)
    new_password = serializers.CharField(write_only=True, min_length=10)


class LogoutSerializer(serializers.Serializer):
    """Blacklist a refresh token so a stolen one cannot outlive the session (SRS §16)."""

    refresh = serializers.CharField()

    def validate_refresh(self, value: str) -> str:
        try:
            RefreshToken(value)
        except Exception as exc:  # any malformed token is simply invalid
            raise serializers.ValidationError("This refresh token is not valid.") from exc
        return value


class CurrentUserSerializer(serializers.ModelSerializer):
    """
    The authenticated user's profile (`GET /auth/me/`).

    For a Mait this also carries their assigned MPP codes, because it is the first call the
    app makes after login and the answer scopes everything the app will show (SRS §6.2.3).
    An Admin has no MPP scope, so the list is empty for them.
    """

    role_display = serializers.CharField(source="get_role_display", read_only=True)
    mait_id = serializers.SerializerMethodField()
    sahayak_vendor_code = serializers.SerializerMethodField()
    assigned_mpp_codes = serializers.SerializerMethodField()
    portal_sections = serializers.SerializerMethodField()
    app_sections = serializers.SerializerMethodField()
    zones = serializers.SerializerMethodField()
    store = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "full_name",
            "email",
            "mobile_no",
            "role",
            "role_display",
            "is_active",
            "last_login_at",
            "mait_id",
            "sahayak_vendor_code",
            "assigned_mpp_codes",
            "portal_sections",
            "app_sections",
            "zones",
            "store",
        ]
        read_only_fields = fields

    def get_app_sections(self, obj) -> list[str]:
        """The mobile-app sections switched on for this account (its tabs and screens)."""
        return obj.allowed_app_sections

    def get_portal_sections(self, obj) -> list[str]:
        """
        The portal sections this account may open, in sidebar order.

        What the admin portal draws its sidebar from, and empty for a Mait — the app has no
        sections. It is a convenience, never the control: every endpoint behind a section
        checks for itself, because a sidebar has no say over a URL typed into the bar.
        """
        return obj.allowed_sections

    def get_zones(self, obj) -> dict:
        """
        How much of the network this account sees, for the line that says so on screen.

        The portal draws a scope note under the page title on every screen it narrows. Sent
        with the profile rather than fetched per screen because it is the same answer for all
        of them, and a screen that had to ask separately is a screen that can forget to.
        """
        names = obj.zone_names
        return {"scoped": bool(names), "names": names}

    def get_store(self, obj) -> dict | None:
        """
        The store a keeper works, which is what the app decides its whole shell from.

        Null for every other account. A keeper and a Mait sign in on the same screen with the
        same OTP, and this is the field that sends one of them to a queue of indents to hand
        over rather than to a round of villages.
        """
        store = obj.store if obj.role == Role.STORE else None
        if store is None:
            return None
        return {"id": store.id, "code": store.code, "name": store.name}

    def _mait(self, obj):
        return getattr(obj, "mait_profile", None)

    def get_mait_id(self, obj) -> int | None:
        mait = self._mait(obj)
        return mait.id if mait else None

    def get_sahayak_vendor_code(self, obj) -> str | None:
        mait = self._mait(obj)
        return mait.sahayak_vendor_code if mait else None

    def get_assigned_mpp_codes(self, obj) -> list[str]:
        mait = self._mait(obj)
        if mait is not None:
            return list(mait.mpps.values_list("mpp_code", flat=True))
        return []
