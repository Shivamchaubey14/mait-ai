"""
The Maits roster with the MPPs each one covers, as a workbook (Maits screen → *Export*).

Two sheets, because the file gets read two ways:

* **Maits & MPPs** — one row per Mait *and* mapped MPP. This is the sheet to filter: "who covers
  plant 1102", "which MPPs does this Mait have". A Mait with no MPP still gets a row, with the
  MPP cells empty, so nobody falls out of the list for having no coverage — that gap is often
  exactly what the reader is looking for.
* **Maits** — one row per Mait with how many MPPs and which, for a quick count.

Every code (vendor code, MPP code, plant code) and the mobile number are written as **text**:
an MPP code like ``001302`` loses its leading zeros, and a mobile number turns into ``9.19E+09``,
the moment Excel is allowed to read them as numbers (same lesson as ``masterdata.exports``).

Built in memory: the roster is a few hundred Maits and a few thousand mappings.
"""

from __future__ import annotations

from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

HEADER_FILL = PatternFill("solid", fgColor="1F4E3D")
HEADER_FONT = Font(bold=True, color="FFFFFF")
BANNER_FONT = Font(bold=True, color="7A5B00")
INACTIVE_FILL = PatternFill("solid", fgColor="F3F3F3")

#: (title, width, text) — `text` columns are typed as text so Excel keeps them intact.
PAIR_COLUMNS = [
    ("Mait code", 14, True),
    ("Mait name", 28, False),
    ("Mobile", 14, True),
    ("Login", 16, False),
    ("Mait status", 12, False),
    ("MPP code", 12, True),
    ("MPP name", 30, False),
    ("Plant code", 11, True),
    ("Plant name", 24, False),
    ("MPP status", 12, False),
]

MAIT_COLUMNS = [
    ("Mait code", 14, True),
    ("Mait name", 28, False),
    ("Mobile", 14, True),
    ("Login", 16, False),
    ("Mait status", 12, False),
    ("Active MPPs", 12, False),
    ("Total MPPs", 11, False),
    ("MPP codes", 60, False),
]


def _login(mait) -> str:
    if not mait.user_id:
        return "Not activated"
    return "Active" if mait.user.is_active else "Deactivated"


def _mpps(mait) -> list:
    """Active first, then deactivated, each by name — the order the Maits screen shows."""
    return sorted(
        mait.mpps.all(),
        key=lambda mpp: (not mpp.is_active, mpp.mpp_name or "", mpp.mpp_code),
    )


def _sheet(workbook, title, columns, banner, first=False):
    sheet = workbook.active if first else workbook.create_sheet()
    sheet.title = title
    sheet.cell(row=1, column=1, value=banner).font = BANNER_FONT
    for index, (name, width, _text) in enumerate(columns, start=1):
        cell = sheet.cell(row=2, column=index, value=name)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(vertical="center")
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = "A3"
    return sheet


def _write(sheet, line, columns, values, fill=None):
    for index, value in enumerate(values, start=1):
        cell = sheet.cell(row=line, column=index, value=value)
        if columns[index - 1][2]:
            cell.number_format = "@"
        if fill:
            cell.fill = fill


def build_maits_workbook(roster) -> tuple[Workbook, int]:
    """The two sheets for ``roster`` (in its order). Returns the workbook and the Mait count."""
    stamp = timezone.localdate().isoformat()
    banner = f"Maits with mapped MPPs · exported {stamp} · contains mobile numbers"
    workbook = Workbook()
    pairs = _sheet(workbook, "Maits & MPPs", PAIR_COLUMNS, banner, first=True)
    summary = _sheet(workbook, "Maits", MAIT_COLUMNS, banner)

    pair_line = 3
    mait_line = 3
    count = 0
    for mait in roster:
        count += 1
        login = _login(mait)
        status = "Active" if mait.is_active else "Retired"
        person = [mait.sahayak_vendor_code, mait.name, mait.mobile_no or "", login, status]
        mpps = _mpps(mait)

        if mpps:
            for mpp in mpps:
                _write(
                    pairs,
                    pair_line,
                    PAIR_COLUMNS,
                    [
                        *person,
                        mpp.mpp_code,
                        mpp.mpp_name,
                        mpp.plant_code,
                        mpp.plant_name,
                        "Active" if mpp.is_active else "Deactivated",
                    ],
                    fill=None if mpp.is_active else INACTIVE_FILL,
                )
                pair_line += 1
        else:
            _write(pairs, pair_line, PAIR_COLUMNS, [*person, "", "", "", "", "No MPP mapped"])
            pair_line += 1

        active = [mpp for mpp in mpps if mpp.is_active]
        _write(
            summary,
            mait_line,
            MAIT_COLUMNS,
            [*person, len(active), len(mpps), ", ".join(mpp.mpp_code for mpp in mpps)],
        )
        mait_line += 1

    if pair_line > 3:
        pairs.auto_filter.ref = f"A2:{get_column_letter(len(PAIR_COLUMNS))}{pair_line - 1}"
    if mait_line > 3:
        summary.auto_filter.ref = f"A2:{get_column_letter(len(MAIT_COLUMNS))}{mait_line - 1}"
    return workbook, count


def maits_workbook_response(roster) -> tuple[HttpResponse, int]:
    workbook, count = build_maits_workbook(roster)
    stamp = timezone.localdate().isoformat()
    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response["Content-Disposition"] = f'attachment; filename="maits-with-mpps-{stamp}.xlsx"'
    workbook.save(response)
    workbook.close()
    return response, count
