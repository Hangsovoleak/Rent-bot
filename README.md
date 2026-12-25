<div align="center">
  <img src="assets/rent-bot-logo.webp" alt="Rent-Bot Logo" width="180" />

  <h1>Welcome to Rent-Bot</h1>

  <p>
    <strong>Rent-Bot</strong> is a Khmer-language Telegram bot built to help a rental-house owner manage rooms, calculate monthly bills, issue thermal-style receipt images, and confirm payments — all from Telegram.
  </p>
</div>

---

## What is Rent-Bot?

**Rent-Bot** is a simple, private, single-owner rental management bot backed by SQLite. Instead of tracking notebooks or spreadsheets by hand, the owner taps buttons in Telegram to keep room records, enter monthly electricity meter readings, send clean Khmer invoice PNGs to tenants, and mark invoices as paid.

### Money & Billing Rules
- **Room rent:** USD (`$`), rounded to 2 decimal places
- **Water & electricity:** Cambodian Riel (`៛`, integers) — no currency conversion
- **Protection against accidental changes:** Paid invoices and months older than a room's latest invoice are locked

---

## What Rent-Bot Can Do

<div align="center">
  <img src="assets/rent-bot-banner.jpg" alt="Rent-Bot Overview — Room Keys, Rental Checklist, and Billing" width="460" />
</div>

- **Room & Tenant Management (`កត់ត្រាបន្ទប់`)**
  - Add and edit rooms (room number, tenant name, phone, monthly rent, occupants, electricity meter).
  - Edit each room's **water rate** (`៛/person`) and **electricity rate** (`៛/kWh`) in two quick prompts without changing past paid invoices.
  - **Tenant moved out (`អ្នកជួលចាកចេញ`):** Mark a room vacant while archiving tenant history and keeping all past invoices (including unpaid ones in the payment list).
  - **New tenant move-in (`ដាក់អ្នកជួលថ្មី`):** Assign a new tenant to a vacant room with a new starting electricity meter while preserving the room's rates and history.
- **Monthly Billing (`គិតលុយតាមខែ`)**
  - Browse month by month with clear room status indicators (`⚪` unbilled, `🟡` unpaid, `🟢` paid).
  - Vacant rooms are automatically excluded from monthly billing.
  - Enter the new meter reading to calculate water and electricity usage and generate a bill.
  - Re-billing the latest unpaid month keeps the original previous reading and receipt number.
- **Thermal-Style Receipt Images**
  - Renders clean Khmer invoice PNGs via headless Chromium with shop/owner info, room, month, meter readings, line totals, paid/due amounts, status stamp, and receipt number.
- **Payment Confirmation (`បញ្ជាក់ការបង់ប្រាក់`)**
  - View unpaid invoices by month, inspect totals, confirm full payment (idempotent timestamp), and resend receipt images anytime.
- **Owner-Only Security**
  - Every handler except `/myid` checks `ALLOWED_USERS` and fails closed when empty.
  - Unwanted taps cleanly cancel pending input prompts.

---

## Project Structure

| File | Purpose |
| --- | --- |
| `bot.py` | Telegram bot handlers, Khmer menus, and conversation flows |
| `db.py` | SQLite storage, schema migrations, and billing rules (`rental.db` sits beside it) |
| `receipt.py` | HTML invoice template and PNG rendering with Playwright |
| `tests/test_app.py` | Offline test suite using a fake Telegram server |
| `assets/` | Repository mascot logo and banner artwork |

---

## Setup & Usage

```bash
sudo apt install -y fonts-noto-core      # Linux: Khmer glyphs for receipts
python3 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
playwright install chromium              # Linux may also need: playwright install-deps chromium
cp .env.example .env                     # add your BotFather token
python bot.py
```

1. Send `/myid` to the bot to get your Telegram user ID.
2. Put that number in `ALLOWED_USERS=` inside `.env`.
3. Restart the bot and send `/start`.

### Run Tests

```bash
pytest -q
```

### Backup Note

Back up `rental.db` regularly — it stores all rooms, tenant history, and payment records. Never commit `.env` or `rental.db`.
See [AGENTS.md](AGENTS.md) before asking an AI agent to change the code.
