"""Offline tests: billing rules, plus bot flows against a fake Telegram server."""
import asyncio
import json
import sqlite3
import sys
from pathlib import Path

import pytest
from telegram import Update
from telegram.ext import Application
from telegram.request import BaseRequest

sys.path.insert(0, str(Path(__file__).parents[1]))
import bot  # noqa: E402
import db  # noqa: E402

USER = {"id": 1, "is_bot": False, "first_name": "Owner"}
CHAT = {"id": 1, "type": "private"}


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()


def add_room():
    return db.upsert_room("A01", "Dara_1", "012", 30, 2, 100)


def test_billing_totals_and_rebill():
    add_room()
    inv = db.create_or_update_invoice("A01", "2026-12", 110)
    assert (inv["water_total_khr"], inv["elec_total_khr"], inv["total_khr"]) == (10000, 15000, 25000)
    again = db.create_or_update_invoice("A01", "2026-12", 108)
    assert (again["prev_meter"], again["elec_kwh"]) == (100, 8)
    assert again["receipt_no"] == inv["receipt_no"]


def test_paid_and_older_months_are_locked():
    add_room()
    dec = db.create_or_update_invoice("A01", "2026-12", 110)
    with pytest.raises(ValueError):
        db.create_or_update_invoice("A01", "2026-11", 120)
    first = db.mark_invoice_paid(dec["id"])["paid_at"]
    assert db.mark_invoice_paid(dec["id"])["paid_at"] == first
    with pytest.raises(ValueError):
        db.create_or_update_invoice("A01", "2026-12", 130)


class FakeTelegram(BaseRequest):
    def __init__(self):
        self.calls = []

    @property
    def read_timeout(self):
        return 1

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    async def do_request(self, url, method, request_data=None, **kwargs):
        name = url.rsplit("/", 1)[-1]
        self.calls.append((name, request_data.parameters if request_data else {}))
        if name == "getMe":
            result = {"id": 9, "is_bot": True, "first_name": "B", "username": "b_bot"}
        elif name == "answerCallbackQuery":
            result = True
        else:
            result = {"message_id": 5, "date": 0, "chat": CHAT}
        return 200, json.dumps({"ok": True, "result": result}).encode()


def message(text):
    body = {"message_id": 2, "date": 0, "chat": CHAT, "from": USER, "text": text}
    if text.startswith("/"):
        body["entities"] = [{"type": "bot_command", "offset": 0, "length": len(text)}]
    return {"message": body}


def tap(data, photo=False):
    msg = {"message_id": 3, "date": 0, "chat": CHAT}
    if photo:
        msg["photo"] = [{"file_id": "a", "file_unique_id": "b", "width": 1, "height": 1}]
    else:
        msg["text"] = "menu"
    return {"callback_query": {"id": "1", "from": USER, "chat_instance": "c",
                               "data": data, "message": msg}}


def run_with_params(updates, monkeypatch, allowed=(1,)):
    async def fake_png(invoice):
        return b"png"

    monkeypatch.setattr(bot.renderer, "render_png", fake_png)
    monkeypatch.setattr(bot, "ALLOWED_USERS", set(allowed))
    fake = FakeTelegram()

    async def go():
        app = (Application.builder().token("1:x").request(fake)
               .get_updates_request(FakeTelegram()).build())
        bot.register(app)
        async with app:
            for i, u in enumerate(updates, 1):
                await app.process_update(Update.de_json({"update_id": i, **u}, app.bot))

    asyncio.run(go())
    return fake.calls


def run(updates, monkeypatch, allowed=(1,)):
    return [name for name, _ in run_with_params(updates, monkeypatch, allowed)]


def test_add_room_bill_then_tap_under_photo(monkeypatch):
    calls = run([tap("room:add"), message("a02"), message("Sok"), message("-"), message("35"),
                 message("1"), message("50"), tap("bill:room:2026-12:A02"), message("60"),
                 tap("bill:month:2026-12", photo=True)], monkeypatch)
    assert db.get_room("A02")["last_elec_meter"] == 60
    assert "sendPhoto" in calls and calls[-1] == "sendMessage"


@pytest.mark.parametrize("leave", [tap("bill:month:2026-12"), tap("room:menu"), message("/start")])
def test_leaving_cancels_pending_meter(monkeypatch, leave):
    add_room()
    run([tap("bill:room:2026-12:A01"), leave, message("999")], monkeypatch)
    assert db.list_invoices_by_month("2026-12") == []


def test_edit_keeps_values_and_rates(monkeypatch):
    db.upsert_room("A01", "Dara", "012", 30, 2, 100, 6000, 1000)
    run([tap("room:edit:A01")] + [message("-")] * 5, monkeypatch)
    r = db.get_room("A01")
    assert (r["tenant_name"], r["water_rate_khr"], r["elec_rate_khr"]) == ("Dara", 6000, 1000)


def test_stranger_is_refused(monkeypatch):
    add_room()
    run([tap("bill:room:2026-12:A01"), message("120")], monkeypatch, allowed=())
    assert db.list_invoices_by_month("2026-12") == []


def test_migration_preserves_existing_rooms_and_invoices(tmp_path, monkeypatch):
    legacy = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy)
    conn.executescript("""
        CREATE TABLE rooms (
            room_no TEXT PRIMARY KEY,
            tenant_name TEXT NOT NULL DEFAULT '---',
            tenant_phone TEXT NOT NULL DEFAULT '---',
            rent_usd REAL NOT NULL DEFAULT 30.0,
            occupants INTEGER NOT NULL DEFAULT 1,
            water_rate_khr INTEGER NOT NULL DEFAULT 5000,
            elec_rate_khr INTEGER NOT NULL DEFAULT 1500,
            last_elec_meter INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        );
        INSERT INTO rooms VALUES ('A01','Dara','012',35.0,2,5000,1500,120,'2026-12-01T00:00:00');
    """)
    conn.commit()
    conn.close()

    monkeypatch.setattr(db, "DB_PATH", legacy)
    db.init_db()
    inv = db.create_or_update_invoice("A01", "2026-12", 130)
    db.init_db()  # idempotent

    r = db.get_room("A01")
    assert r["tenant_name"] == "Dara"
    assert r["rent_usd"] == 35.0
    assert r["status"] == "OCCUPIED"
    assert r["vacated_at"] is None
    assert db.get_invoice_by_id(inv["id"])["elec_kwh"] == 10


def test_edit_rates_updates_future_billing_only(monkeypatch):
    add_room()
    dec = db.create_or_update_invoice("A01", "2026-12", 110)
    db.mark_invoice_paid(dec["id"])

    run([tap("room:rates:A01"), message("abc"), message("7000"), message("1800")], monkeypatch)
    r = db.get_room("A01")
    assert (r["water_rate_khr"], r["elec_rate_khr"]) == (7000, 1800)

    # Keep water rate with '-', change only electricity rate
    run([tap("room:rates:A01"), message("-"), message("2000")], monkeypatch)
    r = db.get_room("A01")
    assert (r["water_rate_khr"], r["elec_rate_khr"]) == (7000, 2000)

    # Paid invoice stays unchanged; next month uses new rates
    paid_dec = db.get_invoice_by_id(dec["id"])
    assert (paid_dec["water_rate_khr"], paid_dec["elec_rate_khr"]) == (5000, 1500)
    jan = db.create_or_update_invoice("A01", "2027-01", 120)
    assert (jan["water_total_khr"], jan["elec_total_khr"]) == (14000, 20000)


def test_canceling_rate_edit_ignores_later_text(monkeypatch):
    add_room()
    run([tap("room:rates:A01"), tap("room:view:A01"), message("9999")], monkeypatch)
    r = db.get_room("A01")
    assert (r["water_rate_khr"], r["elec_rate_khr"]) == (5000, 1500)


def test_vacate_keeps_history_hides_from_billing_and_keeps_unpaid(monkeypatch):
    add_room()
    db.upsert_room("A02", "Sok", "011", 40, 1, 50)
    inv = db.create_or_update_invoice("A01", "2026-12", 150)

    calls = run_with_params([tap("room:vacate:A01")], monkeypatch)
    warn_text = calls[-1][1]["text"]
    assert "មិនទាន់បង់ 1 ខែ" in warn_text

    # Double-tap confirmation must be idempotent for history
    run([tap("room:vacate_ok:A01"), tap("room:vacate_ok:A01")], monkeypatch)
    r = db.get_room("A01")
    assert r["status"] == "VACANT"
    assert r["vacated_at"] is not None
    assert r["tenant_name"] == "---"
    hist = db.list_tenant_history("A01")
    assert len(hist) == 1 and hist[0]["tenant_name"] == "Dara_1"

    # Vacant room is excluded from monthly billing menu
    calls = run_with_params([tap("bill:month:2026-12")], monkeypatch)
    markup = json.dumps(calls[-1][1]["reply_markup"])
    assert "bill:room:2026-12:A01" not in markup
    assert "bill:room:2026-12:A02" in markup

    # Direct billing attempt on vacant room is blocked
    with pytest.raises(ValueError):
        db.create_or_update_invoice("A01", "2026-12", 160)

    # Unpaid invoice stays visible in payments list
    pay_calls = run_with_params([tap("pay:month:2026-12")], monkeypatch)
    pay_markup = json.dumps(pay_calls[-1][1]["reply_markup"])
    assert f"pay:detail:{inv['id']}" in pay_markup


def test_move_in_new_tenant_with_new_starting_meter(monkeypatch):
    db.upsert_room("A01", "Dara", "012", 30, 2, 100, 6000, 1800)
    db.create_or_update_invoice("A01", "2026-12", 150)
    db.vacate_room("A01")

    run([tap("room:movein:A01"), message("Vanna"), message("099"),
         message("45"), message("3"), message("10")], monkeypatch)
    r = db.get_room("A01")
    assert r["status"] == "OCCUPIED"
    assert r["vacated_at"] is None
    assert (r["tenant_name"], r["tenant_phone"], r["rent_usd"], r["occupants"]) == ("Vanna", "099", 45.0, 3)
    assert (r["last_elec_meter"], r["water_rate_khr"], r["elec_rate_khr"]) == (10, 6000, 1800)

    # Appears in billing again and bills from new starting meter (10), not old (150)
    calls = run_with_params([tap("bill:month:2027-01")], monkeypatch)
    assert "bill:room:2027-01:A01" in json.dumps(calls[-1][1]["reply_markup"])
    jan = db.create_or_update_invoice("A01", "2027-01", 25)
    assert (jan["prev_meter"], jan["elec_kwh"]) == (10, 15)
    assert (jan["water_total_khr"], jan["elec_total_khr"]) == (18000, 27000)


def test_stranger_cannot_edit_rates_or_vacate_or_move_in(monkeypatch):
    add_room()
    run([tap("room:rates:A01"), message("9999"), message("9999"),
         tap("room:vacate_ok:A01"),
         tap("room:movein:A01"), message("X"), message("0"), message("1"), message("1"), message("0")],
        monkeypatch, allowed=())
    r = db.get_room("A01")
    assert r["status"] == "OCCUPIED"
    assert r["tenant_name"] == "Dara_1"
    assert (r["water_rate_khr"], r["elec_rate_khr"]) == (5000, 1500)
