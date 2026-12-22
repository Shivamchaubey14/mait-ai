# -*- coding: utf-8 -*-
"""
SAP Order Generator — core logic.

Turns the per-member "Zone" demand sheet into the three SAP sales-order upload
files (Cattle Feed / Ghee / AI), using the admin-editable config in
``SapCategoryConfig`` and ``SapMaterialMapping``.

Inputs (all uploaded per run, nothing persisted):
    zone_files    : one or more .xlsx demand sheets (Demand Date, BMC Code,
                    Member Code, Product Name, Product Code, Qty, Status ...)
    member_file   : the Member master (.xlsx) — Member code -> SAP Vendor /
                    BMC-MCC (drives VBAK-KUNNR and VBAP-WERKS)
    material_file : optional Material master (.xlsx) — used only to validate /
                    label SAP material codes.

Output:
    a ZIP of up to three .xlsx files plus a structured summary describing what
    was written, skipped, and could not be mapped.

The transform (verified against the reference SAP files) — one output row per
*Approved* demand line:
    Date       demand date -> DD.MM.YYYY
    Order Type / SPART / VKORG / VTWEG   category constants
    VBAP-WERKS   member's BMC/MCC (from member master)
    VBAK-KUNNR / KUWEV-KUNNR   member's SAP Vendor (from member master)
    PO           the 16-digit Member Code
    <material>   Qty placed under the mapped SAP material column
"""
import io
import re
import zipfile
import datetime

import openpyxl

from .models import SapCategoryConfig, SapMaterialMapping


# The fixed leading columns of every SAP sheet, in order. The material-code
# columns from SapCategoryConfig are appended after these. 'Partner ' keeps the
# trailing space exactly as in the reference files.
FIXED_HEADERS = [
    'Date', 'Order Type', 'VBAK-VKORG', 'VBAK-VTWEG', 'VBAK-SPART',
    'VBAP-WERKS', 'VBAK-KUNNR', 'KUWEV-KUNNR', 'VBAP-ROUTE', 'Partner ', 'PO',
]


# --------------------------------------------------------------------------
# Text / value helpers
# --------------------------------------------------------------------------
def normalize(value):
    """Fold a product name/label for tolerant matching: lowercase, strip
    punctuation and tabs, collapse whitespace."""
    if value is None:
        return ''
    s = str(value).lower()
    s = s.replace('\t', ' ')
    s = re.sub(r'[^a-z0-9]+', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()


def clean_code(value):
    """A demand/member/material code as a clean string (no trailing '.0' from
    numeric cells, no surrounding whitespace)."""
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def format_date(value):
    """Demand date -> 'DD.MM.YYYY'. Accepts datetime/date or common strings."""
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.strftime('%d.%m.%Y')
    s = str(value).strip()
    if not s:
        return ''
    # try ISO 'YYYY-MM-DD' (with optional time) first, then a few common forms
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%d.%m.%Y'):
        try:
            return datetime.datetime.strptime(s[:len(fmt) + 2].strip(), fmt).strftime('%d.%m.%Y')
        except ValueError:
            continue
    # last resort: split a leading date off an ISO-ish string
    m = re.match(r'(\d{4})-(\d{2})-(\d{2})', s)
    if m:
        return f"{m.group(3)}.{m.group(2)}.{m.group(1)}"
    return s


def _header_index(header_row, *names):
    """Return the index of the first cell whose normalized text matches any of
    ``names`` (also normalized). None if not found."""
    wanted = {normalize(n) for n in names}
    for i, cell in enumerate(header_row):
        if normalize(cell) in wanted:
            return i
    return None


# --------------------------------------------------------------------------
# Config from the DB
# --------------------------------------------------------------------------
def build_mapping_index():
    """Return (categories, by_code, by_name).

    categories : {category_key: {order_type, vkorg, vtweg, spart, sheet_name,
                                 filename, columns:[codes], display_order}}
    by_code    : {normalized indent product code: (sap_material_code, category)}
    by_name    : {normalized indent product name: (sap_material_code, category)}
    """
    categories = {}
    for cfg in SapCategoryConfig.objects.filter(is_active=True):
        categories[cfg.category] = {
            'order_type': cfg.order_type,
            'vkorg': cfg.vkorg,
            'vtweg': cfg.vtweg,
            'spart': cfg.spart,
            'sheet_name': cfg.sheet_name,
            'filename': cfg.filename,
            'columns': cfg.column_codes(),
            'display_order': cfg.display_order,
        }

    by_code, by_name = {}, {}
    for m in SapMaterialMapping.objects.filter(is_active=True):
        if m.category not in categories:
            continue
        pair = (clean_code(m.sap_material_code), m.category)
        if m.indent_product_code:
            by_code[normalize(m.indent_product_code)] = pair
        if m.indent_product_name:
            by_name[normalize(m.indent_product_name)] = pair
        # A mapping to a material the sheet has no column for (e.g. a new product such as
        # AI Services Sex Sorted Semen -> 4000007 added on the SAP Mappings page before the
        # category's column list was widened) gets its column appended, rather than every
        # line for it being silently dropped.
        cols = categories[m.category]['columns']
        if pair[0] and pair[0] not in cols:
            cols.append(pair[0])
    return categories, by_code, by_name


# --------------------------------------------------------------------------
# Upload parsing
# --------------------------------------------------------------------------
def _open_workbook(upload, label):
    """Open an uploaded .xlsx with openpyxl, with a clear error for bad files.

    openpyxl only reads genuine .xlsx (OOXML zip) files. A legacy .xls, a CSV
    or HTML export renamed to .xlsx, or a corrupt upload raises an obscure
    ``File is not a zip file`` — we translate that into an actionable message
    that names the offending file.
    """
    name = getattr(upload, 'name', '') or label
    try:
        return openpyxl.load_workbook(upload, data_only=True, read_only=True)
    except Exception:
        raise ValueError(
            f"'{name}' is not a valid .xlsx file. Open it in Excel and use "
            "Save As -> Excel Workbook (.xlsx), then upload the saved copy."
        )


def load_member_lookup(member_file):
    """Build {member_code: (werks, kunnr)} from the Member master workbook.

    Detects the header row and the 'Member code', 'SAP Vendor' and 'BMC/MCC'
    columns by name, so it survives column reordering.
    """
    wb = _open_workbook(member_file, 'Member master')
    ws = wb.active
    lookup = {}
    code_i = vendor_i = werks_i = None
    for row in ws.iter_rows(values_only=True):
        if code_i is None:
            # still hunting for the header row
            ci = _header_index(row, 'Member code', 'Member Code')
            vi = _header_index(row, 'SAP Vendor')
            wi = _header_index(row, 'BMC/MCC', 'BMC / MCC', 'BMC MCC')
            if ci is not None and vi is not None:
                code_i, vendor_i, werks_i = ci, vi, wi
            continue
        member_code = clean_code(row[code_i]) if code_i < len(row) else ''
        if not member_code:
            continue
        vendor = clean_code(row[vendor_i]) if vendor_i is not None and vendor_i < len(row) else ''
        werks = clean_code(row[werks_i]) if werks_i is not None and werks_i < len(row) else ''
        lookup[member_code] = (werks, vendor)
    wb.close()
    return lookup


def load_material_master(material_file):
    """Optional: {material_code: description} from the Material master."""
    if not material_file:
        return {}
    wb = _open_workbook(material_file, 'Material master')
    ws = wb.active
    out = {}
    mat_i = desc_i = None
    for row in ws.iter_rows(values_only=True):
        if mat_i is None:
            mi = _header_index(row, 'Material', 'Material Number', 'Material Code')
            di = _header_index(row, 'Material Description', 'Description')
            if mi is not None:
                mat_i, desc_i = mi, di
            continue
        code = clean_code(row[mat_i]) if mat_i < len(row) else ''
        if not code:
            continue
        desc = row[desc_i] if desc_i is not None and desc_i < len(row) else ''
        out.setdefault(code, desc)
    wb.close()
    return out


def parse_zone(zone_file):
    """Yield demand-line dicts from one Zone / SUGAM / compiled-SUGAM workbook.

    Each dict: {date, bmc_code, member_code, product_name, product_code, qty, status, row_no}.

    Accepts two shapes, by name-based detection (order does not matter):

    * a raw SUGAM/Zone demand — Member Code + Product Name (+ optional Demand Date / Status).
    * a *compiled* SUGAM sheet from the SUGAM Compiler — it carries an extra ``Action`` column
      (REMOVE / Keep) and its ``Status`` column holds the budget verdict, not Approved/Rejected.
      When that column is present this is the **settled** demand: rows marked REMOVE are dropped
      (the member could not afford them) and every other row is the approved demand to order, so
      the Approved-only filter is satisfied for it regardless of the budget Status.

    The demand date is optional because the generator stamps one order date on every row.
    """
    wb = _open_workbook(zone_file, 'demand sheet')
    ws = wb.active
    idx = {}
    header_seen = False
    for row_no, row in enumerate(ws.iter_rows(values_only=True), start=1):
        if not header_seen:
            member_i = _header_index(row, 'Member Code', 'Member code')
            name_i = _header_index(row, 'Product Name')
            # Member + product name are enough; a demand date is optional.
            if member_i is not None and name_i is not None:
                idx = {
                    'date': _header_index(row, 'Demand Date', 'Date'),
                    'bmc': _header_index(row, 'BMC Code', 'BMC/MCC'),
                    'member': member_i,
                    'name': name_i,
                    'code': _header_index(row, 'Product Code'),
                    'qty': _header_index(row, 'Qty', 'Quantity'),
                    'status': _header_index(row, 'Status'),
                    # Only a compiled SUGAM sheet has this; its presence switches the mode.
                    'action': _header_index(row, 'Action'),
                }
                header_seen = True
            continue

        def get(key):
            i = idx.get(key)
            return row[i] if i is not None and i < len(row) else None

        member_code = clean_code(get('member'))
        product_name = get('name')
        if not member_code and not product_name:
            continue  # blank/spacer row

        if idx.get('action') is not None:
            # Compiled SUGAM sheet: drop the removed lines, approve the rest (the settled demand).
            if normalize(get('action')) == 'remove':
                continue
            status = 'Approved'
        else:
            status = (str(get('status')).strip() if get('status') is not None else '')

        yield {
            'date': get('date'),
            'bmc_code': clean_code(get('bmc')),
            'member_code': member_code,
            'product_name': (str(product_name).strip() if product_name is not None else ''),
            'product_code': clean_code(get('code')),
            'qty': get('qty'),
            'status': status,
            'row_no': row_no,
        }
    wb.close()


def _to_qty(value):
    """Coerce a Qty cell to a positive number (int when whole)."""
    if value is None or value == '':
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num <= 0:
        return None
    return int(num) if float(num).is_integer() else num


def _cell_werks(werks):
    """WERKS is written as a number when purely numeric (matches reference)."""
    return int(werks) if werks.isdigit() else werks


# --------------------------------------------------------------------------
# Generation
# --------------------------------------------------------------------------
def generate(zone_files, member_file, material_file=None, approved_only=True,
             order_date=None):
    """Build the SAP files. Returns (zip_bytes, summary_dict).

    order_date: the single SAP order date stamped on EVERY row (this is how the
        reference files work — all rows in a cycle carry one order date, not the
        per-line demand date). Accepts a date/datetime or 'YYYY-MM-DD' string.
        If None, each line falls back to its own demand date.
    """
    categories, by_code, by_name = build_mapping_index()
    if not categories:
        raise ValueError("No active SAP categories are configured. Seed/enable them first.")

    fixed_date = format_date(order_date) if order_date else None

    member_lookup = load_member_lookup(member_file)
    material_master = load_material_master(material_file)

    # Per-category aggregation of demand lines into one row per
    # (member_code / PO, sap material code). Duplicate lines (same PO + same
    # product) are summed into the single existing row instead of adding
    # another row — matching how the reference SAP files are filled.
    #   key   -> (member_code, sap_code)
    #   value -> {member_code, sap_code, pos, werks, kunnr, date, qty, seq}
    agg_by_cat = {cat: {} for cat in categories}
    col_pos = {cat: {code: n for n, code in enumerate(cfg['columns'])}
               for cat, cfg in categories.items()}

    summary = {
        'total_lines': 0,
        'written': 0,
        'merged_duplicates': 0,
        'merged_rows': [],           # [{po, code, lines, qty}] rows that summed duplicates
        'skipped_status': 0,
        'unmapped_products': {},     # normalized name -> {name, code, count}
        'unknown_members': {},       # member_code -> count
        'bad_qty': 0,
        'material_not_in_columns': {},   # sap code -> count
        'per_category': {cat: 0 for cat in categories},
        'member_count': len(member_lookup),
        'material_master_count': len(material_master),
    }

    for zone_file in zone_files:
        for line in parse_zone(zone_file):
            summary['total_lines'] += 1

            if approved_only and normalize(line['status']) != 'approved':
                summary['skipped_status'] += 1
                continue

            # resolve product -> (sap material code, category): code first, then name
            pair = None
            if line['product_code']:
                pair = by_code.get(normalize(line['product_code']))
            if pair is None:
                pair = by_name.get(normalize(line['product_name']))
            if pair is None:
                key = normalize(line['product_name']) or normalize(line['product_code'])
                rec = summary['unmapped_products'].setdefault(
                    key, {'name': line['product_name'], 'code': line['product_code'], 'count': 0})
                rec['count'] += 1
                continue

            sap_code, cat = pair
            cfg = categories[cat]

            qty = _to_qty(line['qty'])
            if qty is None:
                summary['bad_qty'] += 1
                continue

            pos = col_pos[cat].get(sap_code)
            if pos is None:
                rec = summary['material_not_in_columns']
                rec[sap_code] = rec.get(sap_code, 0) + 1
                continue

            member = member_lookup.get(line['member_code'])
            if member is None:
                summary['unknown_members'][line['member_code']] = \
                    summary['unknown_members'].get(line['member_code'], 0) + 1
                continue
            werks, kunnr = member

            # Fold into the existing row for this PO + material, or start a new
            # one. Same (PO, product) => quantities summed onto one line.
            bucket = agg_by_cat[cat]
            key = (line['member_code'], sap_code)
            existing = bucket.get(key)
            if existing is None:
                bucket[key] = {
                    'member_code': line['member_code'],
                    'sap_code': sap_code,
                    'pos': pos,
                    'werks': werks,
                    'kunnr': kunnr,
                    'date': fixed_date if fixed_date else format_date(line['date']),
                    'qty': qty,
                    'merges': 0,          # extra lines folded into this row
                    'seq': len(bucket),   # first-seen order within this material column
                }
                summary['written'] += 1
                summary['per_category'][cat] += 1
            else:
                existing['qty'] += qty
                existing['merges'] += 1
                summary['merged_duplicates'] += 1

    # Build the final rows per category, ordered as a "staircase": all rows for
    # the first material column, then the second, etc. (each row fills exactly
    # one material column). Within a column, keep first-seen order.
    rows_by_cat = {}
    for cat, cfg in categories.items():
        ncols = len(cfg['columns'])
        rows = []
        for item in sorted(agg_by_cat[cat].values(),
                           key=lambda d: (d['pos'], d['seq'])):
            if item['merges']:
                # This row summed 1+ duplicate demand lines — record its
                # PO + product code so the dashboard can show what was merged.
                summary['merged_rows'].append({
                    'po': item['member_code'],
                    'code': item['sap_code'],
                    'lines': item['merges'] + 1,   # total lines combined
                    'qty': item['qty'],            # summed quantity
                })
            row = [
                item['date'],
                cfg['order_type'],
                int(cfg['vkorg']) if str(cfg['vkorg']).isdigit() else cfg['vkorg'],
                cfg['vtweg'],
                cfg['spart'],
                _cell_werks(item['werks']),
                item['kunnr'],
                item['kunnr'],         # KUWEV-KUNNR mirrors KUNNR
                None,                  # VBAP-ROUTE
                None,                  # Partner
                item['member_code'],   # PO
            ]
            row += [None] * ncols
            row[len(FIXED_HEADERS) + item['pos']] = item['qty']
            rows.append(row)
        rows_by_cat[cat] = rows

    zip_bytes = _write_zip(categories, rows_by_cat)
    summary['files'] = [
        {'category': cat, 'filename': f"{categories[cat]['filename']}.xlsx",
         'rows': summary['per_category'][cat]}
        for cat in sorted(categories, key=lambda c: categories[c]['display_order'])
    ]
    return zip_bytes, summary


def _write_zip(categories, rows_by_cat):
    """Write one .xlsx per category into a ZIP and return its bytes."""
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
        for cat in sorted(categories, key=lambda c: categories[c]['display_order']):
            cfg = categories[cat]
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = (cfg['sheet_name'] or cat)[:31]
            ws.append(FIXED_HEADERS + list(cfg['columns']))
            for row in rows_by_cat[cat]:
                ws.append(row)
            buf = io.BytesIO()
            wb.save(buf)
            zf.writestr(f"{cfg['filename']}.xlsx", buf.getvalue())
    zip_buffer.seek(0)
    return zip_buffer.getvalue()
