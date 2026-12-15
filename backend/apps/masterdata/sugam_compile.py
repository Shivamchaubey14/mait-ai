# -*- coding: utf-8 -*-
"""
SUGAM Demand Compiler — core logic.

Values every member's SUGAM product demand against a rate master and checks it against the milk
money the dairy can deduct from that member this cycle. A member who has demanded more than their
milk covers is flagged *before* the order goes out, with a recommendation of which products to
remove so the remainder settles within their money.

Nothing is persisted: the three sheets are uploaded per run, exactly like the SAP order generator
in ``shwetDhara_Project_v4/main_app/sap_order.py`` (whose parsing style this mirrors).

Inputs (all uploaded per run):
    demand_files : one or more SUGAM demand sheets — one row per demanded product per member
                   (Member Code, Product Name, Product Code, Qty, Status, ...).
    rate_file    : the product rate master (price book) — Product Name -> final rate.
    money_file   : the procurement sheet from Sarthak (the MemberWise procurement report) —
                   member code -> ``amount`` (the ₹ the member earned in milk this cycle =
                   deduction capacity). Same file the SAP-upload "Procurement (Sarthak)" card takes.

Output:
    (xlsx_bytes, summary) — a workbook with three sheets (Compiled Demand / Action Needed /
    Summary) and a JSON-able summary for the page.

The removal recommendation is deterministic and authoritative: **smallest-rate product first**,
removed one line at a time until the removed value covers the deficit. An optional Ollama (local
LLM) layer may *propose* a removal set instead, but it is accepted only after being validated
against the same money math; anything invalid, unreachable or slow silently falls back to the
deterministic set. The feature therefore works with or without Ollama installed.
"""
from __future__ import annotations

import datetime
import io
import json
import re
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation

import openpyxl
from django.conf import settings


# --------------------------------------------------------------------------
# Text / value helpers (same shape as sap_order.py)
# --------------------------------------------------------------------------
def normalize(value) -> str:
    """Fold a product name/label for tolerant matching: lowercase, strip punctuation and
    tabs, collapse whitespace."""
    if value is None:
        return ""
    s = str(value).lower().replace("\t", " ")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def clean_code(value) -> str:
    """A code as a clean string: no trailing '.0' from numeric cells, no surrounding space."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _code_keys(value) -> list[str]:
    """Every form of a member code worth matching on: the clean code and, because SUGAM and SAP
    pad codes to different widths, the same code with leading zeros stripped."""
    code = clean_code(value)
    if not code:
        return []
    keys = [code]
    stripped = code.lstrip("0")
    if stripped and stripped != code:
        keys.append(stripped)
    return keys


def to_decimal(value):
    """A money/rate cell as Decimal, or None when it is blank/non-numeric."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float, Decimal)):
        try:
            return Decimal(str(value))
        except (InvalidOperation, ValueError):
            return None
    s = str(value).strip().replace(",", "")
    s = re.sub(r"[^0-9.\-]", "", s)
    if not s or s in {"-", ".", "-."}:
        return None
    try:
        return Decimal(s)
    except (InvalidOperation, ValueError):
        return None


def to_qty(value):
    """A Qty cell as a positive Decimal, or None."""
    num = to_decimal(value)
    if num is None or num <= 0:
        return None
    return num


def _num(value):
    """A Decimal rendered for xlsx/JSON: int when whole, else float rounded to 2dp."""
    if value is None:
        return None
    q = Decimal(value).quantize(Decimal("0.01"))
    return int(q) if q == q.to_integral_value() else float(q)


def _header_index(header_row, *names):
    """Index of the first cell whose normalized text matches any of ``names``. None if absent."""
    wanted = {normalize(n) for n in names}
    for i, cell in enumerate(header_row):
        if normalize(cell) in wanted:
            return i
    return None


def _open_workbook(upload, label):
    """Open an uploaded .xlsx with a clear, actionable error for bad files.

    openpyxl reads only genuine OOXML .xlsx. A legacy .xls, a CSV or an HTML export renamed to
    .xlsx raises an obscure 'File is not a zip file'; translate that into a message that names
    the offending file (mirrors sap_order.py).
    """
    name = getattr(upload, "name", "") or label
    try:
        return openpyxl.load_workbook(upload, data_only=True, read_only=True)
    except Exception as exc:  # noqa: BLE001 - re-raised as a friendly ValueError
        raise ValueError(
            f"'{name}' is not a valid .xlsx file. Open it in Excel and use "
            "Save As -> Excel Workbook (.xlsx), then upload the saved copy."
        ) from exc


# --------------------------------------------------------------------------
# Upload parsing
# --------------------------------------------------------------------------
def load_rate_master(rate_file) -> dict[str, Decimal]:
    """{normalized product name: rate} from the price book.

    Prefers ``final_rate`` (what the member is actually charged), falling back to ``rate``.
    Header row and columns are found by name so column order does not matter.
    """
    wb = _open_workbook(rate_file, "Product rate master")
    ws = wb.active
    rates: dict[str, Decimal] = {}
    name_i = rate_i = final_i = None
    for row in ws.iter_rows(values_only=True):
        if name_i is None:
            ni = _header_index(row, "product_name", "Product Name", "Product", "Name")
            if ni is not None:
                name_i = ni
                rate_i = _header_index(row, "rate", "Rate", "price", "Price")
                final_i = _header_index(row, "final_rate", "Final Rate", "net_rate", "Net Rate")
            continue
        name = row[name_i] if name_i < len(row) else None
        key = normalize(name)
        if not key:
            continue
        rate = None
        if final_i is not None and final_i < len(row):
            rate = to_decimal(row[final_i])
        if rate is None and rate_i is not None and rate_i < len(row):
            rate = to_decimal(row[rate_i])
        if rate is None:
            continue
        rates.setdefault(key, rate)
    wb.close()
    return rates


def load_money(money_file) -> dict[str, dict]:
    """{member code key: {amount, name, mpp}} from the SAP MemberWise procurement report.

    ``amount`` is the ₹ the member earned in milk this cycle — the money the dairy can deduct
    product charges from. Keyed by every candidate member-code column (unique / tr / ex codes),
    each stored under both its padded and zero-stripped form so a SUGAM code of a different width
    still matches. Several rows for one member (multiple windows in a cycle) are summed.
    """
    wb = _open_workbook(money_file, "Member money sheet")
    ws = wb.active
    out: dict[str, dict] = {}
    idx = None
    for row in ws.iter_rows(values_only=True):
        if idx is None:
            amount_i = _header_index(row, "amount", "Amount", "net_amount", "Net Amount")
            # Only the GLOBALLY-unique member codes. `member_ex_code` and a bare `member_code`
            # are unique only within an MPP (e.g. "0011"), so keying on them collided members
            # across MPPs and the window-summing below then added up every one of them — a
            # member read back millions of rupees of milk money that was not hers. The 16-digit
            # `member_tr_code` is what the SUGAM demand's "Member Code" column carries; the
            # 13-digit `unique_member_code` is its shorter twin.
            code_cols = [
                c
                for c in (
                    _header_index(row, "member_tr_code", "Member Tr Code"),
                    _header_index(row, "unique_member_code", "Unique Member Code"),
                )
                if c is not None
            ]
            if amount_i is not None and code_cols:
                idx = {
                    "amount": amount_i,
                    "codes": code_cols,
                    "name": _header_index(row, "member_name", "Member Name"),
                    "mpp": _header_index(row, "mpp_name", "MPP Name"),
                }
            continue

        def get(i):
            return row[i] if i is not None and i < len(row) else None

        amount = to_decimal(get(idx["amount"]))
        if amount is None:
            continue
        name = get(idx["name"]) or ""
        mpp = get(idx["mpp"]) or ""
        record = None
        keys = []
        for col in idx["codes"]:
            keys.extend(_code_keys(get(col)))
        if not keys:
            continue
        # One shared record per row, registered under every key form, and summed if a member
        # already has one (two windows in the same cycle).
        existing = next((out[k] for k in keys if k in out), None)
        if existing is None:
            record = {"amount": amount, "name": str(name).strip(), "mpp": str(mpp).strip()}
        else:
            existing["amount"] += amount
            record = existing
        for k in keys:
            out[k] = record
    wb.close()
    return out


def parse_demand(demand_files):
    """Yield demand-line dicts from the SUGAM demand sheet(s).

    Columns are found by name (the layout mait-ai emits in dashboard/reports.py::SUGAM_COLUMNS
    and that sap_order.py::parse_zone reads). Blank/spacer rows are skipped.
    """
    for demand_file in demand_files:
        wb = _open_workbook(demand_file, "SUGAM demand sheet")
        ws = wb.active
        idx = None
        for row_no, row in enumerate(ws.iter_rows(values_only=True), start=1):
            if idx is None:
                member_i = _header_index(row, "Member Code", "Member code")
                name_i = _header_index(row, "Product Name", "Product")
                if member_i is not None and name_i is not None:
                    idx = {
                        "date": _header_index(row, "Demand Date", "Date"),
                        "bmc_code": _header_index(row, "BMC Code", "BMC/MCC"),
                        "bmc_name": _header_index(row, "BMC Name"),
                        "mpp_code": _header_index(row, "MPP Code"),
                        "mpp_name": _header_index(row, "MPP Name"),
                        "member": member_i,
                        "member_name": _header_index(row, "Member Name"),
                        "name": name_i,
                        "code": _header_index(row, "Product Code"),
                        "qty": _header_index(row, "Qty", "Quantity"),
                        "status": _header_index(row, "Status"),
                    }
                continue

            def get(key):
                i = idx.get(key)
                return row[i] if i is not None and i < len(row) else None

            member_code = clean_code(get("member"))
            product_name = get("name")
            if not member_code and not product_name:
                continue
            yield {
                "date": get("date"),
                "bmc_code": clean_code(get("bmc_code")),
                "bmc_name": (str(get("bmc_name")).strip() if get("bmc_name") is not None else ""),
                "mpp_code": clean_code(get("mpp_code")),
                "mpp_name": (str(get("mpp_name")).strip() if get("mpp_name") is not None else ""),
                "member_code": member_code,
                "member_name": (
                    str(get("member_name")).strip() if get("member_name") is not None else ""
                ),
                "product_name": (str(product_name).strip() if product_name is not None else ""),
                "product_code": clean_code(get("code")),
                "qty": get("qty"),
                "status": (str(get("status")).strip() if get("status") is not None else ""),
                "row_no": row_no,
            }
        wb.close()


# --------------------------------------------------------------------------
# Removal recommendation
# --------------------------------------------------------------------------
def suggest_removals_rule(lines, deficit):
    """Smallest-rate product first until the removed value covers the deficit.

    ``lines`` are the member's priced (rate-matched) demand lines. Returns the list of lines to
    remove, in removal order. Removing whole lines always covers the deficit, because the deficit
    is the demanded total minus the money and the lines sum to that demanded total.
    """
    order = sorted(lines, key=lambda ln: (ln["rate"], ln["value"], normalize(ln["product_name"])))
    removed, chosen = Decimal("0"), []
    for ln in order:
        if removed >= deficit:
            break
        chosen.append(ln)
        removed += ln["value"]
    return chosen


def _ollama_config():
    enabled = bool(getattr(settings, "OLLAMA_ENABLED", False))
    base = (getattr(settings, "OLLAMA_BASE_URL", "") or "http://localhost:11434").rstrip("/")
    model = getattr(settings, "OLLAMA_MODEL", "") or "llama3.1"
    timeout = float(getattr(settings, "OLLAMA_TIMEOUT", 20) or 20)
    return enabled, base, model, timeout


def suggest_removals_ollama(member_name, lines, money, deficit):
    """Ask a local Ollama model which products to remove; return (chosen_lines, rationale).

    Returns None on any problem (disabled, unreachable, bad JSON, or a set that does not actually
    cover the deficit) so the caller falls back to the deterministic rule. The model only ever
    *chooses among* the member's real lines; the covering math is re-checked here, so an LLM
    mistake can never produce an under-covering recommendation.
    """
    enabled, base, model, timeout = _ollama_config()
    if not enabled:
        return None

    catalogue = [
        {"product": ln["product_name"], "rate": _num(ln["rate"]), "value": _num(ln["value"])}
        for ln in lines
    ]
    prompt = (
        "You help a dairy decide which demanded products to remove so a member's bill fits the "
        "milk money the dairy can deduct.\n"
        f"Member: {member_name or 'unknown'}\n"
        f"Milk money available: {_num(money)}\n"
        f"Demanded total is over by (deficit): {_num(deficit)}\n"
        f"Products demanded (JSON): {json.dumps(catalogue, ensure_ascii=False)}\n\n"
        "Choose the fewest products to remove whose combined value is at least the deficit, "
        "preferring to remove smaller-value items first. Respond with ONLY a JSON object: "
        '{\"remove\": [\"<exact product name>\", ...], \"reason\": \"<one short sentence>\"}.'
    )
    payload = json.dumps(
        {"model": model, "prompt": prompt, "stream": False, "format": "json"}
    ).encode("utf-8")
    try:
        req = urllib.request.Request(
            f"{base}/api/generate", data=payload, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - local, config URL
            body = json.loads(resp.read().decode("utf-8"))
        parsed = json.loads(body.get("response") or "{}")
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return None

    wanted = {normalize(n) for n in (parsed.get("remove") or []) if n}
    if not wanted:
        return None
    chosen = [ln for ln in lines if normalize(ln["product_name"]) in wanted]
    removed = sum((ln["value"] for ln in chosen), Decimal("0"))
    if not chosen or removed < deficit:
        return None  # did not actually settle the bill — fall back to the rule
    reason = str(parsed.get("reason") or "").strip()[:240]
    return chosen, reason


# --------------------------------------------------------------------------
# Compile
# --------------------------------------------------------------------------
# Statuses a member can carry after compiling.
WITHIN = "within"
OVER = "over"
NO_MONEY = "no_money"


def _vendor_for(vendor_by_code, code) -> str:
    """A member's SAP Vendor (KUNNR) from the {member_code: vendor} map, or '' if unknown.

    Tolerant of leading-zero width differences, the same way the money join is.
    """
    if not vendor_by_code:
        return ""
    for key in _code_keys(code):
        vendor = vendor_by_code.get(key)
        if vendor:
            return str(vendor)
    return ""


def compile_demand(
    demand_files, rate_file, money_file, *, approved_only=True, use_ollama=False, vendor_by_code=None
):
    """Build the compiled workbook. Returns (xlsx_bytes, summary).

    ``vendor_by_code`` maps a member code to its SAP Vendor (KUNNR), so the compiled sheet can
    carry the vendor code the office matches a SAP order against. The view builds it from the
    member master; omitted, the vendor columns are simply blank.
    """
    rates = load_rate_master(rate_file)
    money = load_money(money_file)

    ollama_budget = (
        int(getattr(settings, "OLLAMA_MAX_MEMBERS", 40) or 0) if use_ollama else 0
    )

    # Gather lines per member, preserving demand order.
    members: dict[str, dict] = {}
    order: list[str] = []
    summary = {
        "generated_on": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "demand_lines": 0,
        "skipped_status": 0,
        "bad_qty": 0,
        "unmatched_products": {},  # norm name -> {name, code, count}
        "rate_master_count": len(rates),
        "money_member_count": len({id(v) for v in money.values()}),
    }

    for line in parse_demand(demand_files):
        summary["demand_lines"] += 1
        if approved_only and line["status"] and normalize(line["status"]) != "approved":
            summary["skipped_status"] += 1
            continue
        qty = to_qty(line["qty"])
        if qty is None:
            summary["bad_qty"] += 1
            continue

        rate = rates.get(normalize(line["product_name"]))
        if rate is None and line["product_code"]:
            rate = rates.get(normalize(line["product_code"]))
        matched = rate is not None
        if not matched:
            key = normalize(line["product_name"]) or normalize(line["product_code"])
            rec = summary["unmatched_products"].setdefault(
                key, {"name": line["product_name"], "code": line["product_code"], "count": 0}
            )
            rec["count"] += 1

        mc = line["member_code"]
        if mc not in members:
            members[mc] = {
                "member_code": mc,
                "member_name": line["member_name"],
                "mpp_name": line["mpp_name"],
                "bmc_name": line["bmc_name"],
                "lines": [],
            }
            order.append(mc)
        bucket = members[mc]
        if not bucket["member_name"] and line["member_name"]:
            bucket["member_name"] = line["member_name"]
        bucket["lines"].append(
            {
                "product_name": line["product_name"],
                "product_code": line["product_code"],
                "qty": qty,
                "rate": rate if matched else None,
                "value": (qty * rate) if matched else Decimal("0"),
                "matched": matched,
            }
        )

    # Value each member, compare to money, build removals.
    results = []
    totals = {
        "members": len(order),
        "within": 0,
        "over": 0,
        "no_money": 0,
        "total_deficit": Decimal("0"),
    }
    for mc in order:
        m = members[mc]
        priced = [ln for ln in m["lines"] if ln["matched"]]
        total_value = sum((ln["value"] for ln in priced), Decimal("0"))

        money_rec = None
        for key in _code_keys(mc):
            if key in money:
                money_rec = money[key]
                break
        available = money_rec["amount"] if money_rec else None
        if money_rec and not m["member_name"]:
            m["member_name"] = money_rec["name"]
        if money_rec and not m["mpp_name"]:
            m["mpp_name"] = money_rec["mpp"]

        removals, settled, deficit, engine, rationale = [], total_value, Decimal("0"), "", ""
        if available is None:
            # No milk on record: nothing can be deducted from her, so the whole demand has to
            # come off — every product is removed, exactly as an over-budget member whose money
            # is zero. She still carries her own "no milk" reason so the office knows why.
            status = NO_MONEY
            totals["no_money"] += 1
            if priced:
                removals = list(priced)
                deficit = total_value
                settled = Decimal("0")
                totals["total_deficit"] += deficit
        elif total_value > available:
            status = OVER
            totals["over"] += 1
            deficit = total_value - available
            totals["total_deficit"] += deficit
            picked = None
            if use_ollama and ollama_budget > 0:
                ollama_budget -= 1
                picked = suggest_removals_ollama(m["member_name"], priced, available, deficit)
            if picked is not None:
                removals, rationale = picked[0], picked[1]
                engine = "ollama"
            else:
                removals = suggest_removals_rule(priced, deficit)
                engine = "rule"
            removed_value = sum((ln["value"] for ln in removals), Decimal("0"))
            settled = total_value - removed_value
        else:
            status = WITHIN
            totals["within"] += 1

        remove_ids = {id(ln) for ln in removals}
        results.append(
            {
                "member_code": mc,
                "vendor_code": _vendor_for(vendor_by_code, mc),
                "member_name": m["member_name"],
                "mpp_name": m["mpp_name"],
                "bmc_name": m["bmc_name"],
                "lines": m["lines"],
                "priced": priced,
                "total_value": total_value,
                "available": available,
                "status": status,
                "deficit": deficit,
                "removals": removals,
                "remove_ids": remove_ids,
                "settled": settled,
                "engine": engine,
                "rationale": rationale,
            }
        )

    summary.update(
        {
            "members": totals["members"],
            "within_budget": totals["within"],
            "over_budget": totals["over"],
            "no_milk_on_record": totals["no_money"],
            "total_deficit": _num(totals["total_deficit"]),
            "unmatched_total": len(summary["unmatched_products"]),
            "unmatched_products": [
                {"name": r["name"], "code": r["code"], "count": r["count"]}
                for r in list(summary["unmatched_products"].values())[:50]
            ],
            # Everyone who needs a product taken off: the over-budget members AND the ones with
            # no milk on record (whose whole demand comes off, since nothing can be deducted).
            "action_needed": [
                {
                    "member_code": r["member_code"],
                    "vendor_code": r["vendor_code"],
                    "member_name": r["member_name"],
                    "mpp_name": r["mpp_name"],
                    "reason": _STATUS_LABEL[r["status"]],
                    "total_value": _num(r["total_value"]),
                    "available": _num(r["available"]),
                    "deficit": _num(r["deficit"]),
                    "settled": _num(r["settled"]),
                    "remove": [
                        {"product": ln["product_name"], "value": _num(ln["value"])}
                        for ln in r["removals"]
                    ],
                }
                for r in results
                if r["status"] in (OVER, NO_MONEY) and r["removals"]
            ][:500],
        }
    )

    xlsx_bytes = _write_workbook(results, summary)
    return xlsx_bytes, summary


# --------------------------------------------------------------------------
# Workbook
# --------------------------------------------------------------------------
_STATUS_LABEL = {
    WITHIN: "Within budget",
    OVER: "Over budget",
    NO_MONEY: "No milk on record",
}


def _write_workbook(results, summary):
    from openpyxl.styles import Font, PatternFill

    wb = openpyxl.Workbook()
    head = Font(bold=True)
    over_fill = PatternFill("solid", fgColor="FFF3CD")
    remove_fill = PatternFill("solid", fgColor="F8D7DA")

    # --- Sheet 1: Compiled Demand (one row per demand line) -----------------
    ws = wb.active
    ws.title = "Compiled Demand"
    cols = [
        "Member Code", "Vendor Code", "Member Name", "MPP", "Product Name", "Product Code", "Qty",
        "Rate", "Value", "Member Total", "Milk Money", "Status", "Action",
    ]
    ws.append(cols)
    for cell in ws[1]:
        cell.font = head
    for r in results:
        for ln in r["lines"]:
            remove = id(ln) in r["remove_ids"]
            row = [
                r["member_code"], r["vendor_code"], r["member_name"], r["mpp_name"],
                ln["product_name"],
                ln["product_code"], _num(ln["qty"]),
                _num(ln["rate"]) if ln["matched"] else "rate not found",
                _num(ln["value"]) if ln["matched"] else None,
                _num(r["total_value"]), _num(r["available"]),
                _STATUS_LABEL[r["status"]],
                "REMOVE" if remove else ("Keep" if r["status"] in (OVER, NO_MONEY) else ""),
            ]
            ws.append(row)
            if remove:
                for cell in ws[ws.max_row]:
                    cell.fill = remove_fill
            elif r["status"] in (OVER, NO_MONEY):
                for cell in ws[ws.max_row]:
                    cell.fill = over_fill

    # --- Sheet 2: Action Needed (over-budget AND no-milk members) -----------
    ws2 = wb.create_sheet("Action Needed")
    cols2 = [
        "Member Code", "Vendor Code", "Member Name", "MPP", "Reason", "Demanded Value",
        "Milk Money", "Deficit", "Remove These Products", "Removed Value", "Settled Value",
    ]
    ws2.append(cols2)
    for cell in ws2[1]:
        cell.font = head
    for r in results:
        # Over budget, or no milk on record (whole demand removed). Within-budget members are not
        # listed; a no-milk member with no priced lines has nothing to remove, so skip her too.
        if r["status"] not in (OVER, NO_MONEY) or not r["removals"]:
            continue
        removed_value = sum((ln["value"] for ln in r["removals"]), Decimal("0"))
        ws2.append(
            [
                r["member_code"], r["vendor_code"], r["member_name"], r["mpp_name"],
                _STATUS_LABEL[r["status"]],
                _num(r["total_value"]), _num(r["available"]), _num(r["deficit"]),
                ", ".join(ln["product_name"] for ln in r["removals"]),
                _num(removed_value), _num(r["settled"]),
            ]
        )

    # --- Sheet 3: Summary ---------------------------------------------------
    ws3 = wb.create_sheet("Summary")
    rows = [
        ("SUGAM DEMAND — COMPILED", ""),
        ("Generated on", summary["generated_on"]),
        ("Members", summary["members"]),
        ("Within budget", summary["within_budget"]),
        ("Over budget", summary["over_budget"]),
        ("No milk on record", summary["no_milk_on_record"]),
        ("Total deficit (₹)", summary["total_deficit"]),
        ("Demand lines read", summary["demand_lines"]),
        ("Skipped (not Approved)", summary["skipped_status"]),
        ("Skipped (bad quantity)", summary["bad_qty"]),
        ("Products in rate master", summary["rate_master_count"]),
        ("Members in money sheet", summary["money_member_count"]),
        ("Products with no rate", summary["unmatched_total"]),
    ]
    for label, value in rows:
        ws3.append([label, value])
    ws3["A1"].font = head
    if summary["unmatched_products"]:
        ws3.append([])
        ws3.append(["Products with no rate (not valued):", "count"])
        ws3[ws3.max_row][0].font = head
        for rec in summary["unmatched_products"]:
            ws3.append([rec["name"] or rec["code"], rec["count"]])

    # Readable widths.
    for sheet in (ws, ws2, ws3):
        for i, _ in enumerate(sheet[1], start=1):
            sheet.column_dimensions[openpyxl.utils.get_column_letter(i)].width = 20

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
