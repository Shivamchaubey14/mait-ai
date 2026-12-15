"""
Remove the imported *test* Maits, keeping the real SAP Maits and the demo account.

SAP's MPP master carries a *Sahayak* column — the person who staffs the collection point — and
an early import read it as the AI technician, filling the Mait roster with thousands of
villagers (see ``templates_xlsx`` / the "3,110 villagers in the Mait roster" note). Those rows
all carry a Sahayak vendor code beginning ``55``; a genuine SAP Mait vendor code begins ``99``.
This command deletes the ``55`` rows so the roster, the assignment sheet and every Mait picker
show only the people who actually inseminate — keeping the one ``55`` account the office uses
to demonstrate the app (``SHIVAM KUMAR CHAUBEY``, vendor ``5500000054``).

**It is a dry run until ``--commit``.** Run it once to read exactly what would go, then again
with ``--commit`` to do it.

Most test rows are bare — no records, no MPPs — and go on their own. A handful of hand-made
test accounts (``5590…``: *Vet*, *Group admin*, *Test Mait*…) instead carry test **stock,
indents and non-members**, which the schema ``PROTECT``s. By default those are skipped and
reported. With ``--purge-records`` their dependent test records are cleared first, in
dependency order, so the accounts can go too — but never an insemination: if any AI event or
pregnancy check is attached anywhere in the set the command refuses and names it, because that
is real work, not test scaffolding.

Always safe at the edges: a real SAP Mait (``99``) is never a target; an MPP a deleted Mait
covered is only unassigned (``MPP.mait`` is ``SET_NULL``), never deleted; a deleted account's
login is deactivated (not removed) and reported, so the office can clear it on the Users screen.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError
from django.db import models, transaction
from django.db.models import Q

from apps.masterdata.models import MPP, Mait, NonMember

# The real SAP Mait vendor prefix. Rows beginning this are never deleted, whatever --prefix says.
REAL_PREFIX = "99"
# The demo account the office keeps, though its code looks like a test one.
DEFAULT_KEEP = ["5500000054"]  # SHIVAM KUMAR CHAUBEY


def _protect_filter() -> Q:
    """
    A Q matching any Mait that carries a record the schema protects.

    Built from the model graph rather than a hand-list, so a relation added later is covered
    without editing this: every reverse relation whose ``on_delete`` is ``PROTECT`` contributes
    one "has at least one of these" clause.
    """
    q = Q()
    for rel in Mait._meta.related_objects:
        if getattr(rel.field.remote_field, "on_delete", None) is models.PROTECT:
            q |= Q(**{f"{rel.field.related_query_name()}__isnull": False})
    return q


def _irreversible(maits) -> list[str]:
    """
    Real work attached to the target set — an insemination or a pregnancy check — anywhere.

    These are never deleted to tidy a roster, so their presence aborts a purge rather than
    being swept up with the stock and the non-members. Checked across the Maits themselves and
    the non-members (and their animals) the Maits created.
    """
    from apps.ai_events.models import AIEvent
    from apps.animals.models import Animal
    from apps.pregnancy.models import PregnancyCheck

    nonmembers = NonMember.objects.filter(created_by_mait__in=maits)
    animals = Animal.objects.filter(non_member__in=nonmembers)

    problems = []
    if AIEvent.objects.filter(mait__in=maits).exists():
        problems.append("AI events recorded by these Maits")
    if AIEvent.objects.filter(non_member__in=nonmembers).exists():
        problems.append("AI events on the non-members they registered")
    if AIEvent.objects.filter(animal__in=animals).exists():
        problems.append("AI events on those non-members' animals")
    if PregnancyCheck.objects.filter(mait__in=maits).exists():
        problems.append("pregnancy checks booked to these Maits")
    return problems


def _dependent_counts(maits) -> dict[str, int]:
    """How many protected test records hang off the target Maits, for the report."""
    from apps.animals.models import Animal
    from apps.indents.models import IndentHandover, IndentRequest
    from apps.inventory.models import MaitInventory, MaitInventoryLedger
    from apps.stores.models import StoreLedger

    nonmembers = NonMember.objects.filter(created_by_mait__in=maits)
    return {
        "store ledger rows": StoreLedger.objects.filter(handover__indent__mait__in=maits).count(),
        "indent handovers": IndentHandover.objects.filter(indent__mait__in=maits).count(),
        "indent requests": IndentRequest.objects.filter(mait__in=maits).count(),
        "inventory ledger rows": MaitInventoryLedger.objects.filter(
            inventory__mait__in=maits
        ).count(),
        "inventory holdings": MaitInventory.objects.filter(mait__in=maits).count(),
        "non-members' animals": Animal.objects.filter(non_member__in=nonmembers).count(),
        "non-members": nonmembers.count(),
    }


def _purge_dependents(maits) -> None:
    """
    Clear the target Maits' protected test records, bottom-up, so the Maits can be deleted.

    Order is the reverse of the reference chain: a row is removed only once nothing protected
    still points at it. Guarded by ``_irreversible`` before this runs, and wrapped in the
    caller's transaction, so an unexpected protected reference aborts the whole thing rather
    than leaving half a cleanup behind.
    """
    from apps.animals.models import Animal
    from apps.indents.models import IndentHandover, IndentRequest
    from apps.inventory.models import MaitInventory, MaitInventoryLedger
    from apps.stores.models import StoreLedger

    nonmembers = NonMember.objects.filter(created_by_mait__in=maits)

    StoreLedger.objects.filter(handover__indent__mait__in=maits).delete()
    IndentHandover.objects.filter(indent__mait__in=maits).delete()
    IndentRequest.objects.filter(mait__in=maits).delete()
    MaitInventoryLedger.objects.filter(inventory__mait__in=maits).delete()
    MaitInventory.objects.filter(mait__in=maits).delete()
    Animal.objects.filter(non_member__in=nonmembers).delete()
    nonmembers.delete()


class Command(BaseCommand):
    help = (
        "Delete the imported test Maits (Sahayak vendor code 55…), keeping the real SAP Maits "
        "(99…) and the demo account. A dry run until --commit."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Actually delete. Without it the command only reports what it would do.",
        )
        parser.add_argument(
            "--purge-records",
            action="store_true",
            help=(
                "Also clear the test accounts' protected test records (stock, indents, "
                "non-members) so accounts carrying them can be deleted too. Refuses if any AI "
                "event or pregnancy check is attached."
            ),
        )
        parser.add_argument(
            "--prefix",
            default="55",
            help="Delete Maits whose vendor code starts with this (default: 55).",
        )
        parser.add_argument(
            "--keep",
            nargs="*",
            default=list(DEFAULT_KEEP),
            help="Vendor codes to keep even though they match (default: the demo account).",
        )

    def handle(self, *args, **options):
        prefix = options["prefix"]
        keep = set(options["keep"])
        commit = options["commit"]
        purge = options["purge_records"]

        if prefix.startswith(REAL_PREFIX):
            raise CommandError(f"Refusing: {REAL_PREFIX}… are the real SAP Maits, not test rows.")

        targets = (
            Mait.objects.filter(sahayak_vendor_code__startswith=prefix)
            .exclude(sahayak_vendor_code__startswith=REAL_PREFIX)
            .exclude(sahayak_vendor_code__in=keep)
        )
        total = targets.count()

        kept = Mait.objects.filter(sahayak_vendor_code__in=keep)
        self.stdout.write(
            "Keeping: "
            + (", ".join(f"{m.name} [{m.sahayak_vendor_code}]" for m in kept) or "(none matched)")
        )
        self.stdout.write(f"Matched {total} test Mait(s) under prefix {prefix!r}.")

        if purge:
            # Never sweep up real work. Named and refused before anything is touched.
            problems = _irreversible(targets)
            if problems:
                raise CommandError(
                    "Refusing to purge — real records are attached: "
                    + "; ".join(problems)
                    + ". Resolve these first."
                )
            deletable = targets
        else:
            blocked = targets.filter(_protect_filter()).distinct()
            blocked_rows = list(blocked.values_list("sahayak_vendor_code", "name"))
            deletable = targets.exclude(pk__in=blocked.values("pk"))
            if blocked_rows:
                self.stdout.write(
                    self.style.WARNING(
                        f"  Skipping {len(blocked_rows)} that carry records "
                        "(use --purge-records to clear and delete them too):"
                    )
                )
                for code, name in blocked_rows[:20]:
                    self.stdout.write(f"    - {name} [{code}]")
                if len(blocked_rows) > 20:
                    self.stdout.write(f"    … and {len(blocked_rows) - 20} more.")

        deletable_count = deletable.count()
        mpps_freed = MPP.objects.filter(mait__in=deletable).count()
        user_ids = list(deletable.exclude(user=None).values_list("user_id", flat=True))

        self.stdout.write(f"  To delete: {deletable_count}")
        self.stdout.write(f"  MPPs that would be unassigned (freed): {mpps_freed}")
        if purge:
            self.stdout.write("  Test records that would be cleared first:")
            for label, n in _dependent_counts(deletable).items():
                self.stdout.write(f"    - {label}: {n}")
        if user_ids:
            verb = "deactivated" if purge else "left intact"
            self.stdout.write(f"  Logins on these accounts ({len(user_ids)}): {verb}.")

        if not commit:
            self.stdout.write(
                self.style.NOTICE("\nDry run - nothing deleted. Re-run with --commit to apply.")
            )
            return

        with transaction.atomic():
            if purge:
                _purge_dependents(deletable)
            deleted, _ = deletable.delete()
            if purge and user_ids:
                from apps.accounts.models import User

                User.objects.filter(id__in=user_ids).update(is_active=False)

        self.stdout.write(
            self.style.SUCCESS(
                f"\nDeleted {deletable_count} test Mait(s); {mpps_freed} MPP(s) unassigned"
                + (f"; {len(user_ids)} login(s) deactivated." if purge and user_ids else ".")
            )
        )
