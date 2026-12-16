"""
Six sidebar pages that used to ride on another grant are sections of their own.

Each now answers only to its own section on the server, and the migration that introduced them
left every existing account able to open exactly what it could before.
"""

from __future__ import annotations

from importlib import import_module

import pytest
from django.apps import apps as django_apps
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import PortalSection, Role, User

pytestmark = pytest.mark.django_db

BASE = "/api/v1"


def client_for(user):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")
    return client


def admin_with(*sections, username="desk"):
    return User.objects.create_user(
        username=username,
        password="pw-for-tests-only",
        full_name="Desk",
        role=Role.ADMIN,
        portal_sections=list(sections),
    )


# page -> (endpoint, its parent grant before the split)
PAGES = {
    PortalSection.SAP_MAPPINGS: ("/admin/sap-order/mappings/", PortalSection.UPLOADS),
    PortalSection.SAP_SALE: ("/admin/sap-order/member-master/", PortalSection.UPLOADS),
    PortalSection.SUGAM: ("/reports/sugam/", PortalSection.REPORTS),
    PortalSection.AI_SERVICE_REQUESTS: ("/service-requests/", PortalSection.AI_EVENTS),
}


class TestEachPageAnswersToItsOwnSection:
    @pytest.mark.parametrize("section", list(PAGES))
    def test_the_parent_grant_alone_no_longer_opens_it(self, section):
        path, parent = PAGES[section]
        assert client_for(admin_with(parent)).get(BASE + path).status_code == 403

    @pytest.mark.parametrize("section", list(PAGES))
    def test_its_own_section_opens_it(self, section):
        path, _ = PAGES[section]
        assert client_for(admin_with(section)).get(BASE + path).status_code != 403

    def test_a_super_admin_reaches_all_of_them(self):
        boss = User.objects.create_user(
            username="boss", password="pw-for-tests-only", role=Role.SUPER_ADMIN
        )
        for path, _ in PAGES.values():
            assert client_for(boss).get(BASE + path).status_code != 403

    def test_every_sidebar_page_is_in_the_catalogue(self):
        boss = User.objects.create_user(
            username="boss", password="pw-for-tests-only", role=Role.SUPER_ADMIN
        )
        body = client_for(boss).get(f"{BASE}/admin/users/portal-sections/").json()
        keys = {row["key"] for row in body["results"]}
        for key in (
            "sugam-compile",
            "sap-sale",
            "sap-mappings",
            "ai-service-requests",
            "sugam",
            "backup",
        ):
            assert key in keys


class TestTheMigrationKeepsEveryonesPages:
    migration = import_module("apps.accounts.migrations.0019_split_sections")

    def test_new_sections_follow_the_grant_they_rode_on(self):
        uploads = admin_with("dashboard", "uploads", "rates", username="imports")
        events = admin_with("ai-events", "verification", username="events")
        reports = admin_with("reports", username="reports")
        nothing = admin_with("rates", username="rates-only")

        self.migration.grant(django_apps, None)

        for user in (uploads, events, reports, nothing):
            user.refresh_from_db()
        assert uploads.portal_sections == [
            "dashboard",
            "uploads",
            "sugam-compile",
            "sap-sale",
            "sap-mappings",
            "rates",
        ]
        assert events.portal_sections == [
            "ai-events",
            "ai-service-requests",
            "sugam",
            "verification",
        ]
        assert reports.portal_sections == ["reports", "sugam"]
        assert nothing.portal_sections == ["rates"]

    def test_nobody_is_given_the_backup(self):
        admin = admin_with(*PortalSection.defaults(), username="everything")
        self.migration.grant(django_apps, None)
        admin.refresh_from_db()
        assert "backup" not in admin.portal_sections

    def test_it_runs_twice_without_doubling(self):
        user = admin_with("uploads", username="twice")
        self.migration.grant(django_apps, None)
        self.migration.grant(django_apps, None)
        user.refresh_from_db()
        assert user.portal_sections.count("sap-sale") == 1
