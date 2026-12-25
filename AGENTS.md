# Guide for AI agents

Khmer-language Telegram bot for one rental house: rooms, monthly billing, payment confirmation.

## Files
- `bot.py`: handlers and menus. `register(app)` wires them.
- `db.py`: all SQL and billing rules (`rental.db` sits beside it).
- `receipt.py`: invoice HTML and PNG rendering; shop name and phone are constants at the top.
- `tests/test_app.py`: offline tests with a fake Telegram server.

## Commands
- Setup: `pip install -r requirements-dev.txt && playwright install chromium`
- Test (run after every change): `pytest -q`
- Run: `python bot.py`

## Rules to keep
- All user-facing text is Khmer.
- Money: rent in USD; water and electricity in KHR (integers). No currency conversion.
- Paid invoices, and months older than a room's latest invoice, cannot be changed.
- Wrap every handler in `guarded` (only `/myid` is public).
- Escape user text with `md()` in Markdown messages; use `show()` for button replies.
- New navigation buttons go in `NAV`, so they cancel a pending question.
- Callback data: `menu:main`, `room:{menu,add,view:R,edit:R}`, `bill:{month:M,room:M:R}`,
  `pay:{month:M,detail:ID,confirm:ID,resend:ID}`.
- Schema changes need a migration; `CREATE TABLE IF NOT EXISTS` does not alter tables.
- Never commit `.env` or `rental.db`.

## Possible next tasks (not built)
Edit water/electricity rates in the bot, delete or vacate a room, undo a payment,
partial payments, meter replacement/rollover, monthly CSV export, database backup.
