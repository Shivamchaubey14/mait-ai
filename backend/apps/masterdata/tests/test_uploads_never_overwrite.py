"""
A master upload inserts. It never overwrites (SRS §6.1.4).

SAP is where a record is born, not the authority on it forever afterwards. By the time a
master is re-uploaded the office has corrected mobile numbers over the phone, fixed spellings
on the Maits screen and moved coverage on Assignment — and an upsert would silently undo all
of it while the file reported a clean import.

These tests are written from the operator's side: make a correction, re-upload the file that
contradicts it, and check the correction survived.
"""

from __future__ import annotations

import pytest

from apps.masterdata.models import MPP, Mait, Member
from apps.masterdata.tasks import (
    CREATED,
    SKIPPED,
    UPDATED,
    ImportContext,
    _insert_member,
    _insert_mpp_and_sahayak,
    _insert_vendor,
)

pytestmark = pytest.mark.django_db


def context(upload_type: str) -> ImportContext:
    ctx = ImportContext(upload_type)
    if upload_type == "member":
        ctx.load_mpp_map()
    ctx.load_existing_keys()
    return ctx


def vendor_row(code="9900000001", name="MAHENDRA", mobile="9876543210", **extra):
    """One row of the vendor export, under headers `columns.VENDOR` actually recognises."""
    return {
        "vendor": code,
        "vendor name": name,
        "contact number": mobile,
        **extra,
    }


#: Sentinel for mpp_row(active=...) meaning "this file has no Active column at all", which is
#: different from an Active column left blank.
NO_ACTIVE_COLUMN = object()


def mpp_row(mpp_code="001302", name="BAROLI", sahayak="ROHIT KUMAR", active="X"):
    row = {
        "mpp code": mpp_code,
        "mppname": name,
        "district code": "048",
        "sahayak vendor": "5500000054",
        "sahayak name": sahayak,
        "mobile no__2": "9876543210",
    }
    if active is not NO_ACTIVE_COLUMN:
        row["active"] = active
    return row


def member_row(code="MEM0001", mpp_code="001302", name="ANITA DEVI", mobile="9876500001"):
    return {
        "member code": code,
        "mpp code": mpp_code,
        "member name": name,
        "mobile no": mobile,
    }


class TestTheMaitRoster:
    """The strongest case: this number is the only way into the app."""

    def test_a_corrected_mobile_survives_a_re_upload(self, db):
        _insert_vendor(vendor_row(mobile="9876543210"), context("mait"))

        # The office rings the Sahayak and fixes the number on the Maits screen.
        mait = Mait.objects.get(sahayak_vendor_code="9900000001")
        assert mait.mobile_no == "9876543210", "the file's own value never landed"
        mait.mobile_no = "9812345678"
        mait.save(update_fields=["mobile_no"])

        outcome = _insert_vendor(vendor_row(mobile="9876543210"), context("mait"))

        mait.refresh_from_db()
        assert outcome == SKIPPED
        assert mait.mobile_no == "9812345678"

    def test_a_blank_mobile_on_file_is_filled_from_the_file(self, db):
        _insert_vendor(vendor_row(mobile=""), context("mait"))
        assert Mait.objects.get(sahayak_vendor_code="9900000001").mobile_no == ""

        outcome = _insert_vendor(vendor_row(mobile="9876543210"), context("mait"))

        assert outcome == UPDATED
        assert Mait.objects.get(sahayak_vendor_code="9900000001").mobile_no == "9876543210"

    def test_a_mobile_another_mait_holds_is_not_copied_in(self, db):
        Mait.objects.create(sahayak_vendor_code="9900000009", name="OTHER", mobile_no="9876543210")
        _insert_vendor(vendor_row(mobile=""), context("mait"))

        _insert_vendor(vendor_row(mobile="9876543210"), context("mait"))

        assert Mait.objects.get(sahayak_vendor_code="9900000001").mobile_no == ""


class TestTheVendorMasterUpdatesWhatSAPOwns:
    """
    A re-upload of the vendor master brings an existing Mait's identity and bank details into
    line with SAP — what the Mait payment report pays against — without erasing anything the
    file leaves blank.
    """

    def test_changed_bank_details_pan_and_name_are_set_on_re_upload(self, db):
        _insert_vendor(
            vendor_row(
                name="MAHENDRA",
                **{"bank account": "111", "bank key": "SBIN0000001", "pan number": "AAAAA1111A"},
            ),
            context("mait"),
        )

        outcome = _insert_vendor(
            vendor_row(
                name="Mahendra Pratappal",
                **{
                    "bank account": "37840100018691",
                    "bank key": "barb0badjau",
                    "pan number": "butpp4931k",
                },
            ),
            context("mait"),
        )

        mait = Mait.objects.get(sahayak_vendor_code="9900000001")
        assert outcome == UPDATED
        assert mait.name == "Mahendra Pratappal"
        assert mait.bank_account_no == "37840100018691"
        assert mait.ifsc_code == "BARB0BADJAU"
        assert mait.pan_no == "BUTPP4931K"

    def test_an_unchanged_row_is_a_skip(self, db):
        _insert_vendor(vendor_row(**{"pan number": "BUTPP4931K"}), context("mait"))

        outcome = _insert_vendor(vendor_row(**{"pan number": "BUTPP4931K"}), context("mait"))

        assert outcome == SKIPPED

    def test_a_blank_cell_never_erases_what_is_on_file(self, db):
        _insert_vendor(vendor_row(**{"pan number": "BUTPP4931K"}), context("mait"))

        _insert_vendor(vendor_row(**{"pan number": ""}), context("mait"))

        assert Mait.objects.get(sahayak_vendor_code="9900000001").pan_no == "BUTPP4931K"

    def test_the_headless_pan_column_of_the_export_is_read(self, db):
        """EXPORT_*.xlsx: column S holds the PAN under an empty header cell."""
        _insert_vendor(vendor_row(), context("mait"))
        assert Mait.objects.get(sahayak_vendor_code="9900000001").pan_no == ""

        outcome = _insert_vendor(
            vendor_row(**{"account holder": "MAHENDRA", "__unnamed_19": "BUTPP4931K"}),
            context("mait"),
        )

        assert outcome == UPDATED
        assert Mait.objects.get(sahayak_vendor_code="9900000001").pan_no == "BUTPP4931K"

    def test_the_export_as_sap_ships_it_imports_pan_end_to_end(self, db, tmp_path):
        """The real header row, blank PAN heading included, through the full importer."""
        import openpyxl

        from apps.masterdata.tasks import _detect_header, _iter_rows

        headers = [
            "VENDOR", "VENDOR NAME", "ACCOUNT GROUP", "SEARCH TERM 1", "SEARCH TERM 2",
            "ADDRESS", "CITY", "COUNTRY", "CONTACT PERSON", "CONTACT NO", "EMAIL",
            "COMPANY CODE", "G/L ACCOUNT", "PAYMENT TERMS", "PAYMENT METHOD", "BANK KEY",
            "BANK ACCOUNT", "ACCOUNT HOLDER", "", "GST NUMBER", "INCOTERM", "INCOTERM_LOC",
            "BLOCKED", "CREATED BY", "CREATED ON", "CHANGED ON", "MSME",
        ]  # fmt: skip
        values = [
            "9900000000", "Mahandra Pratappal", "ZMAI", "MAHANDRA", "", "RATASI", "JAUNPUR",
            "IN", "Mahandra Pratappal", "9792222552", "", "1000", "0001510070", "0001", "YZ",
            "BARB0BADJAU", "37840100018691", "MAHANDRA PRATAPPAL", "BUTPP4931K", "", "EXW",
            "EX Works", "", "SFIN02", "", "", "",
        ]  # fmt: skip
        book = openpyxl.Workbook()
        book.active.append(headers)
        book.active.append(values)

        index, found = _detect_header(book.active, "mait")
        for _, row in _iter_rows(book.active, index, found):
            _insert_vendor(row, context("mait"))

        mait = Mait.objects.get(sahayak_vendor_code="9900000000")
        assert mait.pan_no == "BUTPP4931K"
        assert mait.bank_account_no == "37840100018691"
        assert mait.ifsc_code == "BARB0BADJAU"
        assert mait.mobile_no == "9792222552"

    def test_a_deactivated_mait_is_not_quietly_reactivated(self, db):
        """
        Retiring a record is a decision somebody made on a screen.

        The old importer set `is_active=True` on every row it touched, so the next upload of
        the same export brought every retired Sahayak back onto the roster.
        """
        _insert_vendor(vendor_row(), context("mait"))
        Mait.objects.filter(sahayak_vendor_code="9900000001").update(is_active=False)

        _insert_vendor(vendor_row(), context("mait"))

        assert Mait.objects.get(sahayak_vendor_code="9900000001").is_active is False

    def test_a_genuinely_new_vendor_is_still_added(self, db):
        _insert_vendor(vendor_row(code="9900000001"), context("mait"))

        outcome = _insert_vendor(vendor_row(code="9900000002", name="SURESH"), context("mait"))

        assert outcome == CREATED
        assert Mait.objects.count() == 2


class TestCollectionPoints:
    def test_an_existing_mpp_is_left_exactly_as_it_was(self, db):
        _insert_mpp_and_sahayak(mpp_row(name="BAROLI"), context("mpp"))

        outcome = _insert_mpp_and_sahayak(
            mpp_row(name="BAROLI EAST", sahayak="SOMEONE ELSE"), context("mpp")
        )

        mpp = MPP.objects.get(mpp_code="001302")
        assert outcome == SKIPPED
        assert mpp.mpp_name == "BAROLI"
        assert mpp.sahayak_name == "ROHIT KUMAR"

    def test_a_new_collection_point_is_added(self, db):
        _insert_mpp_and_sahayak(mpp_row(mpp_code="001302"), context("mpp"))

        outcome = _insert_mpp_and_sahayak(mpp_row(mpp_code="001308"), context("mpp"))

        assert outcome == CREATED
        assert MPP.objects.count() == 2

    def test_a_cleared_active_flag_deactivates_on_re_upload(self, db):
        """
        The one field the office re-runs this master to change. It was imported active (`X`);
        SAP later clears the X, and the re-upload must carry that across.
        """
        _insert_mpp_and_sahayak(mpp_row(active="X"), context("mpp"))
        assert MPP.objects.get(mpp_code="001302").is_active is True

        outcome = _insert_mpp_and_sahayak(mpp_row(active=""), context("mpp"))

        assert outcome == UPDATED
        assert MPP.objects.get(mpp_code="001302").is_active is False

    def test_a_restored_active_flag_reactivates_on_re_upload(self, db):
        """And the other direction: a point SAP marks active again comes back on re-upload."""
        _insert_mpp_and_sahayak(mpp_row(active=""), context("mpp"))
        assert MPP.objects.get(mpp_code="001302").is_active is False

        outcome = _insert_mpp_and_sahayak(mpp_row(active="X"), context("mpp"))

        assert outcome == UPDATED
        assert MPP.objects.get(mpp_code="001302").is_active is True

    def test_reconciling_active_leaves_every_other_field_alone(self, db):
        """Only the Active flag is reconciled — a screen-corrected name still survives."""
        _insert_mpp_and_sahayak(mpp_row(name="BAROLI", active="X"), context("mpp"))
        MPP.objects.filter(mpp_code="001302").update(mpp_name="Baroli (corrected)")

        outcome = _insert_mpp_and_sahayak(
            mpp_row(name="BAROLI EAST", sahayak="SOMEONE ELSE", active=""), context("mpp")
        )

        mpp = MPP.objects.get(mpp_code="001302")
        assert outcome == UPDATED
        assert mpp.is_active is False  # the Active flag was reconciled
        assert mpp.mpp_name == "Baroli (corrected)"  # the screen correction was not
        assert mpp.sahayak_name == "ROHIT KUMAR"

    def test_an_unchanged_active_flag_is_still_a_skip(self, db):
        """A re-upload that changes nothing is a skip, not a spurious write."""
        _insert_mpp_and_sahayak(mpp_row(active="X"), context("mpp"))

        outcome = _insert_mpp_and_sahayak(mpp_row(active="X"), context("mpp"))

        assert outcome == SKIPPED

    def test_a_file_without_an_active_column_never_deactivates(self, db):
        """
        The guard that makes this safe: a sheet that simply omits the Active column must not
        read as "every point blank" and retire the whole network on re-upload.
        """
        _insert_mpp_and_sahayak(mpp_row(active="X"), context("mpp"))
        assert MPP.objects.get(mpp_code="001302").is_active is True

        outcome = _insert_mpp_and_sahayak(
            mpp_row(active=NO_ACTIVE_COLUMN), context("mpp")
        )

        assert outcome == SKIPPED
        assert MPP.objects.get(mpp_code="001302").is_active is True


class TestMembers:
    @pytest.fixture
    def collection_point(self, db):
        return MPP.objects.create(mpp_code="001302", mpp_name="BAROLI", district_code="048")

    def test_an_existing_member_is_not_rewritten(self, collection_point):
        _insert_member(member_row(name="ANITA DEVI"), context("member"))
        Member.objects.filter(member_code="MEM0001").update(mobile_no="9812345678")

        outcome = _insert_member(
            member_row(name="ANITA D.", mobile="9876500001"), context("member")
        )

        member = Member.objects.get(member_code="MEM0001")
        assert outcome == SKIPPED
        assert member.member_name == "ANITA DEVI"
        assert member.mobile_no == "9812345678"

    def test_a_new_member_is_added(self, collection_point):
        _insert_member(member_row(code="MEM0001"), context("member"))

        outcome = _insert_member(member_row(code="MEM0002", name="RUBI"), context("member"))

        assert outcome == CREATED
        assert Member.objects.count() == 2

    def test_a_broken_file_is_still_reported_on_a_re_upload(self, collection_point):
        """
        The collection point is resolved before the skip is decided.

        Otherwise a re-upload of a file naming an MPP that does not exist would report a clean
        run — every row skipped — and nobody would find out the file was wrong.
        """
        _insert_member(member_row(code="MEM0001"), context("member"))

        with pytest.raises(ValueError, match="not found"):
            _insert_member(member_row(code="MEM0001", mpp_code="999999"), context("member"))


class TestConcurrency:
    """
    The key set is a snapshot. What it cannot see is caught by the unique constraint.

    This is the case that matters when a master is uploaded in the middle of a working day:
    a record created after the run began — an admin activating a Mait, a second import — must
    read as "already on record", not as a crash and not as a failed row.
    """

    def test_a_record_created_after_the_run_began_is_reconciled_not_failed(self, db):
        ctx = context("mait")  # snapshot taken here: empty

        Mait.objects.create(
            sahayak_vendor_code="9900000001", name="ARRIVED MEANWHILE", mobile_no="9812345678"
        )

        outcome = _insert_vendor(vendor_row(code="9900000001", name="FROM THE FILE"), ctx)

        # Caught by the unique constraint, then brought into line like any existing record —
        # the vendor master's name is SAP's — and the mobile on file is still left alone.
        mait = Mait.objects.get(sahayak_vendor_code="9900000001")
        assert outcome == UPDATED
        assert mait.name == "FROM THE FILE"
        assert mait.mobile_no == "9812345678"
        assert Mait.objects.count() == 1

    def test_the_row_it_lost_the_race_to_is_left_intact(self, db):
        ctx = context("member")
        MPP.objects.create(mpp_code="001302", mpp_name="BAROLI", district_code="048")
        ctx.load_mpp_map()
        Member.objects.create(
            member_code="MEM0001", mpp=MPP.objects.get(mpp_code="001302"), member_name="THEIRS"
        )

        outcome = _insert_member(member_row(code="MEM0001", name="MINE"), ctx)

        assert outcome == SKIPPED
        assert Member.objects.get(member_code="MEM0001").member_name == "THEIRS"
