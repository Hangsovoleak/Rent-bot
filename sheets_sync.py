"""Google Sheets import and 2-way write-back via Apps Script HTTP bridge."""
import argparse
import logging
import os
import random
import re
from datetime import date, datetime
from typing import Any

import httpx
from dotenv import load_dotenv

import db

log = logging.getLogger("rent-bot.sheets")

BRIDGE_TIMEOUT = 20.0

STATUS_OCCUPIED_KM = "មានអ្នកជួល"
STATUS_VACANT_KM = "ទំនេរ"
PAY_PAID_KM = "បង់រួច"
PAY_UNPAID_KM = "មិនទាន់បង់"
PAY_METHOD_CASH_KM = "សាច់ប្រាក់ (Cash)"

_NUM_STRIP_RE = re.compile(r"(khr|usd|៛|\$|,|\s+)", re.IGNORECASE)
_REC_ROOM_RE = re.compile(r"^REC-\d{6}-([A-Z0-9-]+)-\d+$", re.IGNORECASE)
_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


# ---------- parsing helpers ----------

def parse_int_khr(val: object, default: int = 0) -> int:
    """Parse integer values like '1,500 KHR', '5,000 ៛', '4,100', or blanks."""
    if val is None:
        return default
    cleaned = _NUM_STRIP_RE.sub("", str(val))
    if not cleaned:
        return default
    try:
        return int(round(float(cleaned)))
    except ValueError:
        return default


def parse_float_usd(val: object, default: float = 0.0) -> float:
    if val is None:
        return default
    cleaned = _NUM_STRIP_RE.sub("", str(val))
    if not cleaned:
        return default
    try:
        return round(float(cleaned), 2)
    except ValueError:
        return default


def _cell(row: list[Any], idx: int) -> str:
    if idx >= len(row) or row[idx] is None:
        return ""
    return str(row[idx]).strip()


def _extract_room_no(record_id: str) -> str:
    if m := _REC_ROOM_RE.match(record_id.strip()):
        return m.group(1).upper()
    return ""


def _parse_room_status(raw: str) -> str:
    text = raw.strip()
    if text == STATUS_VACANT_KM or text.lower() == "vacant":
        return "VACANT"
    if text in (STATUS_OCCUPIED_KM, "មានមនុស្សនៅ") or text.lower() == "occupied":
        return "OCCUPIED"
    return "OCCUPIED"


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _today_str() -> str:
    return date.today().isoformat()


# ---------- configuration ----------

def _config() -> tuple[str, str]:
    url = os.getenv("SHEET_BRIDGE_URL", "").strip()
    secret = os.getenv("SHEET_SYNC_SECRET", "").strip()
    return url, secret


def is_configured() -> bool:
    url, secret = _config()
    return bool(url and secret)


def fetch_sheet_data() -> dict[str, Any]:
    """Fetch Settings, Rooms, MonthlyRecords, and Payments from the Apps Script bridge."""
    url, secret = _config()
    if not url or not secret:
        raise RuntimeError("Missing SHEET_BRIDGE_URL or SHEET_SYNC_SECRET in .env")
    resp = httpx.get(
        url,
        params={"secret": secret},
        follow_redirects=True,
        timeout=BRIDGE_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict) or data.get("ok") is not True:
        err = data.get("error", "unexpected response") if isinstance(data, dict) else "invalid JSON"
        raise RuntimeError(f"Sheet bridge returned error: {err}")
    return data


# ---------- sheet parsers ----------

def parse_settings(rows: list[list[Any]]) -> dict[str, Any]:
    kv: dict[str, str] = {}
    for row in rows:
        key = _cell(row, 0)
        if not key or key.lower() == "setting key":
            continue
        kv[key] = _cell(row, 1)
    return {
        "elec_rate_khr": parse_int_khr(kv.get("Electricity Rate (KHR/kWh)"), 1500),
        "water_rate_khr": parse_int_khr(kv.get("Water Fee (KHR)"), 5000),
        "property_name": kv.get("Property Name", ""),
        "owner_name": kv.get("Owner Name", ""),
        "owner_phone": kv.get("Owner Phone", ""),
    }


def parse_payments(rows: list[list[Any]]) -> dict[str, dict[str, Any]]:
    """Aggregate Payments tab (A:J) by Record ID."""
    totals: dict[str, dict[str, Any]] = {}
    for row in rows[1:]:
        record_id = _cell(row, 1)
        if not record_id:
            continue
        entry = totals.setdefault(
            record_id, {"paid_usd": 0.0, "paid_khr": 0, "paid_at": ""}
        )
        entry["paid_usd"] = round(entry["paid_usd"] + parse_float_usd(_cell(row, 4), 0.0), 2)
        entry["paid_khr"] += parse_int_khr(_cell(row, 5), 0)
        ts = _cell(row, 9) or _cell(row, 6)
        if ts and ts >= entry["paid_at"]:
            entry["paid_at"] = ts
    return totals


# ---------- import (Sheet -> SQLite) ----------

def import_from_sheet(data: dict[str, Any] | None = None) -> dict[str, int]:
    """Idempotently import settings, rooms, monthly_records, and payments into SQLite."""
    payload = data if data is not None else fetch_sheet_data()
    settings = parse_settings(payload.get("settings") or [])
    default_elec_rate = settings["elec_rate_khr"]
    default_water_rate = settings["water_rate_khr"]

    rooms_rows = payload.get("rooms") or []
    payments_by_record = parse_payments(payload.get("payments") or [])
    record_rows = payload.get("monthly_records") or []

    room_id_map: dict[str, str] = {}
    room_info_map: dict[str, dict[str, Any]] = {}
    rooms_imported = 0

    for row in rooms_rows[1:]:
        sheet_room_id = _cell(row, 0).upper()
        room_no = _cell(row, 1).upper()
        if not sheet_room_id and not room_no:
            continue
        if not room_no:
            continue
        tenant_name = _cell(row, 2) or _cell(row, 8) or "---"
        tenant_phone = _cell(row, 3) or _cell(row, 9) or "---"
        rent_usd = parse_float_usd(_cell(row, 4), 30.0)
        raw_water = _cell(row, 5)
        water_rate = parse_int_khr(raw_water, default_water_rate) if raw_water else default_water_rate
        status = _parse_room_status(_cell(row, 6))
        raw_people = _cell(row, 10)
        occupants = parse_int_khr(raw_people, 1) if raw_people else 1

        db.upsert_room_from_sheet(
            room_no=room_no,
            sheet_room_id=sheet_room_id or None,
            tenant_name=tenant_name,
            tenant_phone=tenant_phone,
            rent_usd=rent_usd,
            occupants=occupants,
            water_rate_khr=water_rate,
            elec_rate_khr=default_elec_rate,
            status=status,
        )
        if sheet_room_id:
            room_id_map[sheet_room_id] = room_no
        room_info_map[room_no] = {
            "tenant_name": tenant_name,
            "tenant_phone": tenant_phone,
            "water_rate_khr": water_rate,
        }
        rooms_imported += 1

    latest_meter_by_room: dict[str, tuple[str, int]] = {}
    invoices_imported = 0
    unpaid_count = 0

    for row in record_rows[1:]:
        receipt_no = _cell(row, 0)
        billing_month = _cell(row, 2)
        if not receipt_no or not billing_month:
            continue
        if not _MONTH_RE.match(billing_month):
            log.warning("Skipping monthly_records row with invalid month: %s (%s)",
                        receipt_no, billing_month)
            continue
        sheet_room_id = _cell(row, 1).upper()
        room_no = room_id_map.get(sheet_room_id) or _extract_room_no(receipt_no)
        if not room_no:
            log.warning("Skipping monthly_records row with unknown room: %s", receipt_no)
            continue

        prev_meter = parse_int_khr(_cell(row, 3), 0)
        curr_meter = parse_int_khr(_cell(row, 4), 0)
        raw_kwh = _cell(row, 5)
        elec_kwh = (parse_int_khr(raw_kwh, max(0, curr_meter - prev_meter))
                    if raw_kwh else max(0, curr_meter - prev_meter))
        raw_elec_rate = _cell(row, 6)
        elec_rate_khr = (parse_int_khr(raw_elec_rate, default_elec_rate)
                         if raw_elec_rate else default_elec_rate)
        raw_elec_fee = _cell(row, 7)
        elec_total_khr = (parse_int_khr(raw_elec_fee, elec_kwh * elec_rate_khr)
                          if raw_elec_fee else elec_kwh * elec_rate_khr)
        water_total_khr = parse_int_khr(_cell(row, 8), 0)
        rent_usd = parse_float_usd(_cell(row, 9), 0.0)
        raw_total_usd = _cell(row, 10)
        total_usd = parse_float_usd(raw_total_usd, rent_usd) if raw_total_usd else rent_usd
        raw_total_khr = _cell(row, 11)
        total_khr = (parse_int_khr(raw_total_khr, water_total_khr + elec_total_khr)
                     if raw_total_khr else water_total_khr + elec_total_khr)
        issue_date = _cell(row, 12) or _today_str()
        status = "PAID" if PAY_PAID_KM in _cell(row, 13) else "UNPAID"
        payment_date = _cell(row, 14)

        room_info = room_info_map.get(room_no, {})
        raw_water_rate = _cell(row, 19)
        if raw_water_rate:
            water_rate_khr = parse_int_khr(raw_water_rate, default_water_rate)
        else:
            water_rate_khr = room_info.get("water_rate_khr", default_water_rate)

        raw_people = _cell(row, 18)
        if raw_people:
            occupants = parse_int_khr(raw_people, 1)
        elif water_rate_khr > 0:
            occupants = max(1, round(water_total_khr / water_rate_khr))
        else:
            occupants = 1

        pay = payments_by_record.get(receipt_no)
        if pay:
            paid_usd = pay["paid_usd"]
            paid_khr = pay["paid_khr"]
            paid_at = pay["paid_at"] or payment_date or None
        elif status == "PAID":
            paid_usd = total_usd
            paid_khr = total_khr
            paid_at = payment_date or None
        else:
            paid_usd = 0.0
            paid_khr = 0
            paid_at = None

        db.upsert_invoice_from_sheet({
            "receipt_no": receipt_no,
            "room_no": room_no,
            "billing_month": billing_month,
            "issue_date": issue_date,
            "tenant_name": room_info.get("tenant_name", "---"),
            "tenant_phone": room_info.get("tenant_phone", "---"),
            "rent_usd": rent_usd,
            "occupants": occupants,
            "water_rate_khr": water_rate_khr,
            "water_total_khr": water_total_khr,
            "prev_meter": prev_meter,
            "curr_meter": curr_meter,
            "elec_kwh": elec_kwh,
            "elec_rate_khr": elec_rate_khr,
            "elec_total_khr": elec_total_khr,
            "total_usd": total_usd,
            "total_khr": total_khr,
            "paid_usd": paid_usd,
            "paid_khr": paid_khr,
            "status": status,
            "paid_at": paid_at,
        })
        invoices_imported += 1
        if status != "PAID":
            unpaid_count += 1

        candidate = (billing_month, curr_meter)
        prev_best = latest_meter_by_room.get(room_no)
        if prev_best is None or candidate > prev_best:
            latest_meter_by_room[room_no] = candidate

    for room_no in room_info_map:
        latest = latest_meter_by_room.get(room_no)
        db.set_room_last_meter(room_no, latest[1] if latest else 0)

    return {
        "rooms_imported": rooms_imported,
        "invoices_imported": invoices_imported,
        "unpaid_count": unpaid_count,
    }


# ---------- write-back helpers (Bot -> Bridge) ----------

def _resolve_sheet_room_id(inv: dict[str, Any], room: dict[str, Any] | None = None) -> str:
    if room and room.get("sheet_room_id"):
        return str(room["sheet_room_id"]).upper()
    local = db.get_room(inv["room_no"])
    if local and local.get("sheet_room_id"):
        return str(local["sheet_room_id"]).upper()
    return inv["room_no"]


def build_monthly_record_row(
    inv: dict[str, Any], sheet_room_id: str, created_at: str = "", updated_at: str = ""
) -> list[Any]:
    now = updated_at or _now_str()
    created = created_at or now
    status_km = PAY_PAID_KM if inv["status"] == "PAID" else PAY_UNPAID_KM
    return [
        inv["receipt_no"],
        sheet_room_id,
        inv["billing_month"],
        inv["prev_meter"],
        inv["curr_meter"],
        inv["elec_kwh"],
        inv["elec_rate_khr"],
        inv["elec_total_khr"],
        inv["water_total_khr"],
        round(float(inv["rent_usd"]), 2),
        round(float(inv["total_usd"]), 2),
        int(inv["total_khr"]),
        inv["issue_date"],
        status_km,
        inv.get("paid_at") or "",
        "",
        created,
        now,
        int(inv["occupants"]),
        int(inv["water_rate_khr"]),
    ]


def build_payment_row(
    inv: dict[str, Any], sheet_room_id: str, amount_usd: float, amount_khr: int,
    payment_date: str = "", created_at: str = "", payment_id: str = "",
) -> list[Any]:
    pay_date = payment_date or _today_str()
    now = created_at or _now_str()
    pid = payment_id or f"PAY-{pay_date.replace('-', '')}-{random.randint(10000, 99999)}"
    return [
        pid,
        inv["receipt_no"],
        sheet_room_id,
        inv["billing_month"],
        round(float(amount_usd), 2),
        int(amount_khr),
        pay_date,
        PAY_METHOD_CASH_KM,
        "",
        now,
    ]


def _post_bridge(payload: dict[str, Any]) -> dict[str, Any] | None:
    url, secret = _config()
    if not url or not secret:
        return None
    body = {"secret": secret, **payload}
    resp = httpx.post(
        url,
        json=body,
        follow_redirects=True,
        timeout=BRIDGE_TIMEOUT,
    )
    resp.raise_for_status()
    result = resp.json()
    if isinstance(result, dict) and result.get("ok") is False:
        raise RuntimeError(f"Bridge rejected {payload.get('action')}: {result.get('error')}")
    return result if isinstance(result, dict) else {"ok": True}


def sync_room(room: dict[str, Any]) -> bool:
    """Mirror a room add/edit/rate/move-in/vacate mutation to the Apps Script bridge."""
    if not is_configured():
        return False
    try:
        room_no = room["room_no"].strip().upper()
        sheet_room_id = (room.get("sheet_room_id") or "").strip().upper()
        status_km = STATUS_VACANT_KM if room.get("status") == "VACANT" else STATUS_OCCUPIED_KM
        result = _post_bridge({
            "action": "upsert_room",
            "room": {
                "sheet_room_id": sheet_room_id,
                "room_no": room_no,
                "tenant_name": room["tenant_name"],
                "tenant_phone": room["tenant_phone"],
                "rent_usd": round(float(room["rent_usd"]), 2),
                "water_rate_khr": int(room["water_rate_khr"]),
                "water_fee_str": f"{int(room['water_rate_khr']):,} KHR",
                "elec_rate_khr": int(room["elec_rate_khr"]),
                "status": status_km,
                "occupants": int(room["occupants"]),
                "last_elec_meter": int(room["last_elec_meter"]),
            },
        })
        if result and not sheet_room_id and result.get("sheet_room_id"):
            db.assign_sheet_room_id(room_no, str(result["sheet_room_id"]).upper())
        return result is not None
    except Exception:
        log.warning("Failed to sync room %s via sheet bridge", room.get("room_no"), exc_info=True)
        return False


def sync_invoice(inv: dict[str, Any], room: dict[str, Any] | None = None) -> bool:
    """Send a 20-column MonthlyRecords row (A:T) to the Apps Script bridge."""
    if not is_configured():
        return False
    try:
        sheet_room_id = _resolve_sheet_room_id(inv, room)
        row = build_monthly_record_row(inv, sheet_room_id)
        result = _post_bridge({"action": "upsert_record", "row": row})
        return result is not None
    except Exception:
        log.warning("Failed to sync invoice %s via sheet bridge", inv.get("receipt_no"), exc_info=True)
        return False


def sync_payment(inv: dict[str, Any], room: dict[str, Any] | None = None) -> bool:
    """Send payment confirmation and a 10-column Payments row (A:J) to the bridge."""
    if not is_configured():
        return False
    try:
        sheet_room_id = _resolve_sheet_room_id(inv, room)
        now = _now_str()
        paid_date = (inv.get("paid_at") or _today_str())[:10]
        payment_row = build_payment_row(
            inv,
            sheet_room_id,
            float(inv["total_usd"]),
            int(inv["total_khr"]),
            payment_date=paid_date,
            created_at=now,
        )
        result = _post_bridge({
            "action": "mark_paid",
            "payment": {
                "record_id": inv["receipt_no"],
                "payment_date": paid_date,
                "updated_at": now,
                "payment_row": payment_row,
            },
        })
        return result is not None
    except Exception:
        log.warning("Failed to sync payment %s via sheet bridge", inv.get("receipt_no"), exc_info=True)
        return False


# ---------- CLI ----------

def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # URLs contain SHEET_SYNC_SECRET
    load_dotenv()
    parser = argparse.ArgumentParser(description="Sync rent-bot SQLite DB with Apps Script bridge.")
    parser.add_argument("--import", dest="do_import", action="store_true",
                        help="Import settings, rooms, monthly_records, and payments into rental.db")
    args = parser.parse_args()
    if not args.do_import:
        parser.print_help()
        return
    db.init_db()
    result = import_from_sheet()
    print("Google Sheets bridge import complete")
    print("-" * 36)
    print(f"{'Rooms imported':<22}: {result['rooms_imported']}")
    print(f"{'Invoices imported':<22}: {result['invoices_imported']}")
    print(f"{'Unpaid invoices':<22}: {result['unpaid_count']}")


if __name__ == "__main__":
    main()
