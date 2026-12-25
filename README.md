<div align="center">
  <img src="assets/rent-bot-logo.webp" alt="Rent-Bot Logo" width="180" />

  <h1>Welcome to Rent-Bot</h1>

  <p>
    <strong>Rent-Bot</strong> is a Khmer-language Telegram bot built for a single rental house to manage rooms, calculate monthly bills with minimal typing, issue traditional A4 Khmer payment receipts, confirm payments, and sync everything with Google Sheets.
  </p>
</div>

---

## What is Rent-Bot?

**Rent-Bot** is a private, owner-only rental management assistant backed by SQLite (`rental.db`) with optional 2-way Google Sheets sync through an Apps Script HTTP bridge. It runs locally via Telegram polling (`python bot.py`) or in production on Render (Docker Web Service via Starlette + Uvicorn webhook).

### Money & Billing Rules
- **Room rent:** USD (`$`), rounded to 2 decimal places
- **Water & electricity:** Cambodian Riel (`៛`, integers) — no currency conversion
- **Water formula:** `occupants × water_rate_khr` (default `5,000 ៛/person`)
- **Electricity formula:** `(new_meter - old_meter) × elec_rate_khr` (default `1,500 ៛/kWh`)
- **Data protection:**
  - Paid invoices and months older than a room's latest invoice are locked.
  - Prior tenants' invoices (even if still `UNPAID`) are protected by `tenant_seq` so a new tenant moving in on the same day with a lower starting meter can never overwrite an earlier tenant's bill.
  - Vacant rooms are excluded from monthly billing while preserving full tenant and invoice history.

---

## What Rent-Bot Can Do

<div align="center">
  <img src="assets/rent-bot-banner.jpg" alt="Rent-Bot Overview — Room Keys, Rental Checklist, and Billing" width="440" />
</div>

- **Slash-Command-First Billing** — Minimal numeric input via guided buttons or fast 1-line commands (`/bill A02 1965`).
- **Room & Tenant Lifecycle** — Add/edit rooms, update per-room water and electricity rates in 2 prompts, mark a tenant moved out (with a warning and 1-tap button to issue the final bill if the current month is unbilled), and move in a new tenant with a new starting meter.
- **Traditional A4 Khmer Receipts** — Generates clean, printable A4 PNG receipts (and supports A4 PDF export via `ReceiptRenderer.render_pdf()`) using headless Chromium with `Moul`, `Kantumruy Pro`, and `Inter` typography.
- **Payment Tracking & Monthly Summary** — List unpaid bills, confirm full payment in 1 tap or with `/paid`, resend receipts anytime, and view monthly collected vs. remaining totals separately in USD and KHR.
- **2-Way Google Sheets Sync** — Imports historical rooms, bills, and payments from an Apps Script Web App bridge on demand (`/sync` or CLI) and automatically restores data on container startup. Mutations (rooms, bills, payments) write back non-fatally.
- **Owner-Only Security** — Every handler except `/myid` checks `ALLOWED_USERS` and fails closed when empty; webhook requests verify `X-Telegram-Bot-Api-Secret-Token` with constant-time comparison.

---

## Sample Receipt Output

Every bill and payment confirmation generates a clean, printable A4 Khmer rental receipt (`បង្កាន់ដៃបង់ប្រាក់ / RENT RECEIPT`) modeled after a traditional business invoice:

<div align="center">
  <img src="assets/receipt-sample.jpg" alt="Rent-Bot Sample Khmer Rental Receipt (PAID)" width="600" style="border: 1px solid #E5E7EB;" />
</div>

- Two-column header with property/owner contact info and optional logo (`RECEIPT_LOGO_PATH`).
- Clear tenant details, room number, receipt reference number, billing month, receipt date, and paid date.
- Traditional 4-column table (`QTY`, `DESCRIPTION`, `UNIT PRICE`, `AMOUNT`) with supporting water and electricity meter readings underneath descriptions.
- Right-aligned USD/KHR summary ending with the highlighted `នៅសល់ត្រូវបង់` total row, status badge (`បានបង់ (PAID)`, `មិនទាន់បង់ (UNPAID)`, or `កំពុងរង់ចាំ (PENDING)`), notes, and reference barcode.

---

## Telegram Commands

Commands are registered automatically in Telegram's `/` menu on startup:

| Command | Description | Examples |
| --- | --- | --- |
| `/start` | Main menu and command list | `/start` |
| `/bill` | Guided monthly billing or fast 1-line billing | `/bill` · `/bill A02 1965` · `/bill A02 1960 1965` · `/bill A02 1960 1965 2` · `/bill A02 2026-12 1960 1965 2` |
| `/paid` | List unpaid rooms with 1-tap confirm, or mark paid immediately | `/paid` · `/paid A02` · `/paid A02 2026-12` |
| `/unpaid` | View unpaid invoices for the current or given month | `/unpaid` · `/unpaid 2026-12` |
| `/rooms` | Manage rooms (add, edit, rates, move-out, move-in) | `/rooms` |
| `/summary` | Monthly totals: billed, paid, unpaid, collected & remaining (USD + KHR) | `/summary` · `/summary 2026-12` |
| `/sync` | Pull latest data from Google Sheets bridge into SQLite | `/sync` |
| `/cancel` | Cancel any active prompt and return to `/start` | `/cancel` |
| `/myid` | Show your Telegram user ID (public, used for setup) | `/myid` |

---

## Project Structure

| File / Folder | Purpose |
| --- | --- |
| `bot.py` | Telegram handlers, slash commands, guided flows, startup sync, and dual-mode polling/webhook server |
| `db.py` | SQLite schema, idempotent migrations (`status`, `vacated_at`, `tenant_seq`, `sheet_room_id`), and billing rules |
| `receipt.py` | Traditional A4 Khmer HTML receipt template and Chromium PNG/PDF renderer |
| `sheets_sync.py` | `httpx`-based Apps Script Web App JSON bridge (import, CLI `--import`, and non-fatal write-back) |
| `Dockerfile` / `.dockerignore` | Production Docker image for Render (Python 3.11, `fonts-noto-core`, Playwright Chromium) |
| `tests/test_app.py` | Offline tests for billing rules, `tenant_seq` protection, slash commands, receipt HTML, startup sync, and webhook routes |
| `tests/test_sheets_sync.py` | Offline tests with mocked `httpx` responses for bridge import, fallback parsing, idempotency, and write-back |
| `assets/` | Repository mascot logo, banner artwork, and sample receipt screenshot |

---

## Environment Variables

Configure in `.env` (local) or Render Environment Variables (production):

| Variable | Required | Description |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | Yes | Bot token from `@BotFather` |
| `ALLOWED_USERS` | Yes | Comma-separated Telegram numeric user IDs allowed to operate the bot |
| `SHEET_BRIDGE_URL` | Optional | Google Apps Script Web App `/exec` URL for import & 2-way sync |
| `SHEET_SYNC_SECRET` | Optional | Shared secret for the Apps Script bridge (also reused as webhook secret fallback) |
| `WEBHOOK_URL` | Optional | Public HTTPS base URL to enable webhook mode (on Render, `RENDER_EXTERNAL_URL` is auto-detected) |
| `WEBHOOK_SECRET` | Optional | Secret token verified via `X-Telegram-Bot-Api-Secret-Token` on `POST /webhook` |
| `PORT` | Optional | HTTP port for webhook server (default: `10000`) |
| `RECEIPT_LOGO_PATH` | Optional | Path to a business logo image shown in the top-right header of receipts |

---

## Setup & Usage

### 1. Local Development (Polling Mode)

```bash
sudo apt install -y fonts-noto-core      # Linux: Khmer glyphs for receipts
python3 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
playwright install chromium              # Linux may also need: playwright install-deps chromium
cp .env.example .env                     # add TELEGRAM_BOT_TOKEN (and optional bridge vars)
python bot.py
```

1. Send `/myid` to the bot to get your Telegram user ID.
2. Put that ID in `ALLOWED_USERS=` inside `.env`.
3. Restart `python bot.py` and send `/start`.

### 2. Import Existing Data from Google Sheets (Optional)

Once `SHEET_BRIDGE_URL` and `SHEET_SYNC_SECRET` are set in `.env`:

```bash
python sheets_sync.py --import
```

You can also run `/sync` inside Telegram at any time.

### 3. Deploy to Render (Docker Web Service)

1. Push the repository to GitHub (never commit `.env` or `rental.db`).
2. Create a new **Web Service** on Render connected to the repo with runtime **Docker**.
3. Set `TELEGRAM_BOT_TOKEN`, `ALLOWED_USERS`, and (recommended for persistence across restarts) `SHEET_BRIDGE_URL` and `SHEET_SYNC_SECRET`.
4. Render automatically provides `RENDER_EXTERNAL_URL` and `PORT`, switching `bot.py` into webhook mode (`GET /` and `GET /health` return `200 OK`, `POST /webhook` handles Telegram updates). Chromium launches lazily on the first receipt render so health checks stay fast.

### 4. Run Tests

```bash
pytest -q
```

---

## Backup & Security

Back up `rental.db` regularly — it holds all rooms, tenant history, and payment records. When Google Sheets sync is enabled, a fresh container also restores rooms and invoices from your sheet on startup. Never commit `.env` or `rental.db`.

See [AGENTS.md](AGENTS.md) before asking an AI agent to change the code.
