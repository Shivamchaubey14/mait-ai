"""
Create (or update) the back-office service account that the KSTS ticket system uses to
authenticate here.

KSTS logs in with username + password at ``/api/v1/auth/login/`` and must be an admin-grade
account, because only the office is shown a member's procurement figures and the MPP→Mait
mapping. This command makes that account idempotently so it can be re-run safely.

    python manage.py ensure_service_account --username ksts_service --password "<secret>"

If ``--password`` is omitted it is read from the ``KSTS_SERVICE_PASSWORD`` environment
variable. The command never prints the password.
"""

from __future__ import annotations

import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import PortalSection, Role

User = get_user_model()


class Command(BaseCommand):
    help = "Create/update the KSTS back-office service account (admin role)."

    def add_arguments(self, parser):
        parser.add_argument("--username", default="ksts_service")
        parser.add_argument("--password", default=None)
        parser.add_argument(
            "--mobile",
            default="",
            help="Optional mobile number (unused for login; kept for the account record).",
        )

    def handle(self, *args, **options):
        username = options["username"].strip()
        password = options["password"] or os.environ.get("KSTS_SERVICE_PASSWORD")
        if not password:
            raise CommandError(
                "Provide --password or set KSTS_SERVICE_PASSWORD in the environment."
            )

        # An admin account is section-scoped: it can only reach the portal sections its
        # `portal_sections` list holds (see User.can_view_section). The KSTS console reads a
        # member's detail and procurement, both guarded by in_section(MEMBERS); without the
        # sections the admin is denied with 403. A normal admin created through the user
        # manager gets every section by default, but get_or_create() bypasses that, so grant
        # them here explicitly — all sections, exactly as a full back-office admin holds.
        all_sections = list(PortalSection.values)

        defaults = {
            "role": Role.ADMIN,
            "is_active": True,
            "is_staff": True,
        }
        # full_name is a common field on this project's user; set it if present.
        field_names = {f.name for f in User._meta.get_fields()}
        if "full_name" in field_names:
            defaults["full_name"] = "KSTS Ticket System (service)"
        if "portal_sections" in field_names:
            defaults["portal_sections"] = all_sections
        if options["mobile"] and "mobile_no" in field_names:
            defaults["mobile_no"] = options["mobile"]

        user, created = User.objects.get_or_create(username=username, defaults=defaults)
        if not created:
            user.role = Role.ADMIN
            user.is_active = True
            user.is_staff = True
            if "portal_sections" in field_names:
                user.portal_sections = all_sections
        user.set_password(password)
        user.save()

        verb = "Created" if created else "Updated"
        self.stdout.write(
            self.style.SUCCESS(
                f"{verb} service account '{username}' (role=admin). "
                "Put these credentials in the KSTS .env as MAIT_AI_USERNAME / MAIT_AI_PASSWORD."
            )
        )
