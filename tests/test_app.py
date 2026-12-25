"""Offline tests: billing rules, plus bot flows against a fake Telegram server."""
import asyncio
from datetime import date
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
import receipt  # noqa: E402

USER = {"id": 1, "is_bot": False, "first_name": "Owner"}
CHAT = {"id": 1, "type": "private"}


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.delenv("SHEET_BRIDGE_URL", raising=False)
    monkeypatch.delenv("SHEET_SYNC_SECRET", raising=False)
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
        cmd = text.split()[0]
        body["entities"] = [{"type": "bot_command", "offset": 0, "length": len(cmd)}]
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
                 tap("bill:keep_people"), tap("bill:month:2026-12", photo=True)], monkeypatch)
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


def test_new_tenant_cannot_overwrite_old_unpaid_invoice_same_month_same_day(monkeypatch):
    # All steps happen on the same day / within the same second.
    ym = date.today().strftime("%Y-%m")
    next_ym = bot.shift_month(ym, 1)
    db.upsert_room("A01", "Dara", "012", 30, 2, 100, 5000, 1500)
    old_inv = db.create_or_update_invoice("A01", ym, 150)
    assert old_inv["status"] == "UNPAID"

    # Tenant moves out, new tenant moves in with lower starting meter (10).
    db.vacate_room("A01")
    run([tap("room:movein:A01"), message("Vanna"), message("099"),
         message("40"), message("1"), message("10")], monkeypatch)

    # Trying to bill the same month must be blocked and leave the old invoice untouched.
    reason = db.billing_block_reason("A01", ym)
    assert reason is not None
    assert "អ្នកជួលមុន" in reason
    assert "10" in reason

    with pytest.raises(ValueError) as exc:
        db.create_or_update_invoice("A01", ym, 160)
    assert "អ្នកជួលមុន" in str(exc.value)

    calls = run_with_params([tap(f"bill:room:{ym}:A01"), message("160")], monkeypatch)
    block_text = " ".join(p.get("text", "") for _, p in calls)
    assert "អ្នកជួលមុន" in block_text

    # Old tenant's unpaid invoice is completely unchanged.
    still = db.get_invoice_by_id(old_inv["id"])
    assert still == old_inv

    # Room edit keeps the new tenant locked out of the old tenant's month.
    run([tap("room:edit:A01")] + [message("-")] * 5, monkeypatch)
    assert db.billing_block_reason("A01", ym) is not None

    # Next month bills the new tenant from their starting meter (10), not old (150).
    nxt = db.create_or_update_invoice("A01", next_ym, 25)
    assert (nxt["tenant_name"], nxt["prev_meter"], nxt["curr_meter"], nxt["elec_kwh"]) == (
        "Vanna", 10, 25, 15
    )
    assert (nxt["water_total_khr"], nxt["elec_total_khr"]) == (5000, 22500)


def test_vacate_warns_and_offers_final_bill_when_current_month_unbilled(monkeypatch):
    ym = date.today().strftime("%Y-%m")
    add_room()

    calls = run_with_params([tap("room:vacate:A01")], monkeypatch)
    last_params = calls[-1][1]
    assert f"ខែ {ym} មិនទាន់បានគិតលុយទេ" in last_params["text"]
    assert f"bill:room:{ym}:A01" in json.dumps(last_params["reply_markup"])

    # Once the current month IS billed, the unbilled warning & final-bill button disappear.
    db.create_or_update_invoice("A01", ym, 120)
    calls_after = run_with_params([tap("room:vacate:A01")], monkeypatch)
    after_params = calls_after[-1][1]
    assert f"ខែ {ym} មិនទាន់បានគិតលុយទេ" not in after_params["text"]
    assert f"bill:room:{ym}:A01" not in json.dumps(after_params["reply_markup"])


def test_migration_adds_tenant_seq_to_legacy_tables(tmp_path, monkeypatch):
    legacy = tmp_path / "legacy_seq.db"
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
            status TEXT NOT NULL DEFAULT 'OCCUPIED',
            vacated_at TEXT,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE invoices (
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
            UNIQUE(room_no, billing_month)
        );
        INSERT INTO rooms VALUES ('A01','Dara','012',30.0,2,5000,1500,120,'OCCUPIED',NULL,'2026-12-01T00:00:00');
        INSERT INTO invoices (
            receipt_no, room_no, billing_month, issue_date, tenant_name, tenant_phone,
            rent_usd, occupants, water_rate_khr, water_total_khr, prev_meter, curr_meter,
            elec_kwh, elec_rate_khr, elec_total_khr, total_usd, total_khr, status
        ) VALUES (
            'REC-202612-A01-1111','A01','2026-12','2026-12-01','Dara','012',
            30.0,2,5000,10000,100,120,20,1500,30000,30.0,40000,'UNPAID'
        );
    """)
    conn.commit()
    conn.close()

    monkeypatch.setattr(db, "DB_PATH", legacy)
    db.init_db()
    db.vacate_room("A01")
    db.move_in_tenant("A01", "Vanna", "099", 40.0, 1, 5)
    assert db.billing_block_reason("A01", "2026-12") is not None
    assert db.get_invoice_by_room_month("A01", "2026-12")["tenant_name"] == "Dara"


def test_parse_bill_args_all_formats_and_invalid():
    ym = "2026-12"
    assert bot.parse_bill_args(["a02", "1965"], ym) == ("A02", ym, None, 1965, None)
    assert bot.parse_bill_args(["A02", "1960", "1965"], ym) == ("A02", ym, 1960, 1965, None)
    assert bot.parse_bill_args(["A02", "1960", "1965", "2"], ym) == ("A02", ym, 1960, 1965, 2)
    assert bot.parse_bill_args(["A02", "2026-11", "1960", "1965"], ym) == (
        "A02", "2026-11", 1960, 1965, None
    )
    assert bot.parse_bill_args(["A02", "2026-11", "1960", "1965", "3"], ym) == (
        "A02", "2026-11", 1960, 1965, 3
    )
    for bad in [
        [],
        ["A02"],
        ["A02", "1965", "1966", "2", "extra", "more"],
        ["bad room", "1965"],
        ["A02", "-5"],
        ["A02", "12.5"],
        ["A02", "2026-13", "1960", "1965", "2"],
        ["A02", "2026-12", "1965"],
    ]:
        with pytest.raises(ValueError):
            bot.parse_bill_args(bad, ym)


def test_guided_bill_one_and_two_numbers_and_custom_people(monkeypatch):
    db.upsert_room("A01", "Dara", "012", 30, 2, 1960, 5000, 1500)

    # 1-number meter input uses saved old meter (1960), custom people count (3) updates water total
    calls = run([tap("bill:room:2026-12:A01"), message("1965"), message("3")], monkeypatch)
    assert "sendPhoto" in calls
    inv = db.get_invoice_by_room_month("A01", "2026-12")
    assert (inv["prev_meter"], inv["curr_meter"], inv["elec_kwh"]) == (1960, 1965, 5)
    assert inv["elec_total_khr"] == 7500
    assert (inv["occupants"], inv["water_total_khr"]) == (3, 15000)
    assert inv["total_khr"] == 22500
    assert db.get_room("A01")["occupants"] == 3
    assert db.get_room("A01")["last_elec_meter"] == 1965

    # 2-number meter input overrides old meter (1950 -> 1970) and rejects new < old first
    calls = run_with_params([
        tap("bill:room:2026-12:A01"),
        message("1970 1960"),
        message("1950 1970"),
        tap("bill:keep_people"),
    ], monkeypatch)
    assert any("មិនអាចតូចជាង" in p.get("text", "") for _, p in calls)
    inv2 = db.get_invoice_by_room_month("A01", "2026-12")
    assert (inv2["prev_meter"], inv2["curr_meter"], inv2["elec_kwh"]) == (1950, 1970, 20)
    assert inv2["elec_total_khr"] == 30000
    assert inv2["water_total_khr"] == 15000
    assert inv2["total_khr"] == 45000


def test_slash_bill_shorthand_math_and_rejection(monkeypatch):
    ym = date.today().strftime("%Y-%m")
    db.upsert_room("A02", "Sok", "011", 40, 1, 1960, 5000, 1500)

    # Rejects invalid syntax with Khmer usage hint
    calls = run_with_params([message("/bill A02")], monkeypatch)
    assert "/bill A02 1965" in calls[-1][1]["text"]

    # Rejects new_meter < old_meter
    calls = run_with_params([message("/bill A02 1960 1955")], monkeypatch)
    assert "មិនអាចតូចជាង" in calls[-1][1]["text"]
    assert db.get_invoice_by_room_month("A02", ym) is None

    # Valid full shorthand
    calls = run([message("/bill A02 1960 1965 2")], monkeypatch)
    assert "sendPhoto" in calls
    inv = db.get_invoice_by_room_month("A02", ym)
    assert (inv["prev_meter"], inv["curr_meter"], inv["elec_kwh"]) == (1960, 1965, 5)
    assert (inv["elec_total_khr"], inv["water_total_khr"], inv["total_khr"]) == (7500, 10000, 17500)
    assert inv["total_usd"] == 40.0


def test_paid_command_and_tenant_seq_protection(monkeypatch):
    ym = date.today().strftime("%Y-%m")
    db.upsert_room("A02", "Dara", "012", 30, 2, 100, 5000, 1500)
    run([message("/bill A02 110")], monkeypatch)
    old_inv = db.get_invoice_by_room_month("A02", ym)
    assert old_inv["status"] == "UNPAID"

    # Vacate & move in new tenant with lower meter; /bill for same month must be blocked
    db.vacate_room("A02")
    db.move_in_tenant("A02", "Vanna", "099", 35, 1, 5)
    calls = run_with_params([message(f"/bill A02 {ym} 5 12 1")], monkeypatch)
    assert "អ្នកជួលមុន" in calls[-1][1]["text"]
    assert db.get_invoice_by_id(old_inv["id"]) == old_inv

    # /paid A02 marks the existing invoice PAID and sends receipt PNG
    calls = run_with_params([message("/paid A02")], monkeypatch)
    assert any(name == "sendPhoto" for name, _ in calls)
    paid = db.get_invoice_by_id(old_inv["id"])
    assert paid["status"] == "PAID"
    assert paid["tenant_name"] == "Dara"

    # /paid with no args shows empty unpaid message
    calls = run_with_params([message("/paid")], monkeypatch)
    assert "គ្មានវិក្កយបត្រមិនទាន់បង់" in calls[-1][1]["text"]


def test_summary_command_totals_and_cancel_and_command_menu(monkeypatch):
    db.upsert_room("A01", "Dara", "012", 30, 2, 100, 5000, 1500)
    db.upsert_room("A02", "Sok", "011", 40, 1, 200, 5000, 1500)
    inv1 = db.create_or_update_invoice("A01", "2026-12", 110)  # $30 + 25,000 ៛
    db.create_or_update_invoice("A02", "2026-12", 204)         # $40 + 11,000 ៛
    db.mark_invoice_paid(inv1["id"])

    s = db.summarize_month("2026-12")
    assert s == {
        "month": "2026-12",
        "billed_count": 2,
        "paid_count": 1,
        "unpaid_count": 1,
        "collected_usd": 30.0,
        "collected_khr": 25000,
        "remaining_usd": 40.0,
        "remaining_khr": 11000,
    }

    calls = run_with_params([message("/summary 2026-12")], monkeypatch)
    text = calls[-1][1]["text"]
    assert "$30.00" in text and "25,000 ៛" in text
    assert "$40.00" in text and "11,000 ៛" in text

    # /unpaid lists only A02 with a 1-tap confirm button
    unpaid_calls = run_with_params([message("/unpaid 2026-12")], monkeypatch)
    markup = json.dumps(unpaid_calls[-1][1]["reply_markup"])
    inv2 = db.get_invoice_by_room_month("A02", "2026-12")
    assert f"pay:confirm:{inv2['id']}" in markup
    assert f"pay:confirm:{inv1['id']}" not in markup

    # /cancel exits pending billing conversation
    run([tap("bill:room:2026-12:A02"), message("/cancel"), message("999")], monkeypatch)
    assert db.get_invoice_by_room_month("A02", "2026-12")["curr_meter"] == 204

    # /start lists slash commands
    start_calls = run_with_params([message("/start")], monkeypatch)
    start_text = start_calls[-1][1]["text"]
    for cmd in ("/bill", "/paid", "/unpaid", "/rooms", "/summary", "/cancel"):
        assert cmd in start_text

    # post_init registers Telegram command menu
    recorded = {}

    class DummyBot:
        async def set_my_commands(self, cmds):
            recorded["cmds"] = [c.command for c in cmds]

    class DummyApp:
        bot = DummyBot()

    asyncio.run(bot.post_init(DummyApp()))
    assert recorded["cmds"] == [
        "start", "bill", "paid", "unpaid", "rooms", "summary", "sync", "cancel"
    ]


def test_receipt_html_sections_statuses_and_escaping():
    db.upsert_room("A02", "Sok & <Dara>", "012 345 678", 30, 2, 1960, 5000, 1500)
    inv = db.create_or_update_invoice("A02", "2026-12", 1965)

    unpaid_html = receipt.build_receipt_html(inv)
    for expected in (
        "បង្កាន់ដៃបង់ប្រាក់",
        "RENT RECEIPT",
        "បន្ទប់ / ROOM",
        "លេខបង្កាន់ដៃ / RECEIPT NO.",
        "ខែសម្រាប់បង់ / BILLING MONTH",
        "ថ្ងៃចេញវិក្កយបត្រ / RECEIPT DATE",
        "បរិមាណ / QTY",
        "បរិយាយ / DESCRIPTION",
        "តម្លៃឯកតា / UNIT PRICE",
        "សរុប / AMOUNT",
        "ថ្លៃបន្ទប់ / Monthly Room Rent",
        "ថ្លៃទឹក / Water Charge",
        "ថ្លៃភ្លើង / Electricity Charge",
        "A02",
        "2026-12",
        "Sok &amp; &lt;Dara&gt;",
        "5,000 ៛ × 2 នាក់",
        "1960 → 1965 = 5 kWh × 1,500 ៛",
        "សរុបទឹកប្រាក់ (USD)",
        "សរុបប្រាក់រៀល (ទឹក + ភ្លើង)",
        "នៅសល់ត្រូវបង់",
        "$30.00 + 17,500 ៛",
        "មិនទាន់បង់ (UNPAID)",
        inv["receipt_no"],
    ):
        assert expected in unpaid_html

    pending_html = receipt.build_receipt_html({**inv, "status": "PENDING"})
    assert "កំពុងរង់ចាំ (PENDING)" in pending_html

    paid = db.mark_invoice_paid(inv["id"])
    paid_html = receipt.build_receipt_html(paid)
    assert "បានបង់ (PAID)" in paid_html
    assert "ថ្ងៃបង់ប្រាក់" in paid_html
    assert "$0.00 + 0 ៛" in paid_html


def test_startup_sheet_sync_runs_and_tolerates_failure(monkeypatch):
    monkeypatch.setenv("SHEET_BRIDGE_URL", "https://script.google.com/macros/s/FAKE/exec")
    monkeypatch.setenv("SHEET_SYNC_SECRET", "sec")
    calls = []

    def ok_import():
        calls.append("import")
        return {"rooms_imported": 2, "invoices_imported": 3, "unpaid_count": 1}

    class DummyBot:
        async def set_my_commands(self, cmds):
            calls.append([c.command for c in cmds])

    class DummyApp:
        bot = DummyBot()

    monkeypatch.setattr(bot.sheets_sync, "import_from_sheet", ok_import)
    asyncio.run(bot._startup(DummyApp()))
    assert calls[0] == "import"
    assert "sync" in calls[1]

    # Timeout/error during startup sync must not crash startup.
    calls.clear()

    def failing_import():
        raise TimeoutError("bridge timeout")

    monkeypatch.setattr(bot.sheets_sync, "import_from_sheet", failing_import)
    asyncio.run(bot._startup(DummyApp()))
    assert len(calls) == 1 and "start" in calls[0]


def test_webhook_app_health_secret_and_update_dispatch(monkeypatch):
    from starlette.testclient import TestClient

    monkeypatch.setattr(bot, "ALLOWED_USERS", {1})
    processed = []

    class DummyBot:
        def __init__(self):
            self.webhook_args = None

        async def set_my_commands(self, cmds):
            pass

        async def set_webhook(self, **kwargs):
            self.webhook_args = kwargs

    class DummyApp:
        def __init__(self):
            self.bot = DummyBot()
            self.started = False
            self.stopped = False

        async def initialize(self):
            pass

        async def start(self):
            self.started = True

        async def stop(self):
            self.stopped = True

        async def shutdown(self):
            pass

        async def process_update(self, update):
            processed.append(update.update_id)

    dummy_app = DummyApp()
    monkeypatch.setattr(Update, "de_json", staticmethod(lambda data, _bot: type("U", (), {"update_id": data["update_id"]})()))

    asgi_app = bot.build_webhook_app(dummy_app, "https://rent-bot.onrender.com/", "my-secret")
    with TestClient(asgi_app) as client:
        assert dummy_app.started is True
        assert dummy_app.bot.webhook_args == {
            "url": "https://rent-bot.onrender.com/webhook",
            "secret_token": "my-secret",
            "allowed_updates": Update.ALL_TYPES,
            "drop_pending_updates": False,
        }
        assert client.get("/").status_code == 200
        assert client.get("/health").json() == {"ok": True, "mode": "webhook"}
        assert client.post("/webhook", json={"update_id": 1}).status_code == 403
        assert client.post(
            "/webhook",
            content=b"not-json",
            headers={"X-Telegram-Bot-Api-Secret-Token": "my-secret", "content-type": "application/json"},
        ).status_code == 400
        resp = client.post(
            "/webhook",
            json={"update_id": 42},
            headers={"X-Telegram-Bot-Api-Secret-Token": "my-secret"},
        )
        assert resp.status_code == 200
        assert processed == [42]
    assert dummy_app.stopped is True
