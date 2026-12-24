"""
SAP master-data import (SRS §6.1).

The Member Master is ~105,000 rows across 54 columns in a ~28 MB workbook, so this runs as a
Celery job with progress reporting and never inline on a request (SRS §6.1.6).

Four behaviours matter and are easy to get wrong:

* **Header detection.** ``Member.xlsx`` opens with four title rows and a blank line; the real
  header is row 6. The first row cannot be assumed (SRS §6.1.2).
* **Insert by natural key, never overwrite.** Re-uploading last month's file adds whatever is
  new and leaves every record already on file exactly as it is (SRS §6.1.3). SAP is where a
  record is born, not the authority on it forever afterwards: by the time a master is uploaded
  again the office has corrected mobile numbers over the phone and fixed spellings on screen,
  and an upsert would silently undo that while reporting a clean import. The assignment sheet
  is the one exception, because changing an existing record is the only thing it does.
* **Safe to run mid-shift.** Nothing existing is written, so an import takes no locks on the
  rows Maits are reading, and each row commits in its own savepoint rather than one long
  transaction.
* **Partial success.** Invalid rows are skipped and reported; valid rows still commit
  (SRS §6.1.4). Rejecting 105k rows because twelve have a malformed mobile number would make
  the feature unusable.
* **Streamed reading.** ``read_only=True`` keeps openpyxl from materialising the whole
  workbook, which is the difference between a few hundred MB of memory and a killed worker.

Column spellings live in ``columns.py`` — see the notes there on the duplicate ``Mobile No``
in ``Sahyak.xlsx`` and SAP's *Tahsil* spelling.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Iterator
from decimal import Decimal, InvalidOperation
from typing import Any

from celery import shared_task
from django.db import IntegrityError, transaction
from django.utils import timezone
from openpyxl import load_workbook

from . import columns as cols
from .models import MAX_ERRORS_STORED, MPP, DataUploadLog, Mait, Member, MemberProcurement
from .phone import normalise_mobile
from .snapshots import store_snapshot

logger = logging.getLogger(__name__)

#: What one row did, so the run can report inserts and no-ops apart from failures.
CREATED = "created"
SKIPPED = "skipped"
#: A row that matched an existing record but carried a changed value in one of the few fields
#: a handler reconciles on re-upload (today: an MPP's Active flag). It is a write, so it counts
#: as a success, not a skip.
UPDATED = "updated"

CHUNK_SIZE = 1000
# Rows between progress writes. Smaller than a chunk on purpose: the chunk size is a
# transaction decision and one write per thousand rows is not a progress bar.
PROGRESS_EVERY = 100
HEADER_SEARCH_ROWS = 15  # Member.xlsx puts its header on row 6

REQUIRED_COLUMNS: dict[str, tuple[str, ...]] = {
    DataUploadLog.UploadType.MEMBER: cols.REQUIRED_MEMBER,
    DataUploadLog.UploadType.MPP: cols.REQUIRED_MPP,
    DataUploadLog.UploadType.MAIT: cols.REQUIRED_VENDOR,
    DataUploadLog.UploadType.ASSIGNMENT: cols.REQUIRED_ASSIGNMENT,
    DataUploadLog.UploadType.PROCUREMENT: cols.REQUIRED_PROCUREMENT,
}


@shared_task(bind=True, name="apps.masterdata.tasks.process_master_upload")
def process_master_upload(self, upload_id: int) -> dict[str, int]:
    """Parse, validate and upsert one uploaded SAP workbook."""
    upload = DataUploadLog.objects.get(pk=upload_id)
    upload.status = DataUploadLog.Status.PROCESSING
    upload.celery_task_id = self.request.id or ""
    upload.started_at = timezone.now()
    upload.save(update_fields=["status", "celery_task_id", "started_at", "updated_at"])

    try:
        result = _import_workbook(upload)
    except Exception as exc:
        logger.exception("Master upload %s failed", upload_id)
        upload.status = DataUploadLog.Status.FAILED
        upload.error_report = [{"row": None, "error": str(exc)[:500]}]
        upload.finished_at = timezone.now()
        upload.save(update_fields=["status", "error_report", "finished_at", "updated_at"])
        raise

    upload.status = (
        DataUploadLog.Status.COMPLETED_WITH_ERRORS
        if upload.failed_rows
        else DataUploadLog.Status.COMPLETED
    )
    upload.finished_at = timezone.now()
    upload.save(update_fields=["status", "finished_at", "updated_at"])

    _warm_snapshot(upload)
    return result


def _warm_snapshot(upload: DataUploadLog) -> None:
    """
    Build the downloadable copy now, while nobody is waiting for it.

    The portal hands a master back as a locked, formatted workbook, and rebuilding the Member
    master measures at 165 seconds. Done on demand that is a request held open for most of
    three minutes — fine on a development machine and a proxy timeout in front of nginx. Done
    here it costs a fraction of an import that already ran for fifteen minutes, and every
    download afterwards is a file read.

    Never fatal. The import is the job; the copy is a convenience, and an admin who cannot
    download a spreadsheet is in a better position than one whose 105,000-row import is
    reported as failed because a spreadsheet could not be written. The download path rebuilds
    on demand anyway, so a failure here costs time and nothing else.
    """
    if upload.upload_type in (
        DataUploadLog.UploadType.ASSIGNMENT,
        DataUploadLog.UploadType.PROCUREMENT,
    ):
        # Not an identity master: the assignment sheet has its own round-trip download, and the
        # procurement report is periodic data nobody downloads a formatted copy of. The snapshot
        # builder only knows the three masters, so neither belongs here.
        return

    try:
        store_snapshot(upload)
    except Exception:
        logger.exception("Could not pre-build the downloadable copy of upload %s", upload.id)


class ImportContext:
    """
    Per-run state shared across rows.

    The MPP lookup is cached because resolving it per row costs one query per member, and
    there are 105,000 of them against a table of only ~3,100 — the whole map fits in memory
    many times over.

    ``on_record`` is the same idea applied to the question every row now has to answer: does
    this record already exist? Read once as a set of natural keys, so deciding to skip a row
    costs no query and — the point of the exercise — takes no lock on the row being skipped.
    The Member master is the largest of them at ~105,000 short strings.

    ``seen_keys`` catches a natural key appearing twice *within one file*. The real Member
    export contains 50 such duplicates; flagging them turns a silent no-op into a reported row
    (SRS §6.1.4).
    """

    def __init__(self, upload_type: str = "") -> None:
        self.mpp_ids: dict[str, int] = {}
        # member_code → id, for the procurement report, which keys each row to a member.
        self.member_ids: dict[str, int] = {}
        # The upload a procurement row is stamped with, so a period traces to its file.
        self.source_upload_id: int | None = None
        self.seen_keys: set[str] = set()
        self.on_record: set[str] = set()
        # Members whose number the office set, with that number — the few hundred a master
        # upload must never take back, and whose disagreeing rows it counts as kept.
        self.office_mobiles: dict[str, str] = {}
        self.kept = 0
        # Carried so a rejected row can be reported with the cells that identify it, which
        # differ per file — see `columns.IDENTITY`.
        self.upload_type = upload_type

    def load_mpp_map(self) -> None:
        self.mpp_ids = dict(MPP.objects.values_list("mpp_code", "id"))

    def load_member_map(self) -> None:
        self.member_ids = dict(Member.objects.values_list("member_code", "id"))

    def load_existing_keys(self) -> None:
        """
        Every natural key this file could collide with, read in one query.

        A snapshot, and deliberately not refreshed: a key inserted by somebody else while the
        import runs is caught by the unique constraint instead, which is the only check that
        is actually free of a race. See ``_insert_or_skip``.
        """
        source = {
            DataUploadLog.UploadType.MEMBER: (Member, "member_code"),
            DataUploadLog.UploadType.MPP: (MPP, "mpp_code"),
            DataUploadLog.UploadType.MAIT: (Mait, "sahayak_vendor_code"),
        }.get(self.upload_type)
        if source is None:
            return
        model, field = source
        self.on_record = set(model.objects.values_list(field, flat=True))
        if model is Member:
            self.office_mobiles = dict(
                Member.objects.filter(mobile_source=Member.MobileSource.OFFICE).values_list(
                    "member_code", "mobile_no"
                )
            )

    def check_duplicate(self, key: str) -> None:
        if key in self.seen_keys:
            raise ValueError(f"Duplicate key '{key}' appears more than once in this file.")
        self.seen_keys.add(key)


def _import_workbook(upload: DataUploadLog) -> dict[str, int]:
    # Procurement is not here: it takes its own bulk path below, not the per-row handler loop.
    handler = {
        DataUploadLog.UploadType.MEMBER: _insert_member,
        DataUploadLog.UploadType.MAIT: _insert_vendor,
        DataUploadLog.UploadType.MPP: _insert_mpp_and_sahayak,
        DataUploadLog.UploadType.ASSIGNMENT: _apply_assignment,
    }.get(upload.upload_type)

    context = ImportContext(upload.upload_type)
    if upload.upload_type == DataUploadLog.UploadType.MEMBER:
        context.load_mpp_map()
    if upload.upload_type == DataUploadLog.UploadType.PROCUREMENT:
        context.load_member_map()
        context.source_upload_id = upload.id
    # One query, before any row is read: what is already on record decides every skip, and
    # asking per row would be 105,000 round trips against a table the import is not writing to.
    context.load_existing_keys()

    workbook = load_workbook(upload.file, read_only=True, data_only=True)
    try:
        if upload.upload_type == DataUploadLog.UploadType.PROCUREMENT:
            # Its own fast path — a periodic report is tens of thousands of rows that upsert,
            # and one `update_or_create` per row (a SELECT and a write each, in its own
            # savepoint) crawls. This reads the sheet once and writes it in bulk batches.
            return _import_procurement_fast(upload, workbook, context)
        return _read_and_apply(upload, workbook, handler, context)
    finally:
        # In a `finally` because a read-only workbook holds the file open, and openpyxl's
        # read-only mode leaks the handle if the run does not reach its own close(). On Windows
        # that handle then blocks anything touching the stored file — including deleting it.
        workbook.close()


def _read_and_apply(upload: DataUploadLog, workbook, handler, context) -> dict[str, int]:
    sheet = workbook.active

    header_row_index, headers = _detect_header(sheet, upload.upload_type)
    missing = _missing_columns(REQUIRED_COLUMNS[upload.upload_type], headers)
    if missing:
        # SRS §6.1.2 — reject the whole file, and say what was actually found so the fix is
        # obvious rather than a guessing game.
        found = ", ".join(sorted(h for h in headers if not cols.is_unnamed(h))[:25])
        raise ValueError(f"Required column(s) missing: {', '.join(missing)}. Found: {found}")

    # The bar has to have something to be a fraction of. `progress_percent` is
    # processed/total_rows and total_rows was only written once the import had finished, so
    # every upload — including the 105k-row Member master — reported 0% for its entire run and
    # then jumped to 100% when there was nothing left to wait for. The sheet's own declared
    # dimension is an estimate, which is all a bar needs; the exact count is written at the end
    # as before. Some writers omit the dimension, and then there is simply no estimate to give.
    declared_rows = max(0, (sheet.max_row or 0) - header_row_index)
    if declared_rows:
        DataUploadLog.objects.filter(pk=upload.pk).update(
            total_rows=declared_rows, updated_at=timezone.now()
        )

    errors: list[dict[str, Any]] = []
    success = skipped = failed = processed = 0
    batch: list[dict[str, Any]] = []

    for row_number, row in _iter_rows(sheet, header_row_index, headers):
        processed += 1
        batch.append({"row_number": row_number, "data": row})

        if len(batch) >= CHUNK_SIZE:
            ok, same, bad = _commit_batch(batch, handler, errors, context)
            success += ok
            skipped += same
            failed += bad
            batch = []
            _report_progress(upload, processed, success, skipped, failed)
        elif processed % PROGRESS_EVERY == 0:
            # Reading runs ahead of applying by up to one chunk, which is exactly what the two
            # stage tiles say it does. Without this, a file of a thousand rows commits once —
            # at the end — and the bar has nothing to report until there is nothing left to
            # wait for, which is the state the operator described as "stuck at 0%".
            _report_progress(upload, processed, success, skipped, failed)

    if batch:
        ok, same, bad = _commit_batch(batch, handler, errors, context)
        success += ok
        skipped += same
        failed += bad

    upload.total_rows = processed
    upload.processed_rows = processed
    upload.success_rows = success
    upload.skipped_rows = skipped
    upload.kept_rows = context.kept
    upload.failed_rows = failed
    upload.error_report = errors[:MAX_ERRORS_STORED]
    upload.save(
        update_fields=[
            "total_rows",
            "processed_rows",
            "success_rows",
            "skipped_rows",
            "kept_rows",
            "failed_rows",
            "error_report",
            "updated_at",
        ]
    )
    logger.info(
        "Upload %s finished: %s added, %s already on record, %s failed of %s",
        upload.id,
        success,
        skipped,
        failed,
        processed,
    )
    return {"total": processed, "success": success, "skipped": skipped, "failed": failed}


def _missing_columns(required, headers) -> list[str]:
    """
    Which required columns the sheet does not have.

    An entry may be a nested tuple, meaning any one of those spellings satisfies it: the same
    export has shipped with different header sets, and demanding every alias would reject both
    versions of a file that is perfectly readable.
    """
    present = set(headers)
    missing = []
    for entry in required:
        options = (entry,) if isinstance(entry, str) else entry
        if not present.intersection(options):
            missing.append(" or ".join(options))
    return sorted(missing)


def _commit_batch(batch, handler, errors, context: ImportContext) -> tuple[int, int, int]:
    """
    Commit one chunk.

    Each row gets its own savepoint so a single bad row cannot roll back the other 999.
    That is what makes partial success work (SRS §6.1.4).

    A row whose record is already on file is neither a success nor a failure — it is a row the
    upload deliberately did nothing with, and counting it either way would misreport the run.
    A re-upload of an unchanged master is 105,000 skips, no errors, and nothing written. A row
    that reconciled a field on an existing record (an MPP's Active flag) did write, so it counts
    as a success, not a skip.
    """
    ok = skipped = bad = 0
    for item in batch:
        try:
            with transaction.atomic():
                outcome = handler(item["data"], context)
            if outcome == SKIPPED:
                skipped += 1
            else:
                ok += 1
        except Exception as exc:
            bad += 1
            if len(errors) < MAX_ERRORS_STORED:
                errors.append(
                    {
                        "row": item["row_number"],
                        "error": str(exc)[:300],
                        # Read off the row that failed, not looked up afterwards: the record
                        # was rejected, so there is nothing in the database to look up. This is
                        # the only place the operator's own values still exist.
                        "fields": cols.identity_of(item["data"], context.upload_type),
                    }
                )
    return ok, skipped, bad


def _report_progress(
    upload: DataUploadLog, processed: int, success: int, skipped: int, failed: int
) -> None:
    """Update the counters the progress endpoint polls (SRS §6.1.6)."""
    DataUploadLog.objects.filter(pk=upload.pk).update(
        processed_rows=processed,
        success_rows=success,
        skipped_rows=skipped,
        failed_rows=failed,
        updated_at=timezone.now(),
    )


def _detect_header(sheet, upload_type: str) -> tuple[int, list[str]]:
    """
    Find the header row (SRS §6.1.2).

    ``Member.xlsx`` carries a company name, a description, a status line, a member count and
    a blank row before the real header on row 6, so the first row cannot be assumed.

    The header is the first row within the search window containing every required column —
    where a required entry may be a nested tuple of acceptable spellings, so the same export
    is found under either of its header sets.
    """
    required = REQUIRED_COLUMNS[upload_type]
    for index, raw in enumerate(
        sheet.iter_rows(min_row=1, max_row=HEADER_SEARCH_ROWS, values_only=True)
    ):
        headers = cols.build_header_index(raw)
        if not _missing_columns(required, headers):
            return index + 1, headers
    expected = ", ".join(
        entry if isinstance(entry, str) else " or ".join(entry) for entry in required
    )
    raise ValueError(
        f"Could not locate a header row in the first {HEADER_SEARCH_ROWS} rows. "
        f"Expected column(s): {expected}."
    )


def _iter_rows(sheet, header_row_index: int, headers: list[str]) -> Iterator[tuple[int, dict]]:
    """Yield (row_number, {normalised_column: value}) for each non-empty row below the header."""
    for offset, row in enumerate(sheet.iter_rows(min_row=header_row_index + 1, values_only=True)):
        if row is None or all(cell in (None, "") for cell in row):
            continue
        yield header_row_index + 1 + offset, dict(zip(headers, row, strict=False))


# --------------------------------------------------------------------------------------
# Value coercion
# --------------------------------------------------------------------------------------


def _clean(value) -> str:
    if value in (None, "", "None"):
        return ""
    text = str(value).strip()
    # openpyxl hands numeric-looking codes back as floats; "001301.0" is not an MPP code.
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    return text


def _mobile(value) -> str:
    """Normalise an Indian mobile number — the one rule the office's own edits use too."""
    return normalise_mobile(_clean(value))


def _int_or_none(value) -> int | None:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None


def _date_or_none(value):
    """
    Parse a SAP date.

    9999-12-31 is SAP's "no end date" sentinel and is stored as NULL — a real date that far
    out would distort any range query it landed in.
    """
    if value in (None, "", "None"):
        return None
    if isinstance(value, dt.datetime):
        parsed = value.date()
    elif isinstance(value, dt.date):
        parsed = value
    else:
        text = str(value).strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%Y", "%Y%m%d"):
            try:
                parsed = dt.datetime.strptime(text, fmt).date()
                break
            except ValueError:
                continue
        else:
            return None
    return None if parsed.year >= 9999 else parsed


def _is_active(value) -> bool:
    """SAP marks an active row with 'X'; the Member export uses 'Yes'."""
    return _clean(value).lower() in ("x", "yes", "true", "1", "active", "y")


def _decimal(value) -> Decimal:
    """A money/quantity cell as a Decimal, or zero for a blank or unparseable one."""
    text = _clean(value)
    if not text:
        return Decimal("0")
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return Decimal("0")


# --------------------------------------------------------------------------------------
# Per-type upserts
# --------------------------------------------------------------------------------------


def _insert_or_skip(
    model, key_field: str, key: str, context: ImportContext, *, reconcile=None, **fields
) -> str:
    """
    Create the record, or leave the existing one as it is bar the reconciled fields.

    **A master upload inserts. It never overwrites.** SAP is where a record is born, not the
    authority on it forever afterwards: by the time a master is re-uploaded the office has
    corrected mobile numbers over the phone, fixed spellings on the Maits screen and moved
    coverage on Assignment. An upsert would silently undo all of it, and nothing on any screen
    would say a correction had been reverted — the file simply looked like it had imported
    cleanly. Re-uploading a master is now additive, so it is safe to do at any time, including
    in the middle of a working day.

    ``reconcile`` is the controlled exception: the fields a caller wants brought into line with
    the file even on an existing record — an MPP's ``is_active`` flag (``_insert_mpp_and_sahayak``),
    and a Mait's identity and bank details from the vendor master (``_insert_vendor``). A dict,
    or a callable given the locked record that returns one. Only those fields are touched;
    everything else the office may have fixed on a screen is still left alone.

    The in-memory check answers almost every row. The ``IntegrityError`` behind it is the one
    that cannot race: the key set is a snapshot taken when the run began, and a record created
    by somebody else since — an admin activating a Mait, a second import — is caught by the
    unique constraint instead. Its own savepoint, because a failed statement poisons the
    transaction it ran in and the caller has more rows to commit.
    """
    if key in context.on_record:
        return _reconcile_fields(model, key_field, key, reconcile)
    try:
        with transaction.atomic():
            model.objects.create(**{key_field: key}, **fields)
    except IntegrityError:
        context.on_record.add(key)
        return _reconcile_fields(model, key_field, key, reconcile)
    context.on_record.add(key)
    return CREATED


def _reconcile_fields(model, key_field: str, key: str, reconcile) -> str:
    """
    Bring an existing record's named fields into line with the file, and nothing else.

    This is the single, deliberate crack in the insert-only rule (see ``_insert_or_skip``). It
    exists because the office re-runs the MPP master for exactly one reason — a collection
    point's Active flag changed in SAP — and skipping the row outright left that change with
    nowhere to land. The row is locked and re-read before the write so a screen edit made since
    the run began is not clobbered, and nothing is written unless a value actually differs.

    Only a file that passes a ``reconcile`` set pays for the lock: the MPP master, ~3,110 rows.
    The 105,000-row Member master passes none, so deciding to skip it still costs no query and
    takes no lock — the property the insert-only design was built around.
    """
    if not reconcile:
        return SKIPPED
    obj = model.objects.select_for_update().filter(**{key_field: key}).first()
    if obj is None:  # deleted between the snapshot and now; nothing to reconcile
        return SKIPPED
    if callable(reconcile):
        # Some fields can only be judged against the record itself — a Mait's mobile is left
        # alone once it is their sign-in. The caller decides, on the freshly locked row.
        reconcile = reconcile(obj)
        if not reconcile:
            return SKIPPED
    changed = [name for name, value in reconcile.items() if getattr(obj, name) != value]
    if not changed:
        return SKIPPED
    for name in changed:
        setattr(obj, name, reconcile[name])
    obj.save(update_fields=changed)
    return UPDATED


def _insert_mpp_and_sahayak(row: dict, context: ImportContext) -> str:
    """
    Insert one row of ``Sahyak.xlsx``, or leave the collection point alone.

    **This file is MPP data. It does not define Maits.**

    It used to. Each row carries an MPP and the Sahayak who staffs it, and the Sahayak column
    was turned into a ``Mait`` record — which produced one pseudo-Mait per village, 3,110 of
    them, each "covering" exactly one MPP. They are not Maits. A Sahayak runs a single
    collection point and takes the milk in; a Mait is the AI technician who covers many of
    them, and the real roster is the ZMAI vendor export (SRS §18.2, now settled).

    So the Sahayak is kept here as what it is — the contact for this collection point — and
    ``mait`` is deliberately absent from the fields below. Coverage is assigned from the
    assignment sheet (SRS §6.2.2), and a master refresh must not silently undo it.
    """
    mpp_code = _clean(cols.pick(row, *cols.MPP["mpp_code"]))
    if not mpp_code:
        raise ValueError("MPP Code is blank.")

    # The office re-runs this master for one reason: a point's Active flag changed in SAP (an
    # `X` added or cleared). That column — and only that column — is reconciled onto an MPP
    # already on file. It is reconciled only when the file actually carries an Active column,
    # so a sheet that happens to omit it can never read as "all blank" and deactivate the lot.
    reconcile = None
    if any(alias in row for alias in cols.MPP["is_active"]):
        reconcile = {"is_active": _is_active(cols.pick(row, *cols.MPP["is_active"]))}

    return _insert_or_skip(
        MPP,
        "mpp_code",
        mpp_code,
        context,
        reconcile=reconcile,
        **{
            "plant_code": _clean(cols.pick(row, *cols.MPP["plant_code"])),
            "plant_name": _clean(cols.pick(row, *cols.MPP["plant_name"])),
            "mpp_name": _clean(cols.pick(row, *cols.MPP["mpp_name"])),
            "mpp_category": _clean(cols.pick(row, *cols.MPP["mpp_category"])),
            "mpp_sub_category": _clean(cols.pick(row, *cols.MPP["mpp_sub_category"])),
            "state_code": _clean(cols.pick(row, *cols.MPP["state_code"])),
            "district_code": _clean(cols.pick(row, *cols.MPP["district_code"])),
            "tehsil_code": _clean(cols.pick(row, *cols.MPP["tehsil_code"])),
            "panchayat_code": _clean(cols.pick(row, *cols.MPP["panchayat_code"])),
            "village_code": _clean(cols.pick(row, *cols.MPP["village_code"])),
            "hamlet_code": _clean(cols.pick(row, *cols.MPP["hamlet_code"])),
            "mobile_no": _mobile(cols.pick(row, *cols.MPP["mobile_no"])),
            "address_line": _clean(cols.pick(row, *cols.MPP["address_line"])),
            "is_active": _is_active(cols.pick(row, *cols.MPP["is_active"])),
            "start_date": _date_or_none(cols.pick(row, *cols.MPP["start_date"])),
            "end_date": _date_or_none(cols.pick(row, *cols.MPP["end_date"])),
            "revival_date": _date_or_none(cols.pick(row, *cols.MPP["revival_date"])),
            # The person at the collection point, recorded as a contact and nothing more.
            "sahayak_vendor_code": _clean(cols.pick(row, *cols.SAHAYAK["sahayak_vendor_code"])),
            "sahayak_name": _clean(cols.pick(row, *cols.SAHAYAK["name"])),
            "sahayak_mobile_no": _mobile(cols.pick(row, *cols.SAHAYAK["mobile_no"])),
        },
    )


def _insert_vendor(row: dict, context: ImportContext) -> str:
    """
    Insert one row of the Mait vendor master, or bring an existing Mait up to date with it.

    This file's vendor key occupies a different number range (9900000000+) from the ``Sahayak
    Vendor`` codes in ``Sahyak.xlsx`` (5500000003+), so rows loaded here link to no MPP —
    coverage is assigned separately, from the assignment sheet (SRS §6.2.2).

    **A re-upload updates.** The vendor master is the office's record of who a Mait is and how
    they are paid — name, PAN, bank account, IFSC, GST — and when one of those changes in SAP the
    Mait payment report must pay the new account, not the one on file from the first import. So
    an existing Mait's fields are reconciled to the file (``_reconcile_fields``), with two limits
    that keep a re-upload safe at any time:

    * **A blank cell never erases.** Only the values the row actually carries are written; a
      column missing from a variant of the export leaves what is on file alone.
    * **A mobile number already on file is left alone.** It is the only channel into the app,
      it is corrected on the Maits screen after a phone call far more often than SAP is, and
      once a Mait activates it is their sign-in identity; a stale number from SAP written over
      it would lock a working Mait out. The file's number only fills a blank, and only when no
      other Mait already holds it.

    The EXPORT_* variant carries the PAN in a column with **no heading**. When no named PAN
    column is present, a headless column whose value is PAN-shaped is used instead
    (``columns.infer_unnamed``) — which is why the PAN column of the payment report was empty.
    """
    vendor_code = _clean(cols.pick(row, *cols.VENDOR["sahayak_vendor_code"]))
    if not vendor_code:
        raise ValueError("Vendor code is blank.")

    pan = _clean(cols.pick(row, *cols.VENDOR["pan_no"])).upper().replace(" ", "")
    if not pan:
        pan = cols.infer_unnamed(row, cols.PAN_PATTERN) or ""

    incoming = {
        "name": _clean(cols.pick(row, *cols.VENDOR["name"])),
        "mobile_no": _mobile(cols.pick(row, *cols.VENDOR["mobile_no"])),
        "pan_no": pan[:12],
        "aadhar_no": _clean(cols.pick(row, *cols.VENDOR["aadhar_no"])),
        "gst_no": _clean(cols.pick(row, *cols.VENDOR["gst_no"]))[:20],
        "bank_account_no": _clean(cols.pick(row, *cols.VENDOR["bank_account_no"])),
        "ifsc_code": _clean(cols.pick(row, *cols.VENDOR["ifsc_code"])).upper()[:15],
    }
    supplied = {field: value for field, value in incoming.items() if value}

    def reconcile(mait: Mait) -> dict:
        fields = dict(supplied)
        mobile = fields.get("mobile_no")
        if mobile and (
            mait.mobile_no or Mait.objects.filter(mobile_no=mobile).exclude(pk=mait.pk).exists()
        ):
            fields.pop("mobile_no")
        return fields

    return _insert_or_skip(
        Mait,
        "sahayak_vendor_code",
        vendor_code,
        context,
        reconcile=reconcile if supplied else None,
        is_active=True,
        **supplied,
    )


def _insert_member(row: dict, context: ImportContext) -> str:
    """
    Insert one row of ``Member.xlsx``, or leave the existing member alone.

    The MPP is resolved before the skip is decided rather than after, so a file naming a
    collection point that does not exist is still reported as the broken file it is — even on
    a re-upload where every row happens to be on record already.
    """
    member_code = _clean(cols.pick(row, *cols.MEMBER["member_code"]))
    if not member_code:
        raise ValueError("Member code is blank.")

    context.check_duplicate(member_code)

    mpp_code = _clean(cols.pick(row, *cols.MEMBER["mpp_code"]))
    mpp_id = context.mpp_ids.get(mpp_code)
    if mpp_id is None:
        # Rejected rather than auto-created: inventing an MPP from a member row would place a
        # member at a collection point that may not exist (SRS §6.1.4).
        raise ValueError(f"MPP '{mpp_code}' not found. Upload the MPP master first.")

    # **An office-set number is never replaced**, and a row that would have replaced it is
    # counted, so the report can say "kept 3 numbers the office set" rather than leave the
    # office wondering whether the file quietly undid their corrections. The insert below
    # already skips every existing member; this is the explicit rule for the one field that
    # decides who receives a payment OTP.
    if member_code in context.office_mobiles:
        from_file = _mobile(cols.pick(row, *cols.MEMBER["mobile_no"]))
        if from_file != context.office_mobiles[member_code]:
            context.kept += 1
        return SKIPPED

    return _insert_or_skip(
        Member,
        "member_code",
        member_code,
        context,
        **{
            "mpp_id": mpp_id,
            "member_name": _clean(cols.pick(row, *cols.MEMBER["member_name"])),
            "father_husband_name": _clean(cols.pick(row, *cols.MEMBER["father_husband_name"])),
            "gender": _clean(cols.pick(row, *cols.MEMBER["gender"]))[:10],
            "age": _int_or_none(cols.pick(row, *cols.MEMBER["age"])),
            "category": _clean(cols.pick(row, *cols.MEMBER["category"]))[:30],
            "education": _clean(cols.pick(row, *cols.MEMBER["education"]))[:50],
            "social_class": _clean(cols.pick(row, *cols.MEMBER["social_class"]))[:30],
            "sap_vendor_code": _clean(cols.pick(row, *cols.MEMBER["sap_vendor_code"]))[:20],
            "form_no": _clean(cols.pick(row, *cols.MEMBER["form_no"]))[:20],
            "folio_no": _clean(cols.pick(row, *cols.MEMBER["folio_no"]))[:20],
            "mobile_no": _mobile(cols.pick(row, *cols.MEMBER["mobile_no"])),
            "aadhar_no": _clean(cols.pick(row, *cols.MEMBER["aadhar_no"])),
            "cattle_holding": _int_or_none(cols.pick(row, *cols.MEMBER["cattle_holding"])),
            "bank_ac_no": _clean(cols.pick(row, *cols.MEMBER["bank_ac_no"])),
            "bank_name": _clean(cols.pick(row, *cols.MEMBER["bank_name"]))[:100],
            "bank_branch": _clean(cols.pick(row, *cols.MEMBER["bank_branch"]))[:100],
            "ifsc_code": _clean(cols.pick(row, *cols.MEMBER["ifsc_code"]))[:15],
            "activation_status": _clean(cols.pick(row, *cols.MEMBER["activation_status"]))[:20],
            "activation_date": _date_or_none(cols.pick(row, *cols.MEMBER["activation_date"])),
            "deactivation_date": _date_or_none(cols.pick(row, *cols.MEMBER["deactivation_date"])),
            "remarks": _clean(cols.pick(row, *cols.MEMBER["remarks"])),
        },
    )


def _apply_assignment(row: dict, context: ImportContext) -> str:
    """
    Apply one row of the assignment workbook.

    **The one upload that does change an existing record, because changing one is its whole
    purpose.** The masters describe records; this file describes a relationship between two of
    them, and an insert-only assignment sheet could never move an MPP from one Mait to another
    — which is the only thing it is for. It is also not a SAP export: the portal hands it out
    already filled with the current mapping, so what comes back is a deliberate edit rather
    than a refresh that happens to contain old values.

    Even here the record itself is left alone. It used to write a Mait's name and mobile from
    this sheet where the cells carried them; it no longer does, for the same reason the vendor
    master no longer does — the number is corrected on the Maits screen, and an assignment
    upload is not the place to put a stale one back.

    This file says one thing: which Mait covers which MPP. An MPP is the village collection
    point a Mait works — it is the area marker the whole app scopes on, so getting a row
    wrong moves a Mait's members, their animals and their permission to record an AI event
    (SRS §6.2.2–6.2.3).

    That is why nothing here creates an MPP. MPPs come from SAP, and a typo in a code must
    read as "no such MPP" rather than quietly bringing a new one into existence for a Mait to
    stare at. A Mait, by contrast, may be created — a genuinely new Sahayak has to be able to
    start somewhere — but only when the row names them, because a bare vendor code with no
    name produces a nameless row nobody can identify afterwards.

    A blank Sahayak column is not a missing value. It is the instruction to unassign, which
    is how an MPP is taken off a Mait who has left.
    """
    mpp_code = _clean(cols.pick(row, *cols.ASSIGNMENT["mpp_code"]))
    if not mpp_code:
        raise ValueError("MPP Code is blank.")

    # One MPP has one Mait, so the same MPP twice in a file is a contradiction rather than a
    # repeat: the later row would silently win and the count would look clean.
    context.check_duplicate(mpp_code)

    try:
        mpp = MPP.objects.get(mpp_code=mpp_code)
    except MPP.DoesNotExist:
        raise ValueError(
            f"No MPP with code '{mpp_code}'. MPPs come from the SAP master — check the code, "
            "or upload the MPP master first."
        ) from None

    vendor_code = _clean(cols.pick(row, *cols.ASSIGNMENT["sahayak_vendor_code"]))
    if not vendor_code:
        mpp.mait = None
        mpp.save(update_fields=["mait", "updated_at"])
        return CREATED

    name = _clean(cols.pick(row, *cols.ASSIGNMENT["name"]))
    mobile = _mobile(cols.pick(row, *cols.ASSIGNMENT["mobile_no"]))
    raw_mobile = _clean(cols.pick(row, *cols.ASSIGNMENT["mobile_no"]))

    # Salvaged or refused, never guessed: this number is the Mait's only way into the app and
    # the channel their OTP goes to, so a value we could not parse is an error rather than a
    # silent blank (SRS §6.5).
    if raw_mobile and not mobile:
        raise ValueError(f"'{raw_mobile}' is not a usable Indian mobile number.")

    mait = Mait.objects.filter(sahayak_vendor_code=vendor_code).first()
    if mait is not None and not mait.is_active:
        # Almost always a Sahayak code pasted in from the MPP master. Those are the people who
        # staff a collection point, not the Maits who cover it, and they were retired for
        # exactly that reason — assigning to one gives the MPP to nobody who can work it.
        raise ValueError(
            f"'{vendor_code}' is a retired record ({mait.name}) and cannot be given an MPP. "
            "Use a code from the current Mait roster."
        )
    if mait is None:
        if not name:
            raise ValueError(
                f"Vendor code '{vendor_code}' is not on record, and the row gives no name "
                "to create them with."
            )
        mait = Mait.objects.create(
            sahayak_vendor_code=vendor_code,
            name=name,
            mobile_no=mobile,
            is_active=True,
        )
    # An existing Mait is read, never written. The name and mobile in this sheet are there to
    # identify who a code belongs to and to create one who is genuinely new; they are not an
    # instruction to correct a record the office may have corrected already.

    mpp.mait = mait
    mpp.save(update_fields=["mait", "updated_at"])
    return CREATED


#: Rows per bulk upsert statement. Each becomes one INSERT ... ON DUPLICATE KEY UPDATE.
PROCUREMENT_BATCH = 1000


def _period_from_key(value) -> tuple:
    """Pull ``(from_date, to_date)`` out of the SAP procurement ``Key``.

    The raw ZRPAYTM export has no date columns of its own — it packs the window and the plant
    into one key, ``YYYYMMDD`` (from) + ``YYYYMMDD`` (to) + plant code
    (e.g. ``20261021`` ``20261031`` ``2021``). This reads the two dates off the front of it, and
    is only consulted when the sheet carries no from/to columns. ``(None, None)`` for a missing
    or malformed key, so the row is reported rather than dated by guesswork.
    """
    key = _clean(value)
    if len(key) < 16 or not key[:16].isdigit():
        return None, None
    try:
        start = dt.datetime.strptime(key[:8], "%Y%m%d").date()
        end = dt.datetime.strptime(key[8:16], "%Y%m%d").date()
    except ValueError:
        return None, None
    return start, end


def _import_procurement_fast(upload: DataUploadLog, workbook, context: ImportContext) -> dict:
    """
    Import the MemberWiseProcurementReport — a member's milk per window — the fast way.

    **This upload updates, where the masters only insert.** Procurement is periodic, changing
    data: a corrected report for a window replaces it rather than sitting beside it and doubling
    her poured amount. The natural key is (member, from_date, to_date).

    Where the masters apply one row at a time (each a SELECT and a write in its own savepoint —
    fine for a once-a-month master, far too slow for tens of thousands of procurement rows a
    week), this reads the sheet once and writes it in batches with a single
    ``INSERT ... ON DUPLICATE KEY UPDATE`` per thousand rows (``bulk_create(update_conflicts)``).
    A full report lands in seconds instead of grinding for an hour.

    ``updated_at`` is written on every upsert, including the updated ones, because the offline
    pack's incremental refresh keys on it — a corrected period has to reach the handset.

    A line for a member not on record is reported, not guessed at (the member master is uploaded
    first). The same window twice for one member within one file is collapsed to the last, since
    a bulk statement cannot carry a key twice.
    """
    sheet = workbook.active
    header_row_index, headers = _detect_header(sheet, upload.upload_type)
    missing = _missing_columns(REQUIRED_COLUMNS[upload.upload_type], headers)
    if missing:
        found = ", ".join(sorted(h for h in headers if not cols.is_unnamed(h))[:25])
        raise ValueError(f"Required column(s) missing: {', '.join(missing)}. Found: {found}")

    declared = max(0, (sheet.max_row or 0) - header_row_index)
    if declared:
        DataUploadLog.objects.filter(pk=upload.pk).update(
            total_rows=declared, updated_at=timezone.now()
        )

    now = timezone.now()
    update_fields = [
        "mpp_code", "bmc_name", "form_no", "qty", "avg_fat", "avg_snf", "amount", "net_value",
        "no_of_pouring_days", "no_of_pouring_shift", "is_final", "source_upload", "updated_at",
    ]
    # A ZRPAYTM upload settles the cycle: its rows are final and drop out of current eligibility.
    # Re-sending the daily sheet for a settled window clears the flag back — the last upload wins.
    is_final = bool(upload.is_final_payment)

    # Keyed by (member_id, from, to) so a window repeated in the file keeps the last, and a
    # batch never carries the same unique key twice (which the bulk statement cannot).
    pending: dict[tuple, MemberProcurement] = {}
    errors: list[dict] = []
    processed = success = failed = 0

    def flush():
        nonlocal success
        if not pending:
            return
        # No `unique_fields`: MySQL's ON DUPLICATE KEY UPDATE keys on every unique index on its
        # own, and Django rejects the argument on this backend. The (member, from_date, to_date)
        # unique constraint is what the upsert collides on.
        MemberProcurement.objects.bulk_create(
            list(pending.values()),
            update_conflicts=True,
            update_fields=update_fields,
            batch_size=PROCUREMENT_BATCH,
        )
        success += len(pending)
        pending.clear()

    for _, row in _iter_rows(sheet, header_row_index, headers):
        processed += 1
        code = _clean(cols.pick(row, *cols.PROCUREMENT["member_tr_code"]))
        from_date = _date_or_none(cols.pick(row, *cols.PROCUREMENT["from_date"]))
        to_date = _date_or_none(cols.pick(row, *cols.PROCUREMENT["to_date"]))
        # The raw SAP sheet has no from/to columns — the window is in its Key. Fall back to it
        # only for whichever date the sheet did not supply directly.
        if from_date is None or to_date is None:
            key_from, key_to = _period_from_key(cols.pick(row, *cols.PROCUREMENT["period_key"]))
            from_date = from_date or key_from
            to_date = to_date or key_to
        member_id = context.member_ids.get(code) if code else None

        if not code or from_date is None or to_date is None or member_id is None:
            failed += 1
            if len(errors) < MAX_ERRORS_STORED:
                reason = (
                    "Member code is blank." if not code
                    else "The period (from_date / to_date) is blank or not a date."
                    if from_date is None or to_date is None
                    else f"Member '{code}' not found. Upload the member master first."
                )
                errors.append(
                    {"row": None, "error": reason, "fields": cols.identity_of(row, "procurement")}
                )
            continue

        pending[(member_id, from_date, to_date)] = MemberProcurement(
            member_id=member_id,
            from_date=from_date,
            to_date=to_date,
            mpp_code=_clean(cols.pick(row, *cols.PROCUREMENT["mpp_tr_code"]))[:20],
            bmc_name=_clean(cols.pick(row, *cols.PROCUREMENT["bmc_name"]))[:120],
            form_no=_clean(cols.pick(row, *cols.PROCUREMENT["form_no"]))[:20],
            qty=_decimal(cols.pick(row, *cols.PROCUREMENT["qty"])),
            avg_fat=_decimal(cols.pick(row, *cols.PROCUREMENT["avg_fat"])),
            avg_snf=_decimal(cols.pick(row, *cols.PROCUREMENT["avg_snf"])),
            amount=_decimal(cols.pick(row, *cols.PROCUREMENT["amount"])),
            net_value=_decimal(cols.pick(row, *cols.PROCUREMENT["net_value"])),
            no_of_pouring_days=_int_or_none(cols.pick(row, *cols.PROCUREMENT["no_of_pouring_days"])) or 0,
            no_of_pouring_shift=_int_or_none(cols.pick(row, *cols.PROCUREMENT["no_of_pouring_shift"])) or 0,
            is_final=is_final,
            source_upload_id=context.source_upload_id,
            created_at=now,
            updated_at=now,
        )
        if len(pending) >= PROCUREMENT_BATCH:
            flush()
            _report_progress(upload, processed, success, 0, failed)

    flush()
    # A ZRPAYTM just landed (or a daily sheet un-settled a window): the cycle split reads which
    # cycles are settled, so drop its cached copy now rather than wait out the TTL.
    from .procurement import forget_settled_cycles

    forget_settled_cycles()

    upload.total_rows = processed
    upload.processed_rows = processed
    upload.success_rows = success
    upload.skipped_rows = 0
    upload.failed_rows = failed
    upload.error_report = errors[:MAX_ERRORS_STORED]
    upload.save(
        update_fields=[
            "total_rows", "processed_rows", "success_rows", "skipped_rows",
            "failed_rows", "error_report", "updated_at",
        ]
    )
    logger.info("Procurement upload %s: %s rows, %s applied, %s rejected", upload.id, processed, success, failed)
    return {"total": processed, "success": success, "skipped": 0, "failed": failed}
