"""
Give the AI-verification desk to the accounts that already work AI events.

Reviewing flagged proof photos is the natural next job for whoever reads inseminations, so the
new `verification` section goes to holders of `ai-events`, placed directly after it, and to nobody
else by default. A new `PortalSection` is invisible until somebody's list contains it, so without
this every existing admin would find the new screen refused.
"""

from django.db import migrations

SECTION = "verification"
SOURCE = "ai-events"


def grant(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    for user in User.objects.filter(role__in=["admin", "normal_user", "super_admin"]):
        sections = user.portal_sections or []
        if SOURCE in sections and SECTION not in sections:
            sections.insert(sections.index(SOURCE) + 1, SECTION)
            user.portal_sections = sections
            user.save(update_fields=["portal_sections"])


def revoke(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    for user in User.objects.filter(role__in=["admin", "normal_user", "super_admin"]):
        sections = user.portal_sections or []
        if SECTION in sections:
            user.portal_sections = [s for s in sections if s != SECTION]
            user.save(update_fields=["portal_sections"])


class Migration(migrations.Migration):
    dependencies = [("accounts", "0016_field_codes")]

    operations = [migrations.RunPython(grant, revoke)]
