"""
Six sidebar pages become sections of their own, so each can be given on Users & roles.

Until now SUGAM Compiler, SAP Sale Generator and SAP Mappings rode on `uploads`, AI service
requests on `ai-events`, the SUGAM download on `reports` (or `ai-events`, which its export also
accepted), and Backup was Super Admin only. Nobody loses a page: each account gets the new
sections that match what it could already open, placed right after the grant it rode on.

Backup is granted to no one here. A Super Admin keeps it by role; anyone else must be given it.
"""

from django.db import migrations

ROLES = ["admin", "normal_user", "super_admin"]

# new section -> the grants it used to come with (any of them)
SPLITS = [
    ("sugam-compile", ("uploads",)),
    ("sap-sale", ("uploads",)),
    ("sap-mappings", ("uploads",)),
    ("ai-service-requests", ("ai-events",)),
    ("sugam", ("reports", "ai-events")),
]


def grant(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    for user in User.objects.filter(role__in=ROLES):
        sections = list(user.portal_sections or [])
        changed = False
        # Reversed so that, under one parent, the order ends up the sidebar's.
        for new, sources in reversed(SPLITS):
            held = [s for s in sources if s in sections]
            if held and new not in sections:
                sections.insert(sections.index(held[0]) + 1, new)
                changed = True
        if changed:
            user.portal_sections = sections
            user.save(update_fields=["portal_sections"])


def revoke(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    new = {name for name, _ in SPLITS} | {"backup"}
    for user in User.objects.filter(role__in=ROLES):
        sections = user.portal_sections or []
        if any(s in new for s in sections):
            user.portal_sections = [s for s in sections if s not in new]
            user.save(update_fields=["portal_sections"])


class Migration(migrations.Migration):
    dependencies = [("accounts", "0018_app_sections")]

    operations = [migrations.RunPython(grant, revoke)]
