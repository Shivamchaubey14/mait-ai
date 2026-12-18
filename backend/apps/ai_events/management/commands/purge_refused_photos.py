"""Delete refused proof photos past their retention (``PHOTO_GATE_RETENTION_DAYS``)."""

from django.core.management.base import BaseCommand

from apps.ai_events.photo_gate import purge_expired


class Command(BaseCommand):
    help = "Delete refused selfie / incomplete proof photos older than the retention period."

    def add_arguments(self, parser):
        parser.add_argument(
            "--days",
            type=int,
            default=None,
            help="Override PHOTO_GATE_RETENTION_DAYS for this run.",
        )

    def handle(self, *args, days=None, **options):
        removed = purge_expired(days)
        self.stdout.write(f"Removed {removed} refused photo(s).")
