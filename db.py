"""SQLite storage: rooms and monthly invoices."""
import random
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator

DB_PATH = Path(__file__).with_name("rental.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS rooms (
    room_no TEXT PRIMARY KEY,
    tenant_name TEXT NOT NULL DEFAULT '---',
    tenant_phone TEXT NOT NULL DEFAULT '---',
    rent_usd REAL NOT NULL DEFAULT 30.0,
    occupants INTEGER NOT NULL DEFAULT 1,
    water_rate_khr INTEGER NOT NULL DEFAULT 5000,
    elec_rate_khr INTEGER NOT NULL DEFAULT 1500,
    last_elec_meter INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'OCCUPIED',
    vacated_at TEXT,
    tenant_seq INTEGER NOT NULL DEFAULT 1,
    sheet_room_id TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tenant_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    room_no TEXT NOT NULL,
    tenant_name TEXT NOT NULL,
    tenant_phone TEXT NOT NULL,
    rent_usd REAL NOT NULL,
    occupants INTEGER NOT NULL,
    last_elec_meter INTEGER NOT NULL,
    vacated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_no TEXT UNIQUE NOT NULL,
    room_no TEXT NOT NULL,
    billing_month TEXT NOT NULL,
    issue_date TEXT NOT NULL,
    tenant_name TEXT NOT NULL,
    tenant_phone TEXT NOT NULL,
    rent_usd REAL NOT NULL,
    occupants INTEGER NOT NULL,
    water_rate_khr INTEGER NOT NULL,
    water_total_khr INTEGER NOT NULL,
    prev_meter INTEGER NOT NULL,
    curr_meter INTEGER NOT NULL,
    elec_kwh INTEGER NOT NULL,
    elec_rate_khr INTEGER NOT NULL,
    elec_total_khr INTEGER NOT NULL,
    total_usd REAL NOT NULL,
    total_khr INTEGER NOT NULL,
    paid_usd REAL NOT NULL DEFAULT 0.0,
    paid_khr INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'UNPAID',
    paid_at TEXT,
    tenant_seq INTEGER NOT NULL DEFAULT 1,
    UNIQUE(room_no, billing_month)
);
"""


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        with conn:  # commit or rollback
            yield conn
    finally:
        conn.close()


def _all(sql: str, *args: Any) -> list[dict[str, Any]]:
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql, args)]


def _one(sql: str, *args: Any) -> dict[str, Any] | None:
    rows = _all(sql, *args)
    return rows[0] if rows else None


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _migrate(conn: sqlite3.Connection) -> None:
    room_cols = {row["name"] for row in conn.execute("PRAGMA table_info(rooms)")}
    if "status" not in room_cols:
        conn.execute("ALTER TABLE rooms ADD COLUMN status TEXT NOT NULL DEFAULT 'OCCUPIED'")
    if "vacated_at" not in room_cols:
        conn.execute("ALTER TABLE rooms ADD COLUMN vacated_at TEXT")
    if "tenant_seq" not in room_cols:
        conn.execute("ALTER TABLE rooms ADD COLUMN tenant_seq INTEGER NOT NULL DEFAULT 1")
    if "sheet_room_id" not in room_cols:
        conn.execute("ALTER TABLE rooms ADD COLUMN sheet_room_id TEXT")
    inv_cols = {row["name"] for row in conn.execute("PRAGMA table_info(invoices)")}
    if "tenant_seq" not in inv_cols:
        conn.execute("ALTER TABLE invoices ADD COLUMN tenant_seq INTEGER NOT NULL DEFAULT 1")


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)


def _next_sheet_room_id(conn: sqlite3.Connection) -> str:
    nums = []
    for row in conn.execute("SELECT sheet_room_id FROM rooms WHERE sheet_room_id IS NOT NULL"):
        if m := re.fullmatch(r"RM-(\d+)", str(row["sheet_room_id"]).strip().upper()):
            nums.append(int(m.group(1)))
    return f"RM-{max(nums, default=0) + 1:02d}"


def assign_sheet_room_id(room_no: str, sheet_room_id: str) -> None:
    with connect() as conn:
        conn.execute("UPDATE rooms SET sheet_room_id=?, updated_at=? WHERE room_no=?",
                     (sheet_room_id, _now(), room_no.strip().upper()))


def upsert_room(room_no: str, tenant_name: str, tenant_phone: str, rent_usd: float,
                occupants: int, last_elec_meter: int, water_rate_khr: int = 5000,
                elec_rate_khr: int = 1500, sheet_room_id: str | None = None) -> dict[str, Any]:
    key = room_no.strip().upper()
    with connect() as conn:
        existing = conn.execute("SELECT sheet_room_id FROM rooms WHERE room_no=?", (key,)).fetchone()
        resolved_sheet_id = sheet_room_id or (existing["sheet_room_id"] if existing else None)
        if not resolved_sheet_id:
            resolved_sheet_id = _next_sheet_room_id(conn)
        conn.execute(
            """INSERT INTO rooms (room_no, tenant_name, tenant_phone, rent_usd, occupants,
                   water_rate_khr, elec_rate_khr, last_elec_meter, sheet_room_id, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(room_no) DO UPDATE SET
                   tenant_name=excluded.tenant_name, tenant_phone=excluded.tenant_phone,
                   rent_usd=excluded.rent_usd, occupants=excluded.occupants,
                   water_rate_khr=excluded.water_rate_khr, elec_rate_khr=excluded.elec_rate_khr,
                   last_elec_meter=excluded.last_elec_meter,
                   sheet_room_id=COALESCE(excluded.sheet_room_id, rooms.sheet_room_id),
                   updated_at=excluded.updated_at""",
            (key, tenant_name, tenant_phone, round(rent_usd, 2), occupants,
             water_rate_khr, elec_rate_khr, last_elec_meter, resolved_sheet_id, _now()),
        )
    return get_room(key)


def upsert_room_from_sheet(
    room_no: str,
    sheet_room_id: str | None,
    tenant_name: str,
    tenant_phone: str,
    rent_usd: float,
    occupants: int,
    water_rate_khr: int,
    elec_rate_khr: int,
    status: str,
) -> dict[str, Any]:
    """Idempotent room import that preserves tenant_seq and existing last_elec_meter."""
    key = room_no.strip().upper()
    now = _now()
    with connect() as conn:
        existing = conn.execute(
            "SELECT last_elec_meter, vacated_at, sheet_room_id FROM rooms WHERE room_no=?", (key,)
        ).fetchone()
        resolved_id = sheet_room_id or (existing["sheet_room_id"] if existing else None)
        if not resolved_id:
            resolved_id = _next_sheet_room_id(conn)
        if status == "VACANT":
            vacated_at = existing["vacated_at"] if (existing and existing["vacated_at"]) else now
        else:
            vacated_at = None
        last_meter = existing["last_elec_meter"] if existing else 0
        conn.execute(
            """INSERT INTO rooms (room_no, tenant_name, tenant_phone, rent_usd, occupants,
                   water_rate_khr, elec_rate_khr, last_elec_meter, status, vacated_at,
                   sheet_room_id, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(room_no) DO UPDATE SET
                   tenant_name=excluded.tenant_name,
                   tenant_phone=excluded.tenant_phone,
                   rent_usd=excluded.rent_usd,
                   occupants=excluded.occupants,
                   water_rate_khr=excluded.water_rate_khr,
                   elec_rate_khr=excluded.elec_rate_khr,
                   status=excluded.status,
                   vacated_at=excluded.vacated_at,
                   sheet_room_id=COALESCE(excluded.sheet_room_id, rooms.sheet_room_id),
                   updated_at=excluded.updated_at""",
            (key, tenant_name, tenant_phone, round(rent_usd, 2), occupants,
             water_rate_khr, elec_rate_khr, last_meter, status, vacated_at, resolved_id, now),
        )
    return get_room(key)


def set_room_last_meter(room_no: str, meter: int) -> None:
    with connect() as conn:
        conn.execute("UPDATE rooms SET last_elec_meter=?, updated_at=? WHERE room_no=?",
                     (meter, _now(), room_no.strip().upper()))


def upsert_invoice_from_sheet(data: dict[str, Any]) -> dict[str, Any]:
    """Idempotent invoice import keyed by receipt_no or (room_no, billing_month)."""
    key_room = data["room_no"].strip().upper()
    payload = {**data, "room_no": key_room}
    with connect() as conn:
        existing = conn.execute(
            "SELECT id, tenant_seq FROM invoices WHERE receipt_no=? OR (room_no=? AND billing_month=?)",
            (payload["receipt_no"], key_room, payload["billing_month"]),
        ).fetchone()
        if existing:
            sets = ", ".join(f"{k}=?" for k in payload)
            conn.execute(f"UPDATE invoices SET {sets} WHERE id=?", (*payload.values(), existing["id"]))
            invoice_id = existing["id"]
        else:
            room_row = conn.execute("SELECT tenant_seq FROM rooms WHERE room_no=?", (key_room,)).fetchone()
            payload["tenant_seq"] = room_row["tenant_seq"] if room_row else 1
            marks = ",".join("?" * len(payload))
            invoice_id = conn.execute(
                f"INSERT INTO invoices ({','.join(payload)}) VALUES ({marks})", tuple(payload.values())
            ).lastrowid
    return get_invoice_by_id(invoice_id)


def get_room(room_no: str) -> dict[str, Any] | None:
    return _one("SELECT * FROM rooms WHERE room_no=?", room_no.strip().upper())


def list_rooms(active_only: bool = False) -> list[dict[str, Any]]:
    if active_only:
        return _all("SELECT * FROM rooms WHERE status!='VACANT' ORDER BY room_no")
    return _all("SELECT * FROM rooms ORDER BY room_no")


def update_room_rates(room_no: str, water_rate_khr: int, elec_rate_khr: int) -> dict[str, Any] | None:
    if water_rate_khr < 0 or elec_rate_khr < 0:
        raise ValueError("តម្លៃទឹក និងភ្លើងមិនអាចតិចជាង 0 បានទេ។")
    key = room_no.strip().upper()
    with connect() as conn:
        conn.execute(
            """UPDATE rooms SET water_rate_khr=?, elec_rate_khr=?, updated_at=?
               WHERE room_no=?""",
            (water_rate_khr, elec_rate_khr, _now(), key),
        )
    return get_room(key)


def vacate_room(room_no: str) -> dict[str, Any] | None:
    """Mark an occupied room vacant and archive its tenant info. Idempotent."""
    key = room_no.strip().upper()
    now = _now()
    with connect() as conn:
        row = conn.execute("SELECT * FROM rooms WHERE room_no=?", (key,)).fetchone()
        if not row:
            return None
        if row["status"] == "VACANT":
            return dict(row)
        conn.execute(
            """INSERT INTO tenant_history
               (room_no, tenant_name, tenant_phone, rent_usd, occupants, last_elec_meter, vacated_at)
               VALUES (?,?,?,?,?,?,?)""",
            (row["room_no"], row["tenant_name"], row["tenant_phone"], row["rent_usd"],
             row["occupants"], row["last_elec_meter"], now),
        )
        conn.execute(
            """UPDATE rooms SET tenant_name='---', tenant_phone='---', occupants=0,
                   status='VACANT', vacated_at=?, updated_at=?
               WHERE room_no=?""",
            (now, now, key),
        )
    return get_room(key)


def move_in_tenant(room_no: str, tenant_name: str, tenant_phone: str, rent_usd: float,
                   occupants: int, start_meter: int) -> dict[str, Any] | None:
    """Assign a new tenant and starting meter to a room while preserving its rates and history."""
    key = room_no.strip().upper()
    with connect() as conn:
        cur = conn.execute(
            """UPDATE rooms SET tenant_name=?, tenant_phone=?, rent_usd=?, occupants=?,
                   last_elec_meter=?, status='OCCUPIED', vacated_at=NULL,
                   tenant_seq=tenant_seq+1, updated_at=?
               WHERE room_no=?""",
            (tenant_name, tenant_phone, round(rent_usd, 2), occupants, start_meter, _now(), key),
        )
        if cur.rowcount == 0:
            return None
    return get_room(key)


def list_tenant_history(room_no: str) -> list[dict[str, Any]]:
    return _all("SELECT * FROM tenant_history WHERE room_no=? ORDER BY id DESC",
                room_no.strip().upper())


def count_unpaid_invoices_for_room(room_no: str) -> int:
    row = _one("SELECT COUNT(*) AS n FROM invoices WHERE room_no=? AND status!='PAID'",
               room_no.strip().upper())
    return int(row["n"]) if row else 0


def count_invoices_for_room(room_no: str) -> int:
    row = _one("SELECT COUNT(*) AS n FROM invoices WHERE room_no=?",
               room_no.strip().upper())
    return int(row["n"]) if row else 0


def get_invoice_by_room_month(room_no: str, month: str) -> dict[str, Any] | None:
    return _one("SELECT * FROM invoices WHERE room_no=? AND billing_month=?",
                room_no.strip().upper(), month)


def get_invoice_by_id(invoice_id: int) -> dict[str, Any] | None:
    return _one("SELECT * FROM invoices WHERE id=?", invoice_id)


def list_invoices_by_month(month: str) -> list[dict[str, Any]]:
    return _all("SELECT * FROM invoices WHERE billing_month=? ORDER BY room_no", month)


def list_unpaid_invoices(month: str) -> list[dict[str, Any]]:
    return _all("SELECT * FROM invoices WHERE billing_month=? AND status!='PAID' ORDER BY room_no", month)


def summarize_month(month: str) -> dict[str, Any]:
    """Monthly billed, paid, and remaining totals with USD and KHR kept separate."""
    invs = list_invoices_by_month(month)
    paid_count = sum(1 for i in invs if i["status"] == "PAID")
    collected_usd = round(sum(i["paid_usd"] for i in invs), 2)
    collected_khr = sum(i["paid_khr"] for i in invs)
    remaining_usd = round(sum(max(0.0, i["total_usd"] - i["paid_usd"]) for i in invs), 2)
    remaining_khr = sum(max(0, i["total_khr"] - i["paid_khr"]) for i in invs)
    return {
        "month": month,
        "billed_count": len(invs),
        "paid_count": paid_count,
        "unpaid_count": len(invs) - paid_count,
        "collected_usd": collected_usd,
        "collected_khr": collected_khr,
        "remaining_usd": remaining_usd,
        "remaining_khr": remaining_khr,
    }


def billing_block_reason(room_no: str, month: str) -> str | None:
    """Why this room/month must not be billed or re-billed, or None if allowed."""
    room = get_room(room_no)
    if room and room["status"] == "VACANT":
        return "បន្ទប់នេះទំនេរ មិនអាចគិតលុយបានទេ។"
    existing = get_invoice_by_room_month(room_no, month)
    if existing and room and existing["tenant_seq"] != room["tenant_seq"]:
        return (f"ខែ {month} មានវិក្កយបត្រអ្នកជួលមុនរួចហើយ មិនអាចកែ ឬគិតថ្មីជាន់គ្នាបានទេ។ "
                f"សូមគិតចាប់ពីខែបន្ទាប់ដោយប្រើលេខកុងទ័រចាប់ផ្ដើម ({room['last_elec_meter']})។")
    if existing and existing["status"] == "PAID":
        return "វិក្កយបត្រខែនេះបានបង់រួចហើយ មិនអាចកែបានទេ។"
    if _one("SELECT 1 FROM invoices WHERE room_no=? AND billing_month>?",
            room_no.strip().upper(), month):
        return "បន្ទប់នេះបានគិតលុយខែក្រោយរួចហើយ មិនអាចគិត ឬកែខែនេះបានទេ។"
    return None


def create_or_update_invoice(
    room_no: str,
    month: str,
    new_meter: int,
    prev_meter_override: int | None = None,
    occupants_override: int | None = None,
) -> dict[str, Any]:
    room = get_room(room_no)
    if not room:
        raise ValueError(f"រកមិនឃើញបន្ទប់ {room_no}។")
    if reason := billing_block_reason(room["room_no"], month):
        raise ValueError(reason)

    existing = get_invoice_by_room_month(room["room_no"], month)
    # Re-billing the same month keeps the original previous reading unless overridden.
    if prev_meter_override is not None:
        if prev_meter_override < 0:
            raise ValueError("លេខកុងទ័រចាស់មិនអាចតិចជាង 0 បានទេ។")
        prev = prev_meter_override
    else:
        prev = existing["prev_meter"] if existing else room["last_elec_meter"]
    if new_meter < 0:
        raise ValueError("លេខកុងទ័រថ្មីមិនអាចតិចជាង 0 បានទេ។")
    if new_meter < prev:
        raise ValueError(f"លេខកុងទ័រថ្មី ({new_meter}) មិនអាចតូចជាងលេខចាស់ ({prev}) បានទេ។")

    if occupants_override is not None:
        if occupants_override < 0:
            raise ValueError("ចំនួនអ្នកស្នាក់នៅមិនអាចតិចជាង 0 បានទេ។")
        occupants = occupants_override
    else:
        occupants = room["occupants"]

    kwh = new_meter - prev
    water = occupants * room["water_rate_khr"]
    elec = kwh * room["elec_rate_khr"]
    data = {
        "issue_date": date.today().isoformat(),
        "tenant_name": room["tenant_name"], "tenant_phone": room["tenant_phone"],
        "rent_usd": room["rent_usd"], "occupants": occupants,
        "water_rate_khr": room["water_rate_khr"], "water_total_khr": water,
        "prev_meter": prev, "curr_meter": new_meter, "elec_kwh": kwh,
        "elec_rate_khr": room["elec_rate_khr"], "elec_total_khr": elec,
        "total_usd": room["rent_usd"], "total_khr": water + elec,
    }
    with connect() as conn:
        if existing:
            sets = ", ".join(f"{k}=?" for k in data)
            conn.execute(f"UPDATE invoices SET {sets} WHERE id=?", (*data.values(), existing["id"]))
            invoice_id = existing["id"]
        else:
            data["receipt_no"] = (f"REC-{month.replace('-', '')}-{room['room_no']}-"
                                  f"{random.randint(1000, 9999)}")
            data["room_no"], data["billing_month"] = room["room_no"], month
            data["tenant_seq"] = room["tenant_seq"]
            marks = ",".join("?" * len(data))
            invoice_id = conn.execute(
                f"INSERT INTO invoices ({','.join(data)}) VALUES ({marks})", tuple(data.values())
            ).lastrowid
        conn.execute(
            "UPDATE rooms SET last_elec_meter=?, occupants=?, updated_at=? WHERE room_no=?",
            (new_meter, occupants, _now(), room["room_no"]),
        )
    return get_invoice_by_id(invoice_id)


def mark_invoice_paid(invoice_id: int) -> dict[str, Any] | None:
    """Idempotent: a second tap keeps the first payment time."""
    with connect() as conn:
        conn.execute(
            """UPDATE invoices SET paid_usd=total_usd, paid_khr=total_khr, status='PAID', paid_at=?
               WHERE id=? AND status!='PAID'""",
            (datetime.now().strftime("%Y-%m-%d %H:%M"), invoice_id),
        )
    return get_invoice_by_id(invoice_id)
