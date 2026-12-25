"""Telegram bot: room records, monthly billing, payment confirmation."""
import asyncio
from contextlib import asynccontextmanager
import hmac
import io
import logging
import math
import os
import re
import warnings
from datetime import date

from dotenv import load_dotenv
from telegram import BotCommand, InlineKeyboardButton as Btn, InlineKeyboardMarkup, Update
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          ConversationHandler, MessageHandler, filters)
from telegram.helpers import escape_markdown
from telegram.warnings import PTBUserWarning

import db
import sheets_sync
from receipt import ReceiptRenderer

load_dotenv()
# Expected: the conversation is tracked per chat and user, not per message.
warnings.filterwarnings("ignore", message=".*per_message=False", category=PTBUserWarning)
log = logging.getLogger("rent-bot")

ALLOWED_USERS = {int(x) for x in os.getenv("ALLOWED_USERS", "").replace(" ", "").split(",")
                 if x.isdigit()}
(ROOM_NO, ROOM_TENANT, ROOM_PHONE, ROOM_RENT, ROOM_OCCUPANTS, ROOM_METER,
 BILL_METER, BILL_PEOPLE, RATE_WATER, RATE_ELEC) = range(10)
END = ConversationHandler.END
renderer = ReceiptRenderer()

MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
ROOM_RE = re.compile(r"^[A-Z0-9-]{1,10}$")
UINT_RE = re.compile(r"^\d+$")

COMMANDS = [
    BotCommand("start", "ម៉ឺនុយដើម និងបញ្ជីពាក្យបញ្ជា"),
    BotCommand("bill", "គិតលុយប្រចាំខែ (ភ្លើង និងទឹក)"),
    BotCommand("paid", "បញ្ជាក់បន្ទប់បានបង់ប្រាក់"),
    BotCommand("unpaid", "មើលបន្ទប់មិនទាន់បង់ប្រាក់"),
    BotCommand("rooms", "គ្រប់គ្រងបន្ទប់ (បន្ថែម / កែប្រែ / ចូល-ចេញ)"),
    BotCommand("summary", "សង្ខេបចំណូលប្រចាំខែ"),
    BotCommand("sync", "ទាញទិន្នន័យពី Google Sheet"),
    BotCommand("cancel", "បោះបង់ការបញ្ចូលទិន្នន័យ"),
]

BILL_USAGE = (
    "⚠️ ទម្រង់ពាក្យបញ្ជា /bill មិនត្រឹមត្រូវទេ។ សូមប្រើ៖\n"
    "• /bill — ជ្រើសបន្ទប់តាមម៉ឺនុយ\n"
    "• /bill A02 1965\n"
    "• /bill A02 1960 1965\n"
    "• /bill A02 1960 1965 2\n"
    "• /bill A02 2026-12 1960 1965 2"
)


# ---------- helpers ----------

def authorized(update: Update) -> bool:
    """Fails closed: an empty ALLOWED_USERS grants nobody access."""
    user = update.effective_user
    return bool(user and user.id in ALLOWED_USERS)


def md(value: object) -> str:
    return escape_markdown(str(value))


def kb(*rows: list) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([r for r in rows if r])


def chunk(items: list, size: int) -> list[list]:
    return [items[i:i + size] for i in range(0, len(items), size)]


def home_row() -> list:
    return [Btn("🏠 ម៉ឺនុយដើម", callback_data="menu:main")]


def shift_month(ym: str, delta: int) -> str:
    year, month = map(int, ym.split("-"))
    total = year * 12 + month - 1 + delta
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def month_row(prefix: str, ym: str) -> list:
    return [Btn("◀ ខែមុន", callback_data=f"{prefix}:month:{shift_month(ym, -1)}"),
            Btn(f"📅 {ym}", callback_data="noop"),
            Btn("ខែបន្ទាប់ ▶", callback_data=f"{prefix}:month:{shift_month(ym, 1)}")]


def current_month() -> str:
    return date.today().strftime("%Y-%m")


def _parse_uint(s: str) -> int:
    if not UINT_RE.fullmatch(s):
        raise ValueError
    return int(s)


def parse_bill_args(
    args: list[str], default_month: str | None = None
) -> tuple[str, str, int | None, int, int | None]:
    """Parse /bill shorthand into (room_no, month, old_meter, new_meter, people)."""
    month = default_month or current_month()
    if len(args) not in (2, 3, 4, 5):
        raise ValueError(BILL_USAGE)
    room_no = args[0].strip().upper()
    if not ROOM_RE.fullmatch(room_no):
        raise ValueError(BILL_USAGE)
    try:
        if len(args) == 2:
            return room_no, month, None, _parse_uint(args[1]), None
        if len(args) == 3:
            return room_no, month, _parse_uint(args[1]), _parse_uint(args[2]), None
        if len(args) == 4:
            if MONTH_RE.fullmatch(args[1]):
                return room_no, args[1], _parse_uint(args[2]), _parse_uint(args[3]), None
            return room_no, month, _parse_uint(args[1]), _parse_uint(args[2]), _parse_uint(args[3])
        if not MONTH_RE.fullmatch(args[1]):
            raise ValueError(BILL_USAGE)
        return (room_no, args[1], _parse_uint(args[2]), _parse_uint(args[3]),
                _parse_uint(args[4]))
    except ValueError as err:
        raise ValueError(BILL_USAGE) from err


def main_menu() -> InlineKeyboardMarkup:
    ym = current_month()
    return kb([Btn("🏠 កត់ត្រាបន្ទប់", callback_data="room:menu")],
              [Btn("🧾 គិតលុយតាមខែ", callback_data=f"bill:month:{ym}")],
              [Btn("✅ បញ្ជាក់ការបង់ប្រាក់", callback_data=f"pay:month:{ym}")])


async def show(update: Update, text: str, markup: InlineKeyboardMarkup) -> None:
    """Edit the tapped text message; photo messages cannot be edited into text, so reply."""
    q = update.callback_query
    if q and not q.message.photo:
        await q.edit_message_text(text, reply_markup=markup, parse_mode="Markdown")
    else:
        await update.effective_message.reply_text(text, reply_markup=markup, parse_mode="Markdown")


async def deny(update: Update) -> None:
    if update.callback_query:
        await update.callback_query.answer("គ្មានសិទ្ធិប្រើប្រាស់", show_alert=True)
    elif update.effective_message:
        uid = update.effective_user.id if update.effective_user else "?"
        await update.effective_message.reply_text(
            f"⛔ អ្នកមិនមានសិទ្ធិប្រើប្រាស់ទេ។ Telegram ID៖ {uid}")


def guarded(handler):
    """Authorization check and callback acknowledgement for every handler."""
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not authorized(update):
            await deny(update)
            return END
        if update.callback_query:
            await update.callback_query.answer()
        return await handler(update, context)
    return wrapper


async def send_receipt(update: Update, inv: dict, markup: InlineKeyboardMarkup) -> None:
    status = "✅ បានបង់រួច" if inv["status"] == "PAID" else "🔴 មិនទាន់បង់"
    caption = (f"🧾 បន្ទប់ {inv['room_no']} | ខែ {inv['billing_month']}\n"
               f"សរុប៖ ${inv['total_usd']:.2f} + {inv['total_khr']:,} ៛\nស្ថានភាព៖ {status}")
    try:
        png = await renderer.render_png(inv)
    except Exception:
        log.exception("Receipt rendering failed")
        await update.effective_message.reply_text(
            caption + "\n\n⚠️ ទិន្នន័យបានរក្សាទុក ប៉ុន្តែបង្កើតរូបមិនបានទេ។", reply_markup=markup)
        return
    await update.effective_message.reply_photo(io.BytesIO(png), caption=caption,
                                               reply_markup=markup)


# ---------- menu ----------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    ym = current_month()
    welcome = (
        "🏢 *ផ្ទះជួលម៉ាក់លីហេង*\n"
        "សូមជ្រើសរើសពាក្យបញ្ជា ឬចុចប៊ូតុងខាងក្រោម៖\n\n"
        "• /bill — គិតលុយប្រចាំខែ (ឧ. `/bill A02 1965`)\n"
        "• /paid — បញ្ជាក់បង់ប្រាក់ (ឧ. `/paid A02`)\n"
        f"• /unpaid — មើលបន្ទប់មិនទាន់បង់ (ឧ. `/unpaid {ym}`)\n"
        "• /rooms — គ្រប់គ្រងបន្ទប់ (បន្ថែម / កែប្រែ / ចូល-ចេញ)\n"
        f"• /summary — សង្ខេបចំណូល (ឧ. `/summary {ym}`)\n"
        "• /sync — ទាញទិន្នន័យពី Google Sheet\n"
        "• /cancel — បោះបង់ការបញ្ចូលទិន្នន័យ"
    )
    await show(update, welcome, main_menu())
    return END


async def cancel_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    await update.effective_message.reply_text("បានបោះបង់ការបញ្ចូលទិន្នន័យ។")
    return await start(update, context)


async def myid(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        f"Telegram ID របស់អ្នកគឺ៖ {update.effective_user.id}")


# ---------- 1. rooms ----------

async def room_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    rooms = db.list_rooms()
    vacant_count = sum(1 for r in rooms if r["status"] == "VACANT")
    buttons = [
        Btn(f"⚪ {r['room_no']} (ទំនេរ)" if r["status"] == "VACANT"
            else f"🚪 {r['room_no']} (${r['rent_usd']:g})",
            callback_data=f"room:view:{r['room_no']}")
        for r in rooms
    ]
    title = (f"🏠 *បញ្ជីបន្ទប់ ({len(rooms)} | ទំនេរ {vacant_count})*"
             if vacant_count else f"🏠 *បញ្ជីបន្ទប់ ({len(rooms)})*")
    await show(update, title,
               kb([Btn("➕ បន្ថែមបន្ទប់ថ្មី", callback_data="room:add")],
                  *chunk(buttons, 2), home_row()))


async def room_view(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    r = db.get_room(update.callback_query.data.split(":")[2])
    if not r:
        await show(update, "រកមិនឃើញបន្ទប់នេះទេ។", main_menu())
        return
    inv_count = db.count_invoices_for_room(r["room_no"])
    history_line = f"\n• ប្រវត្តិវិក្កយបត្រ៖ {inv_count}" if inv_count else ""
    if r["status"] == "VACANT":
        hist = db.list_tenant_history(r["room_no"])
        prev_line = ""
        if hist:
            last = hist[0]
            prev_line = (f"\n• អ្នកជួលមុន៖ {md(last['tenant_name'])} "
                         f"(ចាកចេញ៖ {last['vacated_at'][:10]})")
        text = (f"⚪ *បន្ទប់ {md(r['room_no'])}* (ទំនេរ)\n"
                f"• ថ្លៃបន្ទប់៖ ${r['rent_usd']:.2f}\n"
                f"• តម្លៃទឹក៖ {r['water_rate_khr']:,} ៛/នាក់\n"
                f"• តម្លៃភ្លើង៖ {r['elec_rate_khr']:,} ៛/kWh\n"
                f"• កុងទ័រចុងក្រោយ៖ {r['last_elec_meter']}"
                f"{prev_line}{history_line}")
        markup = kb([Btn("➕ ដាក់អ្នកជួលថ្មី", callback_data=f"room:movein:{r['room_no']}"),
                     Btn("⚡💧 កែតម្លៃទឹក/ភ្លើង", callback_data=f"room:rates:{r['room_no']}")],
                    [Btn("⬅️ បញ្ជីបន្ទប់", callback_data="room:menu")])
    else:
        text = (f"🚪 *បន្ទប់ {md(r['room_no'])}* (មានអ្នកជួល)\n"
                f"• អ្នកជួល៖ {md(r['tenant_name'])}\n• ទូរស័ព្ទ៖ {md(r['tenant_phone'])}\n"
                f"• ថ្លៃបន្ទប់៖ ${r['rent_usd']:.2f}\n"
                f"• ទឹក៖ {r['occupants']} នាក់ × {r['water_rate_khr']:,} ៛\n"
                f"• កុងទ័រចុងក្រោយ៖ {r['last_elec_meter']} ({r['elec_rate_khr']:,} ៛/kWh)"
                f"{history_line}")
        markup = kb([Btn("✏️ កែព័ត៌មាន", callback_data=f"room:edit:{r['room_no']}"),
                     Btn("⚡💧 កែតម្លៃទឹក/ភ្លើង", callback_data=f"room:rates:{r['room_no']}")],
                    [Btn("🚪 អ្នកជួលចាកចេញ", callback_data=f"room:vacate:{r['room_no']}")],
                    [Btn("⬅️ បញ្ជីបន្ទប់", callback_data="room:menu")])
    await show(update, text, markup)


def parse_text(s: str) -> str:
    return s[:60]


def parse_money(s: str) -> float:
    value = float(s.replace("$", ""))
    if not math.isfinite(value) or value < 0:
        raise ValueError
    return value


def parse_count(s: str) -> int:
    value = int(s)
    if value < 0:
        raise ValueError
    return value


# state: (draft key, question, parser)
FIELDS = {
    ROOM_TENANT: ("tenant_name", "ឈ្មោះអ្នកជួល", parse_text),
    ROOM_PHONE: ("tenant_phone", "លេខទូរស័ព្ទ", parse_text),
    ROOM_RENT: ("rent_usd", "ថ្លៃបន្ទប់ប្រចាំខែ (USD)", parse_money),
    ROOM_OCCUPANTS: ("occupants", "ចំនួនអ្នកស្នាក់នៅ", parse_count),
    ROOM_METER: ("last_elec_meter", "លេខកុងទ័រភ្លើងបច្ចុប្បន្ន", parse_count),
}


async def ask(update: Update, context: ContextTypes.DEFAULT_TYPE, state: int) -> int:
    key, label, _ = FIELDS[state]
    if state == ROOM_METER and context.user_data.get("move_in"):
        label = "លេខកុងទ័រភ្លើងចាប់ផ្ដើម"
    draft = context.user_data["draft"]
    hint = ""
    if key in draft:
        hint = f"\n(បច្ចុប្បន្ន៖ {md(draft[key])} | វាយ - ដើម្បីរក្សាដដែល)"
    elif state in (ROOM_TENANT, ROOM_PHONE):
        hint = "\n(វាយ - ដើម្បីរំលង)"
    cancel_cb = f"room:view:{draft['room_no']}" if context.user_data.get("move_in") else "room:menu"
    await show(update, f"សូមវាយ *{label}*៖{hint}",
               kb([Btn("⬅️ បោះបង់", callback_data=cancel_cb)]))
    return state


async def room_add_or_edit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    parts = update.callback_query.data.split(":")
    context.user_data.pop("move_in", None)
    if parts[1] in ("edit", "movein"):
        room = db.get_room(parts[2])
        if not room:
            await show(update, "រកមិនឃើញបន្ទប់នេះទេ។", main_menu())
            return END
        if parts[1] == "movein":
            context.user_data["move_in"] = True
            context.user_data["draft"] = {
                "room_no": room["room_no"],
                "rent_usd": room["rent_usd"],
                "last_elec_meter": room["last_elec_meter"],
            }
        else:
            context.user_data["draft"] = dict(room)
        return await ask(update, context, ROOM_TENANT)
    context.user_data["draft"] = {}
    await show(update, "➕ សូមវាយ *លេខបន្ទប់* (ឧ. A02)៖",
               kb([Btn("⬅️ បោះបង់", callback_data="room:menu")]))
    return ROOM_NO


async def room_got_no(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    room_no = update.message.text.strip().upper()
    if not re.fullmatch(r"[A-Z0-9-]{1,10}", room_no):
        await update.message.reply_text("⚠️ ប្រើតែ A-Z, 0-9 ឬ - (អតិបរមា ១០ តួ)៖")
        return ROOM_NO
    if db.get_room(room_no):
        await update.message.reply_text("⚠️ បន្ទប់នេះមានរួចហើយ។ សូមវាយលេខផ្សេង៖")
        return ROOM_NO
    context.user_data["draft"]["room_no"] = room_no
    return await ask(update, context, ROOM_TENANT)


def field_handler(state: int):
    async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        key, _, parse = FIELDS[state]
        draft = context.user_data["draft"]
        text = update.message.text.strip()
        try:
            if text == "-" and key in draft:
                pass
            elif text == "-" and parse is parse_text:
                draft[key] = "---"
            else:
                draft[key] = parse(text)
        except ValueError:
            await update.message.reply_text("⚠️ សូមវាយជាលេខត្រឹមត្រូវ៖")
            return state
        if state < ROOM_METER:
            return await ask(update, context, state + 1)
        if context.user_data.pop("move_in", False):
            saved = db.move_in_tenant(
                draft["room_no"], draft["tenant_name"], draft["tenant_phone"],
                draft["rent_usd"], draft["occupants"], draft["last_elec_meter"],
            )
            context.user_data.pop("draft", None)
            if not saved:
                await update.message.reply_text("រកមិនឃើញបន្ទប់នេះទេ។", reply_markup=main_menu())
                return END
            await asyncio.to_thread(sheets_sync.sync_room, saved)
            await update.message.reply_text(
                f"✅ បានដាក់អ្នកជួលថ្មីចូលបន្ទប់ {saved['room_no']}",
                reply_markup=kb([Btn("🚪 មើលបន្ទប់", callback_data=f"room:view:{saved['room_no']}")],
                                home_row()))
            return END
        for extra in ("updated_at", "status", "vacated_at", "tenant_seq", "sheet_room_id"):
            draft.pop(extra, None)
        saved = db.upsert_room(**draft)
        context.user_data.pop("draft", None)
        await asyncio.to_thread(sheets_sync.sync_room, saved)
        await update.message.reply_text(f"✅ បានរក្សាទុកបន្ទប់ {saved['room_no']}",
                                        reply_markup=main_menu())
        return END
    return guarded(handle)


async def room_rates_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    room = db.get_room(update.callback_query.data.split(":")[2])
    if not room:
        await show(update, "រកមិនឃើញបន្ទប់នេះទេ។", main_menu())
        return END
    context.user_data["rates"] = {
        "room_no": room["room_no"],
        "water_rate_khr": room["water_rate_khr"],
        "elec_rate_khr": room["elec_rate_khr"],
    }
    await show(update,
               f"💧 សូមវាយ *តម្លៃទឹក (៛/នាក់)* សម្រាប់បន្ទប់ {md(room['room_no'])}៖\n"
               f"(បច្ចុប្បន្ន៖ {room['water_rate_khr']:,} ៛ | វាយ - ដើម្បីរក្សាដដែល)",
               kb([Btn("⬅️ បោះបង់", callback_data=f"room:view:{room['room_no']}")]))
    return RATE_WATER


async def room_got_water_rate(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    rates = context.user_data.get("rates")
    if not rates:
        return END
    text = update.message.text.strip()
    if text != "-":
        try:
            rates["water_rate_khr"] = parse_count(text)
        except ValueError:
            await update.message.reply_text("⚠️ សូមវាយជាចំនួនគត់៖")
            return RATE_WATER
    await update.message.reply_text(
        f"⚡ សូមវាយ *តម្លៃភ្លើង (៛/kWh)* សម្រាប់បន្ទប់ {md(rates['room_no'])}៖\n"
        f"(បច្ចុប្បន្ន៖ {rates['elec_rate_khr']:,} ៛ | វាយ - ដើម្បីរក្សាដដែល)",
        parse_mode="Markdown",
        reply_markup=kb([Btn("⬅️ បោះបង់", callback_data=f"room:view:{rates['room_no']}")]))
    return RATE_ELEC


async def room_got_elec_rate(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    rates = context.user_data.get("rates")
    if not rates:
        return END
    text = update.message.text.strip()
    if text != "-":
        try:
            rates["elec_rate_khr"] = parse_count(text)
        except ValueError:
            await update.message.reply_text("⚠️ សូមវាយជាចំនួនគត់៖")
            return RATE_ELEC
    saved = db.update_room_rates(rates["room_no"], rates["water_rate_khr"], rates["elec_rate_khr"])
    context.user_data.pop("rates", None)
    if not saved:
        await update.message.reply_text("រកមិនឃើញបន្ទប់នេះទេ។", reply_markup=main_menu())
        return END
    await asyncio.to_thread(sheets_sync.sync_room, saved)
    await update.message.reply_text(
        f"✅ បានកែតម្លៃទឹក/ភ្លើងបន្ទប់ {saved['room_no']}\n"
        f"• ទឹក៖ {saved['water_rate_khr']:,} ៛/នាក់\n"
        f"• ភ្លើង៖ {saved['elec_rate_khr']:,} ៛/kWh",
        reply_markup=kb([Btn("🚪 មើលបន្ទប់", callback_data=f"room:view:{saved['room_no']}")],
                        home_row()))
    return END


async def room_vacate_ask(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    room = db.get_room(update.callback_query.data.split(":")[2])
    if not room:
        await show(update, "រកមិនឃើញបន្ទប់នេះទេ។", main_menu())
        return
    if room["status"] == "VACANT":
        await room_view(update, context)
        return
    ym = date.today().strftime("%Y-%m")
    needs_final_bill = (db.get_invoice_by_room_month(room["room_no"], ym) is None
                        and db.billing_block_reason(room["room_no"], ym) is None)
    unpaid = db.count_unpaid_invoices_for_room(room["room_no"])
    warnings_text = ""
    if needs_final_bill:
        warnings_text += f"\n\n⚠️ ខែ {ym} មិនទាន់បានគិតលុយទេ។ តើចង់ចេញវិក្កយបត្រចុងក្រោយសិនឬទេ?"
    if unpaid:
        warnings_text += (f"\n\n⚠️ មានវិក្កយបត្រមិនទាន់បង់ {unpaid} ខែ "
                          "(នៅតែរក្សាទុកក្នុងបញ្ជីបង់ប្រាក់)។")
    bill_first = ([Btn(f"🧾 ចេញវិក្កយបត្រខែ {ym} សិន",
                       callback_data=f"bill:room:{ym}:{room['room_no']}")]
                  if needs_final_bill else [])
    await show(update,
               f"🚪 *បញ្ជាក់ការចាកចេញ — បន្ទប់ {md(room['room_no'])}*\n"
               f"• អ្នកជួល៖ {md(room['tenant_name'])}\n"
               f"• កុងទ័រចុងក្រោយ៖ {room['last_elec_meter']}\n\n"
               f"ប្រវត្តិវិក្កយបត្រ និងអ្នកជួលនឹងត្រូវរក្សាទុក ហើយបន្ទប់នេះនឹងមិនបង្ហាញក្នុងការគិតលុយប្រចាំខែទេ។"
               f"{warnings_text}",
               kb(bill_first,
                  [Btn("✅ បញ្ជាក់ការចាកចេញ", callback_data=f"room:vacate_ok:{room['room_no']}")],
                  [Btn("⬅️ បោះបង់", callback_data=f"room:view:{room['room_no']}")]))


async def room_vacate_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    room = db.vacate_room(update.callback_query.data.split(":")[2])
    if not room:
        await show(update, "រកមិនឃើញបន្ទប់នេះទេ។", main_menu())
        return
    await asyncio.to_thread(sheets_sync.sync_room, room)
    await show(update,
               f"✅ បានសម្គាល់បន្ទប់ *{md(room['room_no'])}* ថាទំនេរ (រក្សាទុកប្រវត្តិរួចរាល់)។",
               kb([Btn("➕ ដាក់អ្នកជួលថ្មី", callback_data=f"room:movein:{room['room_no']}")],
                  [Btn("⬅️ បញ្ជីបន្ទប់", callback_data="room:menu")]))


# ---------- 2. monthly billing ----------

def _bill_receipt_markup(inv: dict) -> InlineKeyboardMarkup:
    return kb(
        [Btn("✅ បញ្ជាក់ថាបានបង់ប្រាក់", callback_data=f"pay:confirm:{inv['id']}")],
        [Btn("🧾 គិតបន្ទប់បន្ទាប់", callback_data=f"bill:month:{inv['billing_month']}")],
        home_row(),
    )


async def _render_bill_rooms(update: Update, ym: str) -> None:
    rooms = db.list_rooms(active_only=True)
    invoices = {i["room_no"]: i for i in db.list_invoices_by_month(ym)}
    buttons = []
    for r in rooms:
        inv = invoices.get(r["room_no"])
        icon = "⚪" if not inv else "🟢" if inv["status"] == "PAID" else "🟡"
        buttons.append(Btn(f"{icon} {r['room_no']}",
                           callback_data=f"bill:room:{ym}:{r['room_no']}"))
    text = (f"🧾 *គិតលុយខែ {ym}*\n⚪ មិនទាន់គិត | 🟡 មិនទាន់បង់ | 🟢 បង់រួច"
            if rooms else "មិនទាន់មានបន្ទប់មានអ្នកជួលទេ។")
    await show(update, text, kb(month_row("bill", ym), *chunk(buttons, 3), home_row()))


async def bill_rooms(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    ym = update.callback_query.data.split(":")[2]
    await _render_bill_rooms(update, ym)


async def bill_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.pop("bill", None)
    args = list(context.args or [])
    if not args:
        await _render_bill_rooms(update, current_month())
        return END
    try:
        room_no, ym, old_meter, new_meter, people = parse_bill_args(args)
    except ValueError as err:
        await update.effective_message.reply_text(str(err))
        return END
    try:
        inv = db.create_or_update_invoice(
            room_no, ym, new_meter,
            prev_meter_override=old_meter,
            occupants_override=people,
        )
    except ValueError as err:
        await update.effective_message.reply_text(f"⚠️ {err}")
        return END
    await asyncio.to_thread(sheets_sync.sync_invoice, inv)
    await send_receipt(update, inv, _bill_receipt_markup(inv))
    return END


async def bill_ask_meter(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    _, _, ym, room_no = update.callback_query.data.split(":")
    room = db.get_room(room_no)
    if not room:
        await show(update, "រកមិនឃើញបន្ទប់នេះទេ។", main_menu())
        return END
    existing = db.get_invoice_by_room_month(room_no, ym)
    back = [Btn("⬅️ ត្រឡប់ក្រោយ", callback_data=f"bill:month:{ym}")]
    if reason := db.billing_block_reason(room_no, ym):
        view = [Btn("🖼️ មើលវិក្កយបត្រ",
                    callback_data=f"pay:resend:{existing['id']}")] if existing else []
        await show(update, f"ℹ️ {reason}", kb(view, back))
        return END
    prev = existing["prev_meter"] if existing else room["last_elec_meter"]
    context.user_data["bill"] = {
        "room_no": room_no,
        "month": ym,
        "saved_prev": prev,
        "saved_people": room["occupants"],
        "old_meter": None,
        "new_meter": None,
    }
    await show(update,
               f"🧾 *បន្ទប់ {md(room_no)}* — ខែ {ym}\n"
               f"• កុងទ័រចាស់ដែលបានរក្សាទុក៖ {prev}\n\n"
               f"👉 វាយ *លេខកុងទ័រថ្មី* (ឧ. `{prev + 5}`)\n"
               f"ឬវាយ *ចាស់ ថ្មី* (ឧ. `{prev} {prev + 5}`)៖",
               kb(back))
    return BILL_METER


async def bill_got_meter(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    b = context.user_data.get("bill")
    if not b:
        return END
    parts = update.message.text.strip().split()
    try:
        if len(parts) == 1:
            old_override = None
            new_meter = _parse_uint(parts[0])
            effective_old = b["saved_prev"]
        elif len(parts) == 2:
            old_override = _parse_uint(parts[0])
            new_meter = _parse_uint(parts[1])
            effective_old = old_override
        else:
            raise ValueError
    except ValueError:
        await update.message.reply_text(
            "⚠️ សូមវាយលេខគត់ ១ លេខ (កុងទ័រថ្មី) ឬ ២ លេខ (ចាស់ ថ្មី)៖")
        return BILL_METER
    if new_meter < effective_old:
        await update.message.reply_text(
            f"⚠️ លេខកុងទ័រថ្មី ({new_meter}) មិនអាចតូចជាងលេខចាស់ ({effective_old}) បានទេ។")
        return BILL_METER
    b["old_meter"] = old_override
    b["new_meter"] = new_meter
    saved_people = b["saved_people"]
    await update.message.reply_text(
        f"⚡ កុងទ័រ៖ {effective_old} → {new_meter} ({new_meter - effective_old} kWh)\n\n"
        f"💧 សូមវាយ *ចំនួនអ្នកស្នាក់នៅ* (សម្រាប់គិតថ្លៃទឹក)\n"
        f"ឬចុចប៊ូតុងខាងក្រោមដើម្បីប្រើចំនួនចាស់៖",
        parse_mode="Markdown",
        reply_markup=kb(
            [Btn(f"✅ ប្រើចំនួនចាស់ ({saved_people} នាក់)", callback_data="bill:keep_people")],
            [Btn("⬅️ បោះបង់", callback_data=f"bill:month:{b['month']}")],
        ))
    return BILL_PEOPLE


async def _finalize_bill(
    update: Update, context: ContextTypes.DEFAULT_TYPE, occupants_override: int | None
) -> int:
    b = context.user_data.get("bill")
    if not b:
        return END
    try:
        inv = db.create_or_update_invoice(
            b["room_no"], b["month"], b["new_meter"],
            prev_meter_override=b["old_meter"],
            occupants_override=occupants_override,
        )
    except ValueError as err:
        await update.effective_message.reply_text(f"⚠️ {err}")
        return BILL_METER
    context.user_data.pop("bill", None)
    await asyncio.to_thread(sheets_sync.sync_invoice, inv)
    await send_receipt(update, inv, _bill_receipt_markup(inv))
    return END


async def bill_got_people(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    try:
        people = _parse_uint(update.message.text.strip())
    except ValueError:
        await update.message.reply_text("⚠️ សូមវាយចំនួនអ្នកស្នាក់នៅជាចំនួនគត់៖")
        return BILL_PEOPLE
    return await _finalize_bill(update, context, people)


async def bill_keep_people(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    return await _finalize_bill(update, context, None)


# ---------- 3. payments & summary ----------

async def _render_pay_list(update: Update, ym: str) -> None:
    unpaid = db.list_unpaid_invoices(ym)
    rows = [
        [Btn(f"🔴 {i['room_no']} — ${i['total_usd']:.2f} + {i['total_khr']:,} ៛",
             callback_data=f"pay:detail:{i['id']}"),
         Btn("✅ បង់រួច", callback_data=f"pay:confirm:{i['id']}")]
        for i in unpaid
    ]
    text = (f"✅ *ខែ {ym}* — មិនទាន់បង់ {len(unpaid)} បន្ទប់"
            if unpaid else f"ខែ {ym} គ្មានវិក្កយបត្រមិនទាន់បង់ទេ។")
    await show(update, text, kb(month_row("pay", ym), *rows, home_row()))


async def pay_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    ym = update.callback_query.data.split(":")[2]
    await _render_pay_list(update, ym)


async def unpaid_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = list(context.args or [])
    if len(args) > 1 or (len(args) == 1 and not MONTH_RE.fullmatch(args[0])):
        await update.effective_message.reply_text(
            f"⚠️ សូមប្រើ៖ /unpaid ឬ /unpaid {current_month()}")
        return
    ym = args[0] if args else current_month()
    await _render_pay_list(update, ym)


async def paid_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = list(context.args or [])
    if not args:
        await _render_pay_list(update, current_month())
        return
    if len(args) > 2:
        await update.effective_message.reply_text(
            f"⚠️ សូមប្រើ៖ /paid A02 ឬ /paid A02 {current_month()}")
        return
    room_no = args[0].strip().upper()
    if not ROOM_RE.fullmatch(room_no):
        await update.effective_message.reply_text("⚠️ លេខបន្ទប់មិនត្រឹមត្រូវទេ។")
        return
    ym = args[1] if len(args) == 2 else current_month()
    if not MONTH_RE.fullmatch(ym):
        await update.effective_message.reply_text(
            f"⚠️ ទម្រង់ខែមិនត្រឹមត្រូវទេ។ ឧ. /paid {room_no} {current_month()}")
        return
    existing = db.get_invoice_by_room_month(room_no, ym)
    if not existing:
        await update.effective_message.reply_text(
            f"⚠️ រកមិនឃើញវិក្កយបត្របន្ទប់ {room_no} ខែ {ym} ទេ។")
        return
    inv = db.mark_invoice_paid(existing["id"])
    await asyncio.to_thread(sheets_sync.sync_payment, inv)
    await send_receipt(update, inv, kb(
        [Btn("✅ បញ្ជីមិនទាន់បង់", callback_data=f"pay:month:{inv['billing_month']}")],
        home_row()))


async def sync_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        result = await asyncio.to_thread(sheets_sync.import_from_sheet)
    except Exception as err:
        log.warning("Manual /sync failed", exc_info=True)
        await update.effective_message.reply_text(
            f"⚠️ មិនអាចទាញទិន្នន័យពី Google Sheet បានទេ៖ {err}")
        return
    await update.effective_message.reply_text(
        f"✅ បានទាញទិន្នន័យពី Google Sheet រួចរាល់\n"
        f"• បន្ទប់៖ {result['rooms_imported']}\n"
        f"• វិក្កយបត្រ៖ {result['invoices_imported']}\n"
        f"• មិនទាន់បង់៖ {result['unpaid_count']}",
        reply_markup=main_menu())


async def summary_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = list(context.args or [])
    if len(args) > 1 or (len(args) == 1 and not MONTH_RE.fullmatch(args[0])):
        await update.effective_message.reply_text(
            f"⚠️ សូមប្រើ៖ /summary ឬ /summary {current_month()}")
        return
    ym = args[0] if args else current_month()
    s = db.summarize_month(ym)
    text = (
        f"📊 *សង្ខេបចំណូលខែ {ym}*\n"
        f"• វិក្កយបត្របានចេញ៖ {s['billed_count']} បន្ទប់\n"
        f"• បានបង់រួច៖ {s['paid_count']} បន្ទប់\n"
        f"• មិនទាន់បង់៖ {s['unpaid_count']} បន្ទប់\n\n"
        f"💰 *បានប្រមូលរួច*\n"
        f"• ដុល្លារ៖ ${s['collected_usd']:.2f}\n"
        f"• រៀល៖ {s['collected_khr']:,} ៛\n\n"
        f"🔴 *នៅជំពាក់*\n"
        f"• ដុល្លារ៖ ${s['remaining_usd']:.2f}\n"
        f"• រៀល៖ {s['remaining_khr']:,} ៛"
    )
    await show(update, text,
               kb([Btn("🔴 មិនទាន់បង់", callback_data=f"pay:month:{ym}"),
                   Btn("🧾 គិតលុយ", callback_data=f"bill:month:{ym}")],
                  home_row()))


async def pay_detail(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    inv = db.get_invoice_by_id(int(update.callback_query.data.split(":")[2]))
    if not inv:
        await show(update, "រកមិនឃើញវិក្កយបត្រទេ។", main_menu())
        return
    await show(update,
               f"🧾 *បន្ទប់ {md(inv['room_no'])}* — ខែ {inv['billing_month']}\n"
               f"• ថ្លៃបន្ទប់៖ ${inv['total_usd']:.2f}\n• ទឹក+ភ្លើង៖ {inv['total_khr']:,} ៛",
               kb([Btn("✅ បានបង់គ្រប់ចំនួន", callback_data=f"pay:confirm:{inv['id']}")],
                  [Btn("🖼️ ផ្ញើរូបវិក្កយបត្រ", callback_data=f"pay:resend:{inv['id']}")],
                  [Btn("⬅️ ត្រឡប់ក្រោយ", callback_data=f"pay:month:{inv['billing_month']}")]))


async def pay_confirm_or_resend(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _, action, raw_id = update.callback_query.data.split(":")
    get = db.mark_invoice_paid if action == "confirm" else db.get_invoice_by_id
    if inv := get(int(raw_id)):
        if action == "confirm":
            await asyncio.to_thread(sheets_sync.sync_payment, inv)
        await send_receipt(update, inv, kb(
            [Btn("✅ បញ្ជីមិនទាន់បង់", callback_data=f"pay:month:{inv['billing_month']}")],
            home_row()))


async def noop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    pass


# Buttons that leave any pending text question.
NAV = [
    (start, r"^menu:main$"),
    (room_menu, r"^room:menu$"),
    (room_view, r"^room:view:.+$"),
    (room_vacate_ask, r"^room:vacate:.+$"),
    (room_vacate_confirm, r"^room:vacate_ok:.+$"),
    (bill_rooms, r"^bill:month:\d{4}-\d{2}$"),
    (pay_list, r"^pay:month:\d{4}-\d{2}$"),
    (pay_detail, r"^pay:detail:\d+$"),
    (pay_confirm_or_resend, r"^pay:(confirm|resend):\d+$"),
]


def leaving(handler):
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        await handler(update, context)
        return END
    return guarded(wrapper)


def register(app: Application) -> None:
    text = filters.TEXT & ~filters.COMMAND
    slash_commands = [
        ("start", start),
        ("bill", bill_cmd),
        ("paid", paid_cmd),
        ("unpaid", unpaid_cmd),
        ("rooms", room_menu),
        ("summary", summary_cmd),
        ("sync", sync_cmd),
        ("cancel", cancel_cmd),
    ]
    states = {
        ROOM_NO: [MessageHandler(text, guarded(room_got_no))],
        BILL_METER: [MessageHandler(text, guarded(bill_got_meter))],
        BILL_PEOPLE: [
            CallbackQueryHandler(guarded(bill_keep_people), pattern=r"^bill:keep_people$"),
            MessageHandler(text, guarded(bill_got_people)),
        ],
        RATE_WATER: [MessageHandler(text, guarded(room_got_water_rate))],
        RATE_ELEC: [MessageHandler(text, guarded(room_got_elec_rate))],
    }
    states |= {s: [MessageHandler(text, field_handler(s))] for s in FIELDS}
    # The conversation goes first so commands and navigation buttons can end it.
    app.add_handler(ConversationHandler(
        entry_points=[
            CallbackQueryHandler(guarded(room_add_or_edit), pattern=r"^room:(add|edit:.+|movein:.+)$"),
            CallbackQueryHandler(guarded(room_rates_start), pattern=r"^room:rates:.+$"),
            CallbackQueryHandler(guarded(bill_ask_meter), pattern=r"^bill:room:\d{4}-\d{2}:.+$"),
        ],
        states=states,
        fallbacks=[CommandHandler(name, leaving(h)) for name, h in slash_commands]
        + [CallbackQueryHandler(leaving(h), pattern=p) for h, p in NAV],
        allow_reentry=True,
    ))
    for name, handler in slash_commands:
        app.add_handler(CommandHandler(name, guarded(handler)))
    app.add_handler(CommandHandler("myid", myid))
    for handler, pattern in NAV:
        app.add_handler(CallbackQueryHandler(guarded(handler), pattern=pattern))
    app.add_handler(CallbackQueryHandler(guarded(noop), pattern=r"^noop$"))


async def _startup(app: Application) -> None:
    db.init_db()
    if sheets_sync.is_configured():
        try:
            result = await asyncio.to_thread(sheets_sync.import_from_sheet)
            log.info(
                "Startup sheet sync ok: rooms=%s invoices=%s unpaid=%s",
                result["rooms_imported"], result["invoices_imported"], result["unpaid_count"],
            )
        except Exception:
            log.warning("Startup sheet sync failed; continuing with local DB", exc_info=True)
    await app.bot.set_my_commands(COMMANDS)


async def post_init(app: Application) -> None:
    await _startup(app)


async def post_shutdown(app: Application) -> None:
    await renderer.stop()


def build_webhook_app(ptb_app: Application, webhook_base_url: str, webhook_secret: str = ""):
    """Build Starlette ASGI app with Render health checks and Telegram webhook endpoint."""
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    webhook_url = f"{webhook_base_url.rstrip('/')}/webhook"

    @asynccontextmanager
    async def lifespan(_app):
        await ptb_app.initialize()
        await ptb_app.start()
        try:
            await _startup(ptb_app)
            await ptb_app.bot.set_webhook(
                url=webhook_url,
                secret_token=webhook_secret or None,
                allowed_updates=Update.ALL_TYPES,
                drop_pending_updates=False,
            )
            log.info("Webhook configured at %s", webhook_url)
            yield
        finally:
            await ptb_app.stop()
            await ptb_app.shutdown()
            await renderer.stop()

    async def health(_request: Request) -> JSONResponse:
        return JSONResponse({"ok": True, "mode": "webhook"})

    async def webhook(request: Request) -> JSONResponse:
        if webhook_secret:
            header = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
            if not hmac.compare_digest(header, webhook_secret):
                return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "invalid json"}, status_code=400)
        update = Update.de_json(payload, ptb_app.bot)
        if update is not None:
            await ptb_app.process_update(update)
        return JSONResponse({"ok": True})

    return Starlette(
        routes=[
            Route("/", health, methods=["GET"]),
            Route("/health", health, methods=["GET"]),
            Route("/webhook", webhook, methods=["POST"]),
        ],
        lifespan=lifespan,
    )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its URLs contain secrets
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    if not token:
        raise SystemExit("Missing TELEGRAM_BOT_TOKEN in .env")
    if not ALLOWED_USERS:
        log.warning("ALLOWED_USERS is empty: only /myid will work.")

    webhook_base_url = (os.getenv("WEBHOOK_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").strip()
    port = int(os.getenv("PORT", "10000"))
    webhook_secret = (os.getenv("WEBHOOK_SECRET") or os.getenv("SHEET_SYNC_SECRET") or "").strip()

    if webhook_base_url:
        import uvicorn

        ptb_app = Application.builder().token(token).updater(None).build()
        register(ptb_app)
        asgi_app = build_webhook_app(ptb_app, webhook_base_url, webhook_secret)
        uvicorn.run(asgi_app, host="0.0.0.0", port=port, log_level="info")
    else:
        app = (Application.builder().token(token)
               .post_init(post_init).post_shutdown(post_shutdown).build())
        register(app)
        app.run_polling()


if __name__ == "__main__":
    main()
