"""
Column mapping for the SAP exports (SRS §6.1.2).

SAP headers do not match the tidy names the SRS describes them by, and they differ between
exports in ways that matter:

* ``MPPName`` has no space; ``Member name`` does.
* Geo columns are ``State Code`` / ``District Code`` / ``Tahsil Code`` — and SAP spells it
  *Tahsil* where this codebase uses *tehsil*.
* Several Member columns carry a trailing period: ``Form no.``, ``Folio no.``, ``Bank A/C No.``
* ``Sahyak.xlsx`` contains **two** columns named ``Mobile No`` — the MPP's at index 12 and
  the Sahayak's at index 20.

So headers are normalised and looked up through an alias table rather than matched literally.
Duplicates are suffixed on their second and later appearances (``mobile no``, ``mobile no__2``)
so both can be addressed instead of one silently overwriting the other.

When a periodic export drifts, this file is the only place that should need to change.
"""

from __future__ import annotations

import re

# --------------------------------------------------------------------------------------
# Header normalisation
# --------------------------------------------------------------------------------------


def normalise(header) -> str:
    """
    Reduce a raw SAP header to a stable lookup key.

    Lowercases, collapses internal whitespace, and strips trailing punctuation, so
    ``"Folio no."``, ``"FOLIO NO"`` and ``"Folio  No."`` all resolve to ``folio no``.
    """
    if header is None:
        return ""
    # Excel exports scatter non-breaking spaces (U+00A0) through header cells.
    text = re.sub(r"[\s\u00a0]+", " ", str(header)).strip().lower()
    return text.rstrip(". :")


def build_header_index(raw_headers) -> list[str]:
    """
    Normalise a header row, suffixing repeats so duplicates stay addressable.

    ``["Mobile No", ..., "Mobile No"]`` becomes ``["mobile no", ..., "mobile no__2"]``.
    Without this, a dict built from the row would keep only the last one — which in
    ``Sahyak.xlsx`` means every MPP silently inherits the Sahayak's phone number.

    A blank header cell becomes ``__unnamed_<n>`` (``n`` its 1-based column), not ``""``.
    SAP's vendor ``EXPORT_*`` ships its PAN column with no heading at all, and when every blank
    heading collapsed to the same empty key a row dict kept only the last of them — the PAN was
    read, then thrown away. Distinct keys keep each one reachable; see ``infer_unnamed``.
    """
    seen: dict[str, int] = {}
    result: list[str] = []
    for position, raw in enumerate(raw_headers, start=1):
        key = normalise(raw)
        if not key:
            result.append(f"{UNNAMED_PREFIX}{position}")
            continue
        seen[key] = seen.get(key, 0) + 1
        result.append(key if seen[key] == 1 else f"{key}__{seen[key]}")
    return result


#: The key a header cell with no text is given, followed by its 1-based column number.
UNNAMED_PREFIX = "__unnamed_"


def is_unnamed(header: str) -> bool:
    return header.startswith(UNNAMED_PREFIX)


#: A PAN: five letters, four digits, a letter. Exact, so an IFSC (four letters, ``0``, six
#: characters) or a GSTIN (fifteen characters, a PAN inside it) can never be mistaken for one.
PAN_PATTERN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")


def infer_unnamed(row: dict, pattern: re.Pattern):
    """
    The value of a column that carries no heading but whose content says what it is.

    Only headless columns are searched, and only a value matching ``pattern`` in full is taken:
    a named column already means something else, and a loose match would put the wrong number
    into a bank file. Used for the vendor export's PAN column (see ``VENDOR``).
    """
    for header, value in row.items():
        if not is_unnamed(header) or value in (None, ""):
            continue
        text = str(value).strip().upper()
        if pattern.match(text):
            return text
    return None


def pick(row: dict, *aliases: str):
    """Return the first alias present in the row with a non-empty value."""
    for alias in aliases:
        value = row.get(alias)
        if value not in (None, "", "None"):
            return value
    return None


# --------------------------------------------------------------------------------------
# Required columns — the file is rejected outright if these are missing (SRS §6.1.2)
# --------------------------------------------------------------------------------------
# Deliberately minimal: only the natural key and the one field that makes a row meaningful.
# Anything stricter rejects a whole 105k-row file over a column nobody reads.

REQUIRED_MEMBER = ("member code", "member name")
REQUIRED_MPP = ("mpp code",)
# A nested tuple means "any one of these will do". The vendor export has shipped under two
# header sets and both name the same column — see the note on VENDOR below.
REQUIRED_VENDOR = (("customer id", "vendor"),)
# Only the MPP is required. A blank Sahayak column is meaningful — it unassigns.
REQUIRED_ASSIGNMENT = ("mpp code",)
# The procurement report keys each row to a member by the long transaction code (our
# Member.member_code), and the window it covers; the amount is what makes the row worth keeping.
# The member is keyed by the long transaction code (preprocessed) or the raw SAP "Milk Producer
# Code"; the window comes either as its own two date columns or encoded in the SAP "Key"
# (``YYYYMMDD`` from + ``YYYYMMDD`` to + plant). A nested tuple means "any one of these will do",
# so the raw ZRPAYTM export (Key, no date columns) satisfies the period just as a preprocessed
# file with `from_date`/`to_date` does.
REQUIRED_PROCUREMENT = (
    ("member_tr_code", "member code", "member_code", "milk producer code"),
    ("from_date", "from date", "key"),
    ("to_date", "to date", "key"),
)


# --------------------------------------------------------------------------------------
# Aliases, in priority order. First non-empty match wins.
# --------------------------------------------------------------------------------------

MEMBER = {
    "mpp_code": ("mpp", "mpp code"),
    "member_code": ("member code",),
    "member_name": ("member name",),
    "father_husband_name": ("father/husband name", "father husband name"),
    "gender": ("gender",),
    "age": ("age",),
    "category": ("category",),
    "education": ("education",),
    "social_class": ("class",),
    "sap_vendor_code": ("sap vendor",),
    "form_no": ("form no",),
    "folio_no": ("folio no",),
    "mobile_no": ("mobile no",),
    "aadhar_no": ("aadhar no", "aadhaar no"),
    "cattle_holding": ("cattle holding",),
    "bank_ac_no": ("bank a/c no", "bank ac no", "account number"),
    "bank_name": ("bank name",),
    "bank_branch": ("bank branch",),
    "ifsc_code": ("ifsc code",),
    "activation_status": ("activation status",),
    "activation_date": ("activation date",),
    "deactivation_date": ("deactivation date",),
    "remarks": ("remarks",),
}

# Sahyak.xlsx — carries the MPP record and its linked Sahayak (Mait) in one row.
MPP = {
    "plant_code": ("plant", "plant code"),
    "plant_name": ("plant name",),
    "mpp_code": ("mpp code",),
    "mpp_name": ("mppname", "mpp name"),
    "mpp_category": ("mpp category",),
    "mpp_sub_category": ("mpp sub category",),
    "state_code": ("state code", "state"),
    "district_code": ("district code", "district"),
    # SAP spells it "Tahsil"; this codebase uses "tehsil". Both accepted.
    "tehsil_code": ("tahsil code", "tehsil code", "tahsil", "tehsil"),
    "panchayat_code": ("panchayat code", "panchayat"),
    "village_code": ("village code", "village"),
    "hamlet_code": ("hamlet code", "hamlet"),
    # The FIRST "Mobile No" is the MPP's own contact number.
    "mobile_no": ("mobile no",),
    "address_line": ("address line", "address"),
    "is_active": ("active",),
    "start_date": ("start date",),
    "end_date": ("end date",),
    "revival_date": ("revival date",),
}

# The Sahayak (Mait) fields living in the same Sahyak.xlsx row.
SAHAYAK = {
    "sahayak_vendor_code": ("sahayak vendor",),
    "name": ("sahayak name",),
    # The SECOND "Mobile No" belongs to the Sahayak, not the MPP.
    "mobile_no": ("mobile no__2", "sahayak mobile no"),
    "pan_no": ("pan no", "pan number"),
    "aadhar_no": ("aadhar no", "aadhaar no", "aadhar number"),
    "bank_account_no": ("bank account number", "account number"),
    "ifsc_code": ("ifsc code for joint account", "ifsc code", "bank key"),
}

# Maits Vendor C.xlsx — a separate customer-numbered file. See the note in tasks.py about
# its identifier space not matching the Sahayak vendor codes.
# The vendor export has been seen under two header sets. The older one is customer-flavoured
# ("CUSTOMER ID", "NAME OF THE CUSTOMER"); the SAP EXPORT_* one is vendor-flavoured ("VENDOR",
# "VENDOR NAME", "CONTACT NO") and carries the ZMAI account group. Both are the same list of
# Maits, so both spellings are accepted rather than making an operator rename columns.
VENDOR = {
    "sahayak_vendor_code": ("customer id", "vendor"),
    "name": (
        "name of the customer",
        "vendor name",
        "contact person name",
        "contact person",
        "name",
    ),
    "mobile_no": ("customer contact number", "contact no", "contact number", "mobile no"),
    # The EXPORT_* sheet carries the PAN in a column with no heading at all (column S, between
    # ACCOUNT HOLDER and GST NUMBER). When none of these names is present the importer falls
    # back to a headless column whose value is PAN-shaped — `columns.infer_unnamed`.
    "pan_no": ("pan number", "pan no", "pan", "pan card", "pan card no", "pan card number"),
    "aadhar_no": ("aadhar number", "aadhar no", "aadhaar number"),
    "gst_no": ("gst number", "gst no"),
    "bank_account_no": ("account number", "bank account"),
    "ifsc_code": ("bank key", "ifsc code"),
}


# ----------------------------------------------------------------------------------------
# MemberWiseProcurementReport — a periodic milk-pouring report, keyed to a member.
# ----------------------------------------------------------------------------------------
# Its headers already arrive machine-friendly (snake_case), so the aliases are mostly the names
# themselves; a couple of friendlier spellings are accepted in case a hand-made file differs.
# `member_tr_code` is the long transaction code that equals our `Member.member_code`.
PROCUREMENT = {
    "mcc_tr_code": ("mcc_tr_code",),
    "bmc_tr_code": ("bmc_tr_code", "plant"),
    # The raw SAP sheet's first "Name" column is the chilling centre (BMC/plant) name.
    "bmc_name": ("bmc_name", "name"),
    "from_date": ("from_date", "from date"),
    "to_date": ("to_date", "to date"),
    # The SAP "Key" encodes the window and plant (YYYYMMDD from + YYYYMMDD to + plant code); the
    # importer derives from_date/to_date from it when the sheet has no date columns of its own.
    "period_key": ("key",),
    "mpp_tr_code": ("mpp_tr_code", "mpp code", "mpp_code", "pp code"),
    "mpp_name": ("mpp_name", "mpp name", "pp name"),
    "member_tr_code": ("member_tr_code", "member code", "member_code", "milk producer code"),
    "member_ex_code": ("member_ex_code",),
    "member_name": ("member_name", "member name"),
    "form_no": ("form_no", "form no"),
    "qty": ("qty", "quantity", "current cycle qty"),
    "avg_fat": ("avg_fat", "fat"),
    "avg_snf": ("avg_snf", "snf"),
    # Gross Value is what the dairy owes her for the milk — the figure eligibility is measured
    # against (``procurement.cycle_amount``), before any service or feed recovery is taken off.
    "amount": ("amount", "gross value"),
    # Net Value is what she was actually paid after every recovery; the deduction a member
    # history shows is ``amount - net_value``. Only the ZRPAYTM final-payment sheet carries it.
    "net_value": ("net_value", "net value"),
    "no_of_pouring_days": ("no_of_pouring_days", "pouring days"),
    "no_of_pouring_shift": ("no_of_pouring_shift", "pouring shift", "pouring shifts"),
}


# ----------------------------------------------------------------------------------------
# Assignment workbook — the round-trip file, not a SAP export.
# ----------------------------------------------------------------------------------------
# Downloaded from the portal already filled with the current mapping, edited, and uploaded
# back. Its headers are ours rather than SAP's, so they are spelled the way the template
# writes them — but the aliases still accept the SAP spellings, because an operator working
# from Sahyak.xlsx will paste those column names in without thinking about it.
# "Mait", not "Sahayak": the MPP master's Sahayak column is the person staffing the collection
# point, which is a different job from covering it. The sahayak spellings stay accepted so a
# sheet downloaded before the rename still uploads, and a row naming a retired Sahayak is
# caught by the handler rather than silently assigned.
ASSIGNMENT = {
    "mpp_code": ("mpp code", "mppcode"),
    "sahayak_vendor_code": (
        "mait vendor",
        "mait vendor code",
        "sahayak vendor",
        "sahayak vendor code",
        "vendor code",
    ),
    "name": ("mait name", "sahayak name", "name"),
    "mobile_no": ("mobile no", "mait mobile no", "sahayak mobile no", "mobile"),
}


# ----------------------------------------------------------------------------------------
# What a rejected row shows in the error report (SRS §6.1.4)
# ----------------------------------------------------------------------------------------
# A row number and "Member code is blank." names the cell but not the record: on a 105k-row
# export an operator cannot tell whether row 12228 is a real member missing a code or a
# subtotal line SAP left in, and the two need opposite responses. So a failure carries the few
# columns that identify what the row was about — enough to recognise it, and enough to see at a
# glance that the blank ones are blank.
#
# Deliberately no mobile or Aadhaar. This report is read to find a row in a spreadsheet, which
# a name and a code already do; carrying identity numbers into it would put them on a screen
# that exists for a different purpose (SRS §16).
IDENTITY = {
    "member": (
        ("Member code", MEMBER["member_code"]),
        ("Member name", MEMBER["member_name"]),
        ("MPP", MEMBER["mpp_code"]),
        ("Father / husband", MEMBER["father_husband_name"]),
    ),
    "mpp": (
        ("MPP code", MPP["mpp_code"]),
        ("MPP name", MPP["mpp_name"]),
        ("Village", MPP["village_code"]),
        ("Sahayak", SAHAYAK["sahayak_vendor_code"]),
    ),
    "mait": (
        ("Vendor code", VENDOR["sahayak_vendor_code"]),
        ("Name", VENDOR["name"]),
    ),
    "assignment": (
        ("MPP code", ASSIGNMENT["mpp_code"]),
        ("Mait vendor", ASSIGNMENT["sahayak_vendor_code"]),
        ("Mait name", ASSIGNMENT["name"]),
    ),
    "procurement": (
        ("Member code", PROCUREMENT["member_tr_code"]),
        ("Member name", PROCUREMENT["member_name"]),
        ("MPP", PROCUREMENT["mpp_tr_code"]),
        ("Period", PROCUREMENT["to_date"]),
    ),
}


def identity_labels(upload_type: str) -> list[str]:
    """The column headings the error report shows for this kind of file."""
    return [label for label, _ in IDENTITY.get(upload_type, ())]


def identity_of(row: dict, upload_type: str) -> dict[str, str]:
    """
    The identifying cells of one row, as they were read.

    Blank stays blank rather than becoming a dash: on the report the empty cell under "Member
    code" beside a filled-in name is the whole explanation for why the row was rejected.
    """
    values = {}
    for label, aliases in IDENTITY.get(upload_type, ()):
        value = pick(row, *aliases)
        values[label] = "" if value is None else str(value).strip()[:80]
    return values
