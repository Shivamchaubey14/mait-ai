"""
A self-contained demo village for the demo Mait, built to be shown and then thrown away.

The office demonstrates the app on the one account it keeps for the purpose —
``SHIVAM KUMAR CHAUBEY`` (vendor ``5500000054``, the row ``prune_test_maits`` is told never
to delete). His *real* assignment is a real village with real members, and a live demo wants
none of that: it wants a handful of members whose eligibility pills are known in advance, a
phone it can send an OTP to, and a pregnancy check or two already waiting in the round.

So this command mints exactly that, all under one Mait and all unmistakably test data:

  * a **village** (MPP ``DEMO0001``), assigned to the demo Mait and sitting in his real
    village's plant/geo so it renders in the same place the real one does;
  * eight **members**, codes ``DEMO-SKC-001…008`` — four the eligibility gate passes and four
    it fails (two below the bar with a figure to point at, two with no milk at all), so a demo
    can show both pills side by side;
  * the number **9569061304** on every one of them, so the office can drive the payment-OTP
    step on any member it taps;
  * three **pregnancy checks** already due (one overdue, one today, one this week), each
    backed by a completed insemination 90 days back, so the PD screen is not empty.

Nothing here is real. Every row carries a ``DEMO`` tag on the key the schema keys on — the MPP
code, the member code, the straw number — so ``--remove`` can take the whole thing back out
without a guess, and **the real village is never touched**: removal is scoped to the demo tags
alone. Run it the day the real round goes live.

    python manage.py seed_demo_village            # create / refresh the demo data
    python manage.py seed_demo_village --remove    # take it all back out

Development only. It refuses to run under production settings (``DEBUG`` is off there), so there
is no arrangement in which demo members land in the live roster.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.masterdata.models import MPP, Mait, Member, MemberProcurement

# -- the tags that mark everything this command makes ------------------------------------
DEMO_MAIT_CODE = "5500000054"  # SHIVAM KUMAR CHAUBEY — the office's standing demo account
DEMO_MPP_CODE = "DEMO0001"
MEMBER_CODE_PREFIX = "DEMO-SKC-"
STRAW_PREFIX = "DEMO-STRAW-"
DEMO_EAR_TAG_PREFIX = "DEMO-"
DEMO_MOBILE = "9569061304"

#: A fixed namespace so the device-style UUIDs (animals, AI events) are the *same* every run —
#: re-seeding refreshes the one demo event rather than minting a second.
DEMO_NS = uuid.uuid5(uuid.NAMESPACE_URL, "mait-ai/demo-village/skc")

#: Today's open decadal cycle is where a member's milk has to land to count toward a *new*
#: insemination (see ``procurement.py``), so the demo procurement is dated into it.
#: ``from_date`` is what buckets a window into its cycle; the 1st of the month is always the
#: start of a cycle, so a window opened there sits in the current cycle whatever day it is run.

# (code, name, father/husband, eligibility intent, cycle litres, cycle ₹)
#   eligible → milk well over the ₹100 bar; the pill reads "Eligible".
#   below    → a real figure under the bar, so the pill names a number to point at.
#   none     → no milk on record, so the pill reads "no procurement yet".
DEMO_MEMBERS = [
    ("001", "Sunita Devi", "Ram Prasad", "eligible", 62, "2480.00"),
    ("002", "Meena Kumari", "Shyam Lal", "eligible", 75, "3000.00"),
    ("003", "Kamla Devi", "Mohan Singh", "eligible", 48, "1920.00"),
    ("004", "Radha Devi", "Suresh Yadav", "eligible", 55, "2200.00"),
    ("005", "Phoolmati Devi", "Dinesh Kumar", "below", 3, "90.00"),
    ("006", "Savitri Devi", "Rajesh Verma", "below", 2, "72.00"),
    ("007", "Geeta Devi", "Anil Gupta", "none", 0, "0.00"),
    ("008", "Rekha Devi", "Vijay Pal", "none", 0, "0.00"),
]

#: Which demo members already have a pregnancy check waiting, and how its due date sits
#: relative to the day the command is run: overdue, due today, due later this week. Keyed to
#: the member code suffix.
DEMO_PD = [
    ("001", -7, "Overdue — was due a week ago"),
    ("002", 0, "Due today"),
    ("003", 4, "Due in a few days (this week's round)"),
]


class Command(BaseCommand):
    help = "Create (or --remove) a throwaway demo village for the demo Mait. Development only."

    def add_arguments(self, parser):
        parser.add_argument(
            "--remove",
            action="store_true",
            help="Delete the demo village and everything under it. Scoped to the demo tags; "
            "the real village is never touched.",
        )

    def handle(self, *args, **options):
        # The only guard that matters: production settings turn DEBUG off, so this cannot run
        # against the live environment and drop demo members into the real roster.
        if not settings.DEBUG:
            raise CommandError(
                "DEBUG is off — this looks like production. The demo seeder is development-only."
            )

        mait = Mait.objects.filter(sahayak_vendor_code=DEMO_MAIT_CODE).first()
        if mait is None:
            raise CommandError(
                f"Demo Mait {DEMO_MAIT_CODE} (SHIVAM KUMAR CHAUBEY) not found. "
                "Seed or restore it before running this."
            )

        if options["remove"]:
            self.remove(mait)
        else:
            self.seed(mait)

    # -- create ---------------------------------------------------------------------------

    @transaction.atomic
    def seed(self, mait: Mait) -> None:
        from apps.animals.models import Animal, AnimalType
        from apps.ai_events.models import AIEvent
        from apps.inventory.models import SemenBatch
        from apps.pregnancy.services import schedule_check

        mpp = self._demo_mpp(mait)

        today = date.today()
        cycle_from = today.replace(day=1)

        made = []
        for suffix, name, parent, kind, litres, amount in DEMO_MEMBERS:
            code = f"{MEMBER_CODE_PREFIX}{suffix}"
            member, _ = Member.objects.update_or_create(
                member_code=code,
                defaults={
                    "mpp": mpp,
                    "member_name": name,
                    "father_husband_name": parent,
                    "gender": "Female",
                    "mobile_no": DEMO_MOBILE,
                    # Office-set, so a later master upload never clobbers it (see Member model).
                    "mobile_source": Member.MobileSource.OFFICE,
                    "mobile_updated_at": timezone.now(),
                    # The field app only lists active members (views.py get_queryset).
                    "activation_status": Member.ACTIVE_STATUS,
                    "remarks": "DEMO member — created by seed_demo_village. Safe to delete.",
                },
            )

            # Milk for the open cycle decides the pill. A "none" member gets no row at all, so
            # she reads as "no procurement yet"; the others get one window in the current cycle.
            MemberProcurement.objects.filter(
                member=member, from_date=cycle_from
            ).exclude(to_date=today).delete()
            if kind != "none":
                MemberProcurement.objects.update_or_create(
                    member=member,
                    from_date=cycle_from,
                    to_date=today,
                    defaults={
                        "mpp_code": DEMO_MPP_CODE,
                        "qty": Decimal(litres),
                        "amount": Decimal(amount),
                        "avg_fat": Decimal("4.00"),
                        "avg_snf": Decimal("8.50"),
                        "no_of_pouring_days": max(1, today.day),
                        "no_of_pouring_shift": max(1, today.day),
                        "is_final": False,
                    },
                )
            made.append((code, name, kind))

        # A straw and an animal and a completed insemination 90 days back, so a pregnancy check
        # falls due around now and the PD screen has rows to record.
        pd_count = 0
        for suffix, offset, _label in DEMO_PD:
            member = Member.objects.get(member_code=f"{MEMBER_CODE_PREFIX}{suffix}")
            served = today - timedelta(days=90 - offset)  # due_on = served + 90 = today + offset

            straw_no = f"{STRAW_PREFIX}{suffix}"
            batch, _ = SemenBatch.objects.update_or_create(
                unique_straw_no=straw_no,
                defaults={
                    "breed": "GIR",
                    "bull_id": f"DEMO-BULL-{suffix}",
                    "semen_station": "DEMO STATION",
                    "received_date": served - timedelta(days=30),
                    "is_consumed": True,
                },
            )
            animal, _ = Animal.objects.update_or_create(
                client_uuid=uuid.uuid5(DEMO_NS, f"animal-{suffix}"),
                defaults={
                    "owner_type": Animal.OwnerType.MEMBER,
                    "member": member,
                    "non_member": None,
                    "animal_type": AnimalType.COW,
                    "breed": "GIR",
                    "ear_tag_no": f"{DEMO_EAR_TAG_PREFIX}{suffix}",
                },
            )
            performed = _aware_noon(served)
            event, _ = AIEvent.objects.update_or_create(
                client_uuid=uuid.uuid5(DEMO_NS, f"aievent-{suffix}"),
                defaults={
                    "mait": mait,
                    "mpp": self._demo_mpp(mait),
                    "owner_type": AIEvent.OwnerType.MEMBER,
                    "member": member,
                    "non_member": None,
                    "animal": animal,
                    "semen_batch": batch,
                    "straw_unique_no": straw_no,
                    "doses": 1,
                    # No stock movement behind a seeded event, and the record says so.
                    "stock_deducted": False,
                    "status": AIEvent.Status.COMPLETED,
                    "performed_at": performed,
                    "completed_at": performed + timedelta(minutes=30),
                },
            )
            # Idempotent: an event that already has an open check gets no second one.
            schedule_check(event)
            pd_count += 1

        self._report_seed(mait, made, pd_count)

    def _demo_mpp(self, mait: Mait) -> MPP:
        """The demo village, sitting in the demo Mait's real plant/geo so it renders in place."""
        # Borrow the geo from a real village of his, if he has one, so the demo MPP is in the
        # same zone/plant and is not an orphan on the admin maps. Falls back to bare codes.
        real = mait.mpps.exclude(mpp_code=DEMO_MPP_CODE).order_by("mpp_code").first()
        geo = {}
        if real is not None:
            geo = {
                "plant_code": real.plant_code,
                "plant_name": real.plant_name,
                "state_code": real.state_code,
                "district_code": real.district_code,
                "tehsil_code": real.tehsil_code,
                "panchayat_code": real.panchayat_code,
            }
        mpp, _ = MPP.objects.update_or_create(
            mpp_code=DEMO_MPP_CODE,
            defaults={
                "mpp_name": "DEMO VILLAGE - SKC (TEST)",
                "mait": mait,
                "village_code": "DEMO",
                "is_active": True,
                **geo,
            },
        )
        return mpp

    # -- remove ---------------------------------------------------------------------------

    @transaction.atomic
    def remove(self, mait: Mait) -> None:
        from apps.animals.models import Animal
        from apps.ai_events.models import AIEvent
        from apps.inventory.models import SemenBatch

        mpp = MPP.objects.filter(mpp_code=DEMO_MPP_CODE).first()
        members = Member.objects.filter(member_code__startswith=MEMBER_CODE_PREFIX)

        # Dependency order: an insemination PROTECTs the member, animal and straw it names, so
        # the events go first (their straws, consumables, timeline and pregnancy checks cascade
        # with them), then the animals and batches they freed, then the members, then the MPP.
        events = AIEvent.objects.filter(member__in=members)
        n_events = events.count()
        n_checks = sum(e.pregnancy_checks.count() for e in events)
        events.delete()

        n_animals = Animal.objects.filter(member__in=members).count()
        Animal.objects.filter(member__in=members).delete()

        n_straws = SemenBatch.objects.filter(unique_straw_no__startswith=STRAW_PREFIX).count()
        SemenBatch.objects.filter(unique_straw_no__startswith=STRAW_PREFIX).delete()

        n_proc = MemberProcurement.objects.filter(member__in=members).count()
        # Cascades with the member anyway; counted and cleared explicitly for the report.
        MemberProcurement.objects.filter(member__in=members).delete()

        n_members = members.count()
        members.delete()

        if mpp is not None:
            mpp.delete()

        self.stdout.write(
            self.style.SUCCESS(
                "Demo village removed - the real village was not touched.\n"
                f"  pregnancy checks: {n_checks}\n"
                f"  AI events:        {n_events}\n"
                f"  animals:          {n_animals}\n"
                f"  straws:           {n_straws}\n"
                f"  procurement rows: {n_proc}\n"
                f"  members:          {n_members}\n"
                f"  village (MPP):    {'1' if mpp is not None else '0'}"
            )
        )

    # -- reporting ------------------------------------------------------------------------

    def _report_seed(self, mait: Mait, made: list, pd_count: int) -> None:
        self.stdout.write("")
        self.stdout.write(f"Demo village {DEMO_MPP_CODE} assigned to {mait.name} [{mait.sahayak_vendor_code}]")
        self.stdout.write(f"{'Member code':<16} {'Name':<18} Pill")
        self.stdout.write("-" * 52)
        pill = {
            "eligible": "Eligible",
            "below": "Not eligible (milk below Rs.100)",
            "none": "Not eligible (no milk yet)",
        }
        for code, name, kind in made:
            self.stdout.write(f"{code:<16} {name:<18} {pill[kind]}")
        self.stdout.write("")
        self.stdout.write(
            self.style.SUCCESS(
                f"{len(made)} members (all on {DEMO_MOBILE}), {pd_count} pregnancy checks due. "
                f"Remove it all with: manage.py seed_demo_village --remove"
            )
        )


def _aware_noon(day: date) -> datetime:
    """Midday on ``day`` in the project's timezone — a sane moment for a seeded event."""
    return timezone.make_aware(datetime(day.year, day.month, day.day, 12, 0))
