"""
Raw SAP ZRPAYTM procurement upload.

The dairy's ZRPAYTM export is the MemberWiseProcurementReport in its native SAP shape: the member
is the ``Milk Producer Code``, the money is ``Gross Value``, and there are no date columns — the
window is packed into the ``Key`` (``YYYYMMDD`` from + ``YYYYMMDD`` to + plant). The importer has
to read that shape directly, because it is what the "Final Payment (ZRPAYTM from SAP)" upload
hands it, and because the amount it stores is what AI eligibility is measured against.
"""

from __future__ import annotations

import datetime
import io

import pytest
from decimal import Decimal
from django.core.files.base import ContentFile
from openpyxl import Workbook

from apps.accounts.models import Role, User
from apps.masterdata import tasks
from apps.masterdata.models import DataUploadLog, MemberProcurement

pytestmark = pytest.mark.django_db

# The SAP columns, in the ZRPAYTM order (trimmed to the ones the importer reads).
HEADERS = [
    "Plant", "Name", "PP Code", "PP Name", "Milk Producer Code",
    "Key", "Current Cycle Qty", "Gross Value",
]


@pytest.fixture
def uploader(db):
    return User.objects.create_user(
        username="zrpaytm-uploader",
        password="a-long-enough-password",
        full_name="Uploader",
        role=Role.ADMIN,
    )


def _zrpaytm_upload(member, uploader, *, is_final=False):
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(HEADERS)
    sheet.append([
        "2021", "DURJANPURGHAT", "021101", "ANBHULA", member.member_code,
        "20261021202610312021", "436.84", "22643.39",
    ])
    stream = io.BytesIO()
    workbook.save(stream)
    stream.seek(0)

    upload = DataUploadLog.objects.create(
        upload_type=DataUploadLog.UploadType.PROCUREMENT,
        is_final_payment=is_final,
        file_name="zrpaytm.xlsx",
        uploaded_by=uploader,
        status=DataUploadLog.Status.QUEUED,
    )
    upload.file.save("zrpaytm.xlsx", ContentFile(stream.getvalue()), save=True)
    return upload


def test_raw_zrpaytm_sheet_imports(db, member, uploader):
    tasks._import_workbook(_zrpaytm_upload(member, uploader))

    row = MemberProcurement.objects.get(member=member)
    # Dates come off the Key, not a date column; the amount is the Gross Value.
    assert row.from_date == datetime.date(2026, 10, 21)
    assert row.to_date == datetime.date(2026, 10, 31)
    assert row.amount == Decimal("22643.39")
    # The daily/ongoing procurement tile leaves the cycle open.
    assert row.is_final is False


def test_the_final_payment_tile_settles_the_cycle(db, member, uploader):
    # Sent through the Final Payment (ZRPAYTM) path, the same window is marked settled.
    tasks._import_workbook(_zrpaytm_upload(member, uploader, is_final=True))

    row = MemberProcurement.objects.get(member=member)
    assert row.is_final is True


def test_period_from_key_reads_the_window():
    assert tasks._period_from_key("20261021202610312021") == (
        datetime.date(2026, 10, 21),
        datetime.date(2026, 10, 31),
    )
    # A missing or malformed key dates nothing — the row is reported, not guessed at.
    assert tasks._period_from_key("") == (None, None)
    assert tasks._period_from_key("not-a-key") == (None, None)
