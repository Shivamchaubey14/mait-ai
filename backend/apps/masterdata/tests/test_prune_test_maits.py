"""
`prune_test_maits` removes the imported villager rows and nothing else.

The roster was filled with thousands of Sahayak villagers read as Maits (vendor code ``55``);
the real technicians carry ``99``. This command clears the ``55`` rows — but it must keep the
real Maits, keep the demo account, and never delete a row that carries a real record (which the
schema protects anyway). And it must do nothing at all until ``--commit``.
"""

from __future__ import annotations

import uuid
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from apps.inventory.models import MaitInventory, MaitInventoryLedger, ProductType
from apps.masterdata.models import MPP, Mait

pytestmark = pytest.mark.django_db


def _mait(code, name="Someone"):
    return Mait.objects.create(sahayak_vendor_code=code, name=name, mobile_no="9876543210")


def _stock(mait):
    """A stock holding with a ledger row — the PROTECT chain that keeps a Mait undeletable."""
    inv = MaitInventory.objects.create(
        mait=mait, product_type=ProductType.STRAW, product_ref_id=1, qty_available=1
    )
    MaitInventoryLedger.objects.create(
        inventory=inv,
        txn_type="adjustment",
        qty=1,
        balance_after=1,
        ref_type="manual",
        note="seed",
    )
    return inv


def test_a_dry_run_deletes_nothing():
    _mait("5500009999", "Villager")

    out = StringIO()
    call_command("prune_test_maits", stdout=out)

    assert Mait.objects.filter(sahayak_vendor_code="5500009999").exists()
    assert "Dry run" in out.getvalue()


def test_commit_deletes_test_maits_and_frees_their_mpps():
    victim = _mait("5500008888", "Villager")
    mpp = MPP.objects.create(mpp_code="000111", mpp_name="SOMEWHERE", mait=victim)

    call_command("prune_test_maits", "--commit", stdout=StringIO())

    assert not Mait.objects.filter(pk=victim.pk).exists()
    mpp.refresh_from_db()
    assert mpp.mait_id is None  # SET_NULL: the collection point is freed, never deleted


def test_it_keeps_the_real_sap_maits_and_the_demo_account():
    real = _mait("9900000001", "Real Technician")
    demo = _mait("5500000054", "SHIVAM KUMAR CHAUBEY")
    _mait("5500008888", "Villager")

    call_command("prune_test_maits", "--commit", stdout=StringIO())

    assert Mait.objects.filter(pk=real.pk).exists()
    assert Mait.objects.filter(pk=demo.pk).exists()
    assert not Mait.objects.filter(sahayak_vendor_code="5500008888").exists()


def test_a_test_mait_with_a_real_record_is_skipped_not_deleted():
    # By default a ``55`` row that carries a protected record (here, stock) is kept and reported,
    # not deleted — the database would refuse it, and it is not the bare villager data this is for.
    busy = _mait("5500007777", "Has stock")
    _stock(busy)

    out = StringIO()
    call_command("prune_test_maits", "--commit", stdout=out)

    assert Mait.objects.filter(pk=busy.pk).exists()
    assert "Skipping 1" in out.getvalue()


def test_purge_records_clears_the_chain_and_deletes_the_account():
    # With --purge-records, the same account's protected test records are cleared first (the
    # ledger, then the holding) and the Mait is deleted. Its login is deactivated, not removed.
    from apps.accounts.models import Role, User

    login = User.objects.create_user(
        username="t11", password="a-long-enough-password", full_name="Test 11", role=Role.MAIT
    )
    busy = _mait("5590000099", "Test team")
    busy.user = login
    busy.save(update_fields=["user"])
    _stock(busy)

    call_command("prune_test_maits", "--purge-records", "--commit", stdout=StringIO())

    assert not Mait.objects.filter(pk=busy.pk).exists()
    assert not MaitInventory.objects.filter(mait_id=busy.id).exists()
    login.refresh_from_db()
    assert login.is_active is False  # the login is deactivated, not deleted


def test_purge_refuses_when_an_insemination_is_attached(mpp, member, animal, stocked_mait):
    # The one thing a roster tidy-up must never sweep up. A test Mait that has actually recorded
    # an AI is not purged; the command refuses and leaves everything untouched.
    from apps.ai_events.models import AIEvent

    victim = _mait("5500005555", "Did an AI")
    straw = stocked_mait(1)[0]
    AIEvent.objects.create(
        client_uuid=uuid.uuid4(),
        mait=victim,
        mpp=mpp,
        owner_type=AIEvent.OwnerType.MEMBER,
        member=member,
        animal=animal,
        semen_batch=straw,
        straw_unique_no="TR-GUARD",
        status=AIEvent.Status.COMPLETED,
        performed_at=timezone.now(),
        completed_at=timezone.now(),
    )

    with pytest.raises(CommandError):
        call_command("prune_test_maits", "--purge-records", "--commit", stdout=StringIO())

    assert Mait.objects.filter(pk=victim.pk).exists()
