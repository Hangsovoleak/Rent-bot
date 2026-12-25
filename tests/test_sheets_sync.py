"""Unit tests for Apps Script HTTP bridge import and 2-way write-back (offline)."""
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import db  # noqa: E402
import sheets_sync  # noqa: E402

BRIDGE_URL = "https://script.google.com/macros/s/FAKE_ID/exec"
SECRET = "test-secret-123"


class FakeResponse:
    def __init__(self, data, status_code=200):
        self._data = data
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            req = httpx.Request("GET", BRIDGE_URL)
            resp = httpx.Response(self.status_code, request=req)
            raise httpx.HTTPStatusError("HTTP error", request=req, response=resp)

    def json(self):
        return self._data


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "sheets_test.db")
    monkeypatch.delenv("SHEET_BRIDGE_URL", raising=False)
    monkeypatch.delenv("SHEET_SYNC_SECRET", raising=False)
    db.init_db()


def make_bridge_payload():
    return {
        "ok": True,
        "settings": [
            ["Setting Key", "Setting Value", "Unit", "Notes"],
            ["Electricity Rate (KHR/kWh)", "1,500 KHR", "KHR", ""],
            ["Water Fee (KHR)", "5,000 KHR", "KHR", ""],
            ["Property Name", "ផ្ទះជួលម៉ាក់លីហេង", "", ""],
            ["Owner Name", "វ៉ាងគីមហ៊័រ", "", ""],
            ["Owner Phone", "066 399 934", "", ""],
        ],
        # Duplicate headers in I:M must be handled strictly by column position.
        "rooms": [
            ["Room ID", "Room Number", "Tenant Name (ឈ្មោះអ្នកជួល)", "Tenant Phone (លេខទូរស័ព្ទ)",
             "Monthly Rent (USD)", "Water Fee (KHR)", "Status (ស្ថានភាព)", "Notes",
             "Tenant Name", "Tenant Phone", "People", "Status", "Notes"],
            ["RM-01", "A01", "Dara", "012 111 222", "30", "5,000 KHR", "មានអ្នកជួល", "",
             "FallbackDara", "000", "2", "មានអ្នកជួល", ""],
            ["RM-02", "A02", "", "", "40", "5,000 KHR", "មានមនុស្សនៅ", "",
             "Sok", "011 333 444", "3", "មានមនុស្សនៅ", ""],
            ["RM-03", "A03", "---", "---", "35", "5,000 KHR", "ទំនេរ", "",
             "", "", "1", "ទំនេរ", ""],
            ["RM-04", "A04", "Nary", "015 555 666", "35", "5,000 KHR", "មានអ្នកជួល", "",
             "", "", "1", "មានអ្នកជួល", ""],
            ["RM-05", "A05", "Vanna", "099 777 888", "45", "5,000 KHR", "មានអ្នកជួល", "",
             "", "", "2", "មានអ្នកជួល", ""],
        ],
        "monthly_records": [
            ["Record ID", "Room ID", "Billing Month", "Prev", "Curr", "kWh", "Elec Rate",
             "Elec Fee", "Water Fee", "Rent USD", "Total USD", "Total KHR", "Billing Date",
             "Payment Status", "Payment Date", "Notes", "Created At", "Updated At",
             "People", "Water Rate (KHR/person)"],
            ["REC-202611-A01-1001", "RM-01", "2026-11", "500", "540", "40", "1,500 KHR",
             "60,000 KHR", "10,000 KHR", "30", "30", "70,000 KHR", "2026-11-28",
             "បង់រួច", "2026-11-29", "", "2026-11-28 08:00:00", "2026-11-29 09:00:00",
             "", ""],
            ["REC-202612-A01-1002", "RM-01", "2026-12", "540", "597", "57", "1,500",
             "85,500", "10,000", "30", "30", "95,500", "2026-12-20",
             "បង់រួច", "2026-12-21", "", "2026-12-20 08:00:00", "2026-12-21 10:00:00",
             "", ""],
            ["REC-202612-A02-4641", "RM-02", "2026-12", "1960", "1965", "5", "1,500",
             "7,500", "15,000", "40", "40", "22,500", "2026-12-22",
             "មិនទាន់បង់", "", "", "2026-12-22 08:00:00", "2026-12-22 08:00:00",
             "3", "5,000"],
            ["REC-202612-A05-5555", "RM-05", "2026-12", "1500", "1573", "73", "1,500",
             "109,500", "10,000", "45", "45", "119,500", "2026-12-22",
             "បង់រួច", "2026-12-23", "", "2026-12-22 08:00:00", "2026-12-23 11:00:00",
             "2", "5,000"],
        ],
        "payments": [
            ["Payment ID", "Record ID", "Room ID", "Billing Month", "Amount USD",
             "Amount KHR", "Payment Date", "Payment Method", "Notes", "Created At"],
            ["PAY-20261221-12345", "REC-202612-A01-1002", "RM-01", "2026-12",
             "30", "95,500", "2026-12-21", "សាច់ប្រាក់ (Cash)", "", "2026-12-21 10:15:00"],
        ],
    }


def configure_bridge(monkeypatch):
    monkeypatch.setenv("SHEET_BRIDGE_URL", BRIDGE_URL)
    monkeypatch.setenv("SHEET_SYNC_SECRET", SECRET)


def test_parse_int_khr_variants():
    assert sheets_sync.parse_int_khr("5,000 KHR") == 5000
    assert sheets_sync.parse_int_khr("1,500 KHR") == 1500
    assert sheets_sync.parse_int_khr("4,100") == 4100
    assert sheets_sync.parse_int_khr("10,000 ៛") == 10000
    assert sheets_sync.parse_int_khr("") == 0
    assert sheets_sync.parse_int_khr("   ", default=5000) == 5000
    assert sheets_sync.parse_int_khr(None, default=1500) == 1500


def test_get_import_handles_duplicate_cols_fallbacks_and_latest_meters(monkeypatch):
    configure_bridge(monkeypatch)
    seen = {}

    def fake_get(url, params=None, follow_redirects=False, timeout=None):
        seen.update(url=url, params=params, follow_redirects=follow_redirects, timeout=timeout)
        return FakeResponse(make_bridge_payload())

    monkeypatch.setattr(httpx, "get", fake_get)

    result = sheets_sync.import_from_sheet()
    assert result == {"rooms_imported": 5, "invoices_imported": 4, "unpaid_count": 1}
    assert seen == {
        "url": BRIDGE_URL,
        "params": {"secret": SECRET},
        "follow_redirects": True,
        "timeout": 20.0,
    }

    a01 = db.get_room("A01")
    a02 = db.get_room("A02")
    a03 = db.get_room("A03")
    a04 = db.get_room("A04")
    a05 = db.get_room("A05")
    assert (a01["sheet_room_id"], a01["tenant_name"], a01["occupants"]) == ("RM-01", "Dara", 2)
    assert (a02["sheet_room_id"], a02["tenant_name"], a02["tenant_phone"], a02["occupants"]) == (
        "RM-02", "Sok", "011 333 444", 3
    )
    assert a03["status"] == "VACANT"
    assert a02["status"] == "OCCUPIED"
    assert (a01["water_rate_khr"], a01["elec_rate_khr"]) == (5000, 1500)

    assert a01["last_elec_meter"] == 597
    assert a02["last_elec_meter"] == 1965
    assert a05["last_elec_meter"] == 1573
    assert a03["last_elec_meter"] == 0
    assert a04["last_elec_meter"] == 0

    # Blank People/Water Rate fallback on older row.
    nov_a01 = db.get_invoice_by_room_month("A01", "2026-11")
    assert (nov_a01["occupants"], nov_a01["water_rate_khr"]) == (2, 5000)
    assert (nov_a01["status"], nov_a01["paid_usd"], nov_a01["paid_khr"]) == ("PAID", 30.0, 70000)

    # Payments tab enriches paid_at timestamp.
    dec_a01 = db.get_invoice_by_room_month("A01", "2026-12")
    assert dec_a01["paid_at"] == "2026-12-21 10:15:00"
    assert (dec_a01["paid_usd"], dec_a01["paid_khr"]) == (30.0, 95500)

    # A02 2026-12 remains UNPAID.
    dec_a02 = db.get_invoice_by_room_month("A02", "2026-12")
    assert (dec_a02["status"], dec_a02["paid_usd"], dec_a02["paid_khr"]) == ("UNPAID", 0.0, 0)


def test_import_is_idempotent_and_preserves_tenant_seq(monkeypatch):
    configure_bridge(monkeypatch)
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: FakeResponse(make_bridge_payload()))

    sheets_sync.import_from_sheet()
    db.vacate_room("A02")
    db.move_in_tenant("A02", "NewTenant", "088", 42, 1, 10)
    assert db.get_room("A02")["tenant_seq"] == 2

    sheets_sync.import_from_sheet()
    with db.connect() as conn:
        inv_count = conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
    assert inv_count == 4
    assert db.get_room("A02")["tenant_seq"] == 2


def test_write_back_noop_when_unconfigured(monkeypatch):
    def fail_post(*args, **kwargs):
        raise AssertionError("httpx.post must not be called when unconfigured")

    monkeypatch.setattr(httpx, "post", fail_post)
    room = db.upsert_room("A01", "Dara", "012", 30, 2, 100)
    inv = db.create_or_update_invoice("A01", "2026-12", 110)
    assert sheets_sync.sync_room(room) is False
    assert sheets_sync.sync_invoice(inv) is False
    assert sheets_sync.sync_payment(inv) is False


def test_post_write_back_payloads_and_non_fatal_errors(monkeypatch):
    configure_bridge(monkeypatch)
    posts = []

    def fake_post(url, json=None, follow_redirects=False, timeout=None):
        posts.append((url, json, follow_redirects, timeout))
        return FakeResponse({"ok": True})

    monkeypatch.setattr(httpx, "post", fake_post)

    room = db.upsert_room("A06", "Davy", "017", 50, 2, 100, sheet_room_id="RM-06")
    assert sheets_sync.sync_room(room) is True
    url, body, redir, timeout = posts[-1]
    assert (url, redir, timeout) == (BRIDGE_URL, True, 20.0)
    assert body["secret"] == SECRET
    assert body["action"] == "upsert_room"
    assert body["room"]["sheet_room_id"] == "RM-06"
    assert body["room"]["room_no"] == "A06"
    assert body["room"]["water_fee_str"] == "5,000 KHR"
    assert body["room"]["occupants"] == 2

    inv = db.create_or_update_invoice("A06", "2026-12", 120)
    assert sheets_sync.sync_invoice(inv) is True
    body = posts[-1][1]
    assert body["secret"] == SECRET
    assert body["action"] == "upsert_record"
    assert len(body["row"]) == 20
    assert body["row"][0] == inv["receipt_no"]
    assert body["row"][1] == "RM-06"
    assert body["row"][13] == "មិនទាន់បង់"
    assert body["row"][18] == 2
    assert body["row"][19] == 5000

    paid_inv = db.mark_invoice_paid(inv["id"])
    assert sheets_sync.sync_payment(paid_inv) is True
    body = posts[-1][1]
    assert body["secret"] == SECRET
    assert body["action"] == "mark_paid"
    payment = body["payment"]
    assert payment["record_id"] == paid_inv["receipt_no"]
    assert payment["payment_date"]
    assert payment["updated_at"]
    assert len(payment["payment_row"]) == 10
    assert payment["payment_row"][0].startswith("PAY-")
    assert payment["payment_row"][1] == paid_inv["receipt_no"]
    assert payment["payment_row"][2] == "RM-06"
    assert payment["payment_row"][4] == 50.0
    assert payment["payment_row"][5] == 40000
    assert payment["payment_row"][7] == "សាច់ប្រាក់ (Cash)"

    # Network failure must log warning and return False without raising.
    def boom(*args, **kwargs):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx, "post", boom)
    assert sheets_sync.sync_room(room) is False
    assert sheets_sync.sync_invoice(inv) is False
    assert sheets_sync.sync_payment(paid_inv) is False
