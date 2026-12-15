"""
Admin user-management tests (SRS §6.8, §9.10, §6.2.2).

The important cases are the ones that would let a field login exist without a real Sahayak
behind it, or let one Mait end up holding another's MPPs.
"""

from __future__ import annotations

import pytest
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import Role, User
from apps.masterdata.models import Mait

pytestmark = pytest.mark.django_db

BASE = "/api/v1"


@pytest.fixture
def api_client():
    from rest_framework.test import APIClient

    return APIClient()


@pytest.fixture
def admin_client(api_client, db):
    user = User.objects.create_user(
        username="theadmin", password="a-long-enough-password", full_name="Admin", role=Role.ADMIN
    )
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")
    return api_client


class TestMaitActivation:
    """SRS §6.8.2 — a Mait login is activated from an existing SAP record."""

    def test_activates_a_mait_and_sets_the_mobile(self, admin_client, mait):
        """
        The number is supplied here because 93% of SAP Sahayak records arrive without one,
        and OTP is the only way a Mait can sign in (docs/DATA_FINDINGS.md §1).
        """
        mait.mobile_no = ""
        mait.user = None
        mait.save(update_fields=["mobile_no", "user"])

        response = admin_client.post(
            f"{BASE}/admin/users/activate-mait/",
            {"sahayak_vendor_code": mait.sahayak_vendor_code, "mobile_no": "9876543210"},
            format="json",
        )
        assert response.status_code == 201, response.json()

        mait.refresh_from_db()
        assert mait.user is not None
        assert mait.mobile_no == "9876543210"
        assert mait.user.role == Role.MAIT
        assert mait.user.mobile_no == "9876543210"

    def test_activated_mait_has_no_usable_password(self, admin_client, mait):
        """OTP must remain the only route into a field account (SRS §9.1)."""
        mait.user = None
        mait.save(update_fields=["user"])
        admin_client.post(
            f"{BASE}/admin/users/activate-mait/",
            {"sahayak_vendor_code": mait.sahayak_vendor_code, "mobile_no": "9876543211"},
            format="json",
        )
        mait.refresh_from_db()
        assert not mait.user.has_usable_password()

    def test_cannot_activate_an_unknown_sahayak(self, admin_client):
        """A login must always trace back to a real SAP record."""
        response = admin_client.post(
            f"{BASE}/admin/users/activate-mait/",
            {"sahayak_vendor_code": "NOPE123", "mobile_no": "9876543210"},
            format="json",
        )
        assert response.status_code == 400
        assert "sahayak_vendor_code" in response.json()["errors"]

    def test_cannot_activate_twice(self, admin_client, mait, mait_user_placeholder):
        response = admin_client.post(
            f"{BASE}/admin/users/activate-mait/",
            {"sahayak_vendor_code": mait.sahayak_vendor_code, "mobile_no": "9876543219"},
            format="json",
        )
        assert response.status_code == 400
        assert "already has a login" in str(response.json())

    def test_rejects_a_mobile_already_used_by_another_mait(self, admin_client, mait):
        """
        Two Maits on one number would make the login OTP ambiguous — whoever requested it
        first would receive a code that signs in as the wrong person.
        """
        Mait.objects.create(
            sahayak_vendor_code="SAH-OTHER", name="Someone Else", mobile_no="9876500000"
        )
        mait.user = None
        mait.save(update_fields=["user"])

        response = admin_client.post(
            f"{BASE}/admin/users/activate-mait/",
            {"sahayak_vendor_code": mait.sahayak_vendor_code, "mobile_no": "9876500000"},
            format="json",
        )
        assert response.status_code == 400
        assert "already uses this number" in str(response.json())

    def test_activating_with_the_number_already_on_the_record(self, admin_client, mait):
        """
        The commonest activation there is, and it used to be refused.

        A Sahayak record routinely arrives from SAP carrying its number, the activation screen
        shows that number, and the operator confirms it. The uniqueness check matched the
        record against itself and answered with the Mait's own name — "BHANMANI YADAV
        (9900000044) already uses this number" — which reads as though somebody else had it.
        """
        mait.user = None
        mait.mobile_no = "9794794894"
        mait.save(update_fields=["user", "mobile_no"])

        response = admin_client.post(
            f"{BASE}/admin/users/activate-mait/",
            {"sahayak_vendor_code": mait.sahayak_vendor_code, "mobile_no": "9794794894"},
            format="json",
        )
        assert response.status_code == 201, response.json()

        mait.refresh_from_db()
        assert mait.user is not None
        assert mait.mobile_no == "9794794894"
        assert mait.user.mobile_no == "9794794894"

    def test_another_mait_still_blocks_the_number_it_holds(self, admin_client, mait):
        """The fix excludes one record — the one being activated — and nothing else."""
        Mait.objects.create(
            sahayak_vendor_code="SAH-HOLDER", name="Number Holder", mobile_no="9794794894"
        )
        mait.user = None
        mait.mobile_no = "9794794894"
        mait.save(update_fields=["user", "mobile_no"])

        response = admin_client.post(
            f"{BASE}/admin/users/activate-mait/",
            {"sahayak_vendor_code": mait.sahayak_vendor_code, "mobile_no": "9794794894"},
            format="json",
        )
        assert response.status_code == 400
        assert "Number Holder" in str(response.json())

    def test_pending_list_flags_maits_with_no_mobile(self, admin_client, mait):
        mait.user = None
        mait.mobile_no = ""
        mait.save(update_fields=["user", "mobile_no"])

        body = admin_client.get(f"{BASE}/admin/users/pending-maits/").json()
        assert body["summary"]["without_mobile"] >= 1
        assert any(row["needs_mobile"] for row in body["results"])

    def test_pending_list_is_searchable_by_name_or_code(self, admin_client):
        Mait.objects.create(sahayak_vendor_code="SAH-RAMESH", name="RAMESH KUMAR")
        Mait.objects.create(sahayak_vendor_code="SAH-SUNITA", name="SUNITA DEVI")

        by_name = admin_client.get(f"{BASE}/admin/users/pending-maits/?search=ramesh").json()
        assert [r["sahayak_vendor_code"] for r in by_name["results"]] == ["SAH-RAMESH"]

        by_code = admin_client.get(f"{BASE}/admin/users/pending-maits/?search=SUNITA").json()
        assert [r["sahayak_vendor_code"] for r in by_code["results"]] == ["SAH-SUNITA"]

    def test_the_search_does_not_shrink_the_backlog_count(self, admin_client):
        """The hint under the form reports the whole queue, not the size of the search."""
        Mait.objects.create(sahayak_vendor_code="SAH-A1", name="Aarav")
        Mait.objects.create(sahayak_vendor_code="SAH-B1", name="Bhavna")

        full = admin_client.get(f"{BASE}/admin/users/pending-maits/").json()["summary"]
        searched = admin_client.get(
            f"{BASE}/admin/users/pending-maits/?search=Aarav"
        ).json()["summary"]

        assert searched["pending_total"] == full["pending_total"]


@pytest.fixture
def mait_user_placeholder(db, mait):
    user = User.objects.create_user(username="existing-mait", full_name="X", role=Role.MAIT)
    mait.user = user
    mait.save(update_fields=["user"])
    return user


class TestOfficeAccounts:
    def test_creates_an_admin(self, admin_client):
        response = admin_client.post(
            f"{BASE}/admin/users/",
            {
                "username": "newadmin",
                "full_name": "New Admin",
                "role": Role.ADMIN,
                "password": "another-long-password",
            },
            format="json",
        )
        assert response.status_code == 201
        assert User.objects.get(username="newadmin").role == Role.ADMIN

    def test_rejects_a_role_that_does_not_exist(self, admin_client):
        """
        There is no MPP Operator in the organisation, so there is none in the platform.

        Asserted rather than assumed: a stale role left in the choices would let an account
        be created that no permission class recognises, which fails as a confusing 403 much
        later.
        """
        response = admin_client.post(
            f"{BASE}/admin/users/",
            {
                "username": "operator1",
                "full_name": "Operator",
                "role": "mpp_operator",
                "password": "another-long-password",
            },
            format="json",
        )
        assert response.status_code == 400
        assert "role" in response.json()["errors"]

    def test_rejects_a_duplicate_username(self, admin_client):
        response = admin_client.post(
            f"{BASE}/admin/users/",
            {
                "username": "theadmin",
                "full_name": "Clash",
                "role": Role.ADMIN,
                "password": "another-long-password",
            },
            format="json",
        )
        assert response.status_code == 400

    def test_deactivates_an_account(self, admin_client):
        user = User.objects.create_user(
            username="tempadmin",
            password="a-long-enough-password",
            full_name="Temp",
            role=Role.ADMIN,
        )
        response = admin_client.patch(
            f"{BASE}/admin/users/{user.id}/", {"is_active": False}, format="json"
        )
        assert response.status_code == 200
        user.refresh_from_db()
        assert user.is_active is False

    def test_cannot_switch_an_account_between_mait_and_office(
        self, admin_client, mait_user_placeholder
    ):
        """
        Promoting a Mait would leave admin rights attached to a SAP Sahayak record.

        The two account kinds are provisioned differently and cannot be converted.
        """
        response = admin_client.patch(
            f"{BASE}/admin/users/{mait_user_placeholder.id}/",
            {"role": Role.ADMIN},
            format="json",
        )
        assert response.status_code == 400

    def test_cannot_set_a_password_on_a_mait(self, admin_client, mait_user_placeholder):
        response = admin_client.patch(
            f"{BASE}/admin/users/{mait_user_placeholder.id}/",
            {"password": "trying-to-add-one"},
            format="json",
        )
        assert response.status_code == 400

    def test_changes_the_username(self, admin_client):
        user = User.objects.create_user(
            username="oldname", password="a-long-enough-password", full_name="Nn", role=Role.ADMIN
        )
        response = admin_client.patch(
            f"{BASE}/admin/users/{user.id}/", {"username": "newname"}, format="json"
        )
        assert response.status_code == 200
        user.refresh_from_db()
        assert user.username == "newname"

    def test_resets_the_password(self, admin_client):
        user = User.objects.create_user(
            username="pwuser", password="old-long-password", full_name="Pw", role=Role.ADMIN
        )
        response = admin_client.patch(
            f"{BASE}/admin/users/{user.id}/",
            {"password": "a-brand-new-password"},
            format="json",
        )
        assert response.status_code == 200
        user.refresh_from_db()
        assert user.check_password("a-brand-new-password")

    def test_rejects_a_username_already_taken(self, admin_client):
        User.objects.create_user(username="taken", full_name="T", role=Role.ADMIN)
        mine = User.objects.create_user(username="mine", full_name="M", role=Role.ADMIN)
        # Case-insensitive, the same way creation checks it.
        response = admin_client.patch(
            f"{BASE}/admin/users/{mine.id}/", {"username": "TAKEN"}, format="json"
        )
        assert response.status_code == 400

    def test_saving_the_same_username_is_not_a_clash_with_itself(self, admin_client):
        user = User.objects.create_user(username="steady", full_name="S", role=Role.ADMIN)
        response = admin_client.patch(
            f"{BASE}/admin/users/{user.id}/", {"username": "steady"}, format="json"
        )
        assert response.status_code == 200

    def test_a_blank_username_is_refused(self, admin_client):
        user = User.objects.create_user(username="keepme", full_name="K", role=Role.ADMIN)
        response = admin_client.patch(
            f"{BASE}/admin/users/{user.id}/", {"username": "   "}, format="json"
        )
        assert response.status_code == 400
        user.refresh_from_db()
        assert user.username == "keepme"

    def test_updating_a_mait_mobile_updates_the_sap_record_too(
        self, admin_client, mait, mait_user_placeholder
    ):
        """Two sources of the OTP number that disagree is how a login silently breaks."""
        admin_client.patch(
            f"{BASE}/admin/users/{mait_user_placeholder.id}/",
            {"mobile_no": "9998887776"},
            format="json",
        )
        mait.refresh_from_db()
        assert mait.mobile_no == "9998887776"


class TestMPPAssignment:
    """SRS §6.2.2 — an Admin can override the SAP-derived Mait assignment."""

    def test_reassigns_an_mpp(self, admin_client, mpp, mait):
        replacement = Mait.objects.create(
            sahayak_vendor_code="SAH-NEW", name="Replacement", mobile_no="9871112223"
        )
        response = admin_client.patch(
            f"{BASE}/mpp/{mpp.mpp_code}/assign-mait/",
            {"sahayak_vendor_code": replacement.sahayak_vendor_code},
            format="json",
        )
        assert response.status_code == 200, response.json()
        mpp.refresh_from_db()
        assert mpp.mait_id == replacement.id

    def test_unassigns_an_mpp(self, admin_client, mpp):
        response = admin_client.patch(
            f"{BASE}/mpp/{mpp.mpp_code}/assign-mait/",
            {"sahayak_vendor_code": None},
            format="json",
        )
        assert response.status_code == 200
        mpp.refresh_from_db()
        assert mpp.mait_id is None

    def test_rejects_an_unknown_mait(self, admin_client, mpp):
        response = admin_client.patch(
            f"{BASE}/mpp/{mpp.mpp_code}/assign-mait/",
            {"sahayak_vendor_code": "GHOST"},
            format="json",
        )
        assert response.status_code == 400

    def test_reassignment_moves_the_members_too(self, admin_client, mpp, member):
        """
        The assignment is what scopes a Mait's app, so it must move both the MPP and its
        members out of one view and into the other (SRS §6.2.3).
        """
        replacement = Mait.objects.create(
            sahayak_vendor_code="SAH-MOVE", name="Replacement", mobile_no="9871112224"
        )
        new_user = User.objects.create_user(
            username="replacement-mait", full_name="Replacement", role=Role.MAIT
        )
        replacement.user = new_user
        replacement.save(update_fields=["user"])

        admin_client.patch(
            f"{BASE}/mpp/{mpp.mpp_code}/assign-mait/",
            {"sahayak_vendor_code": replacement.sahayak_vendor_code},
            format="json",
        )

        from rest_framework.test import APIClient

        client = APIClient()
        client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(new_user).access_token}"
        )
        assert client.get(f"{BASE}/members/").json()["count"] == 1

    def test_only_an_admin_may_reassign(self, api_client, mpp, mait):
        user = User.objects.create_user(username="a-mait", full_name="M", role=Role.MAIT)
        mait.user = user
        mait.save(update_fields=["user"])
        api_client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}"
        )
        response = api_client.patch(
            f"{BASE}/mpp/{mpp.mpp_code}/assign-mait/",
            {"sahayak_vendor_code": mait.sahayak_vendor_code},
            format="json",
        )
        assert response.status_code == 403


class TestAdminAccessControl:
    def test_user_administration_is_admin_only(self, api_client, mait):
        user = User.objects.create_user(username="mait-x", full_name="M", role=Role.MAIT)
        mait.user = user
        mait.save(update_fields=["user"])
        api_client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}"
        )
        assert api_client.get(f"{BASE}/admin/users/").status_code == 403
        assert api_client.post(f"{BASE}/admin/users/", {}, format="json").status_code == 403

    def test_anonymous_is_rejected(self, api_client):
        assert api_client.get(f"{BASE}/admin/users/").status_code == 401


class TestAppSections:
    """Mobile-app sections switched on or off per field account, like portal sections."""

    def _super(self):
        from rest_framework.test import APIClient
        from rest_framework_simplejwt.tokens import RefreshToken

        from apps.accounts.models import Role, User

        boss = User.objects.create_user(
            username="boss-app", password="a-long-enough-password", role=Role.SUPER_ADMIN
        )
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(boss).access_token}")
        return client

    def _mait_user(self):
        from apps.accounts.models import Role, User

        return User.objects.create_user(username="mait-app", role=Role.MAIT, mobile_no="9876501234")

    def test_every_section_is_on_until_chosen(self, db):
        user = self._mait_user()
        assert user.allowed_app_sections == [
            "stock", "requestStock", "history", "pd", "serviceRequests"
        ]

    def test_an_admin_switches_a_mait_section_off(self, db):
        user = self._mait_user()
        response = self._super().patch(
            f"/api/v1/admin/users/{user.id}/", {"app_sections": ["stock", "history"]}, format="json"
        )
        assert response.status_code == 200, response.content
        assert response.json()["app_sections"] == ["stock", "history"]
        user.refresh_from_db()
        assert user.allowed_app_sections == ["stock", "history"]

    def test_an_unknown_section_is_refused(self, db):
        user = self._mait_user()
        response = self._super().patch(
            f"/api/v1/admin/users/{user.id}/", {"app_sections": ["zoneStock"]}, format="json"
        )
        assert response.status_code == 400
