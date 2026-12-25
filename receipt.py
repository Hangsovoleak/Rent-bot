"""Traditional A4 Khmer rental receipt (PNG & PDF) rendered with headless Chromium."""
import asyncio
import base64
import html
import mimetypes
import os
from pathlib import Path
from typing import Any

from playwright.async_api import Browser, Playwright, async_playwright

SHOP_NAME = "ផ្ទះជួលម៉ាក់លីហេង"
OWNER_INFO = "ម្ចាស់ផ្ទះ៖ វ៉ាងគីមហ៊័រ"
SHOP_PHONE = "066 399 934"
SHOP_ADDRESS = ""
FOOTER_NOTE = "សូមអរគុណសម្រាប់ការស្នាក់នៅ និងការបង់ប្រាក់ទាន់ពេលវេលា!"

CSS = """
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700&family=Kantumruy+Pro:wght@400;500;600;700&family=Moul&display=swap');

:root {
  --navy: #064A85;
  --text: #222222;
  --muted: #64748B;
  --white: #FFFFFF;
  --border: #E5E7EB;
  --light-blue: #EFF6FF;
  --paid: #16A34A;
  --unpaid: #DC2626;
  --pending: #D97706;
}

@page {
  size: A4 portrait;
  margin: 0;
}

* { box-sizing: border-box; margin: 0; padding: 0; }

html, body {
  background: var(--white);
  color: var(--text);
  font-family: 'Kantumruy Pro', 'Inter', Arial, 'Noto Sans Khmer', 'Khmer OS Siemreap', sans-serif;
  font-size: 13.5px;
  line-height: 1.65;
  -webkit-font-smoothing: antialiased;
}

.page {
  width: 794px;
  min-height: 1123px;
  margin: 0 auto;
  padding: 54px 58px 48px;
  background: var(--white);
  display: flex;
  flex-direction: column;
}

.num {
  font-family: 'Inter', Arial, 'Kantumruy Pro', 'Noto Sans Khmer', sans-serif;
  font-variant-numeric: tabular-nums;
}

/* Header */
.header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 28px;
}

.brand-name {
  font-family: 'Moul', 'Kantumruy Pro', 'Noto Sans Khmer', serif;
  font-size: 19px;
  font-weight: 400;
  color: var(--text);
  line-height: 1.85;
}

.brand-meta {
  font-size: 13px;
  color: var(--muted);
  line-height: 1.75;
  margin-top: 4px;
}

.logo-slot {
  width: 220px;
  min-height: 76px;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-shrink: 0;
}

.logo-slot img {
  max-width: 200px;
  max-height: 76px;
  object-fit: contain;
  display: block;
}

/* Receipt title (right-aligned, matching reference) */
.title-block {
  margin-top: 44px;
  text-align: right;
}

.title-km {
  font-family: 'Kantumruy Pro', 'Noto Sans Khmer', sans-serif;
  font-size: 28px;
  font-weight: 700;
  color: var(--navy);
  line-height: 1.5;
}

.title-en {
  font-family: 'Inter', Arial, sans-serif;
  font-size: 15px;
  font-weight: 700;
  color: var(--navy);
  letter-spacing: 0.14em;
  margin-top: 2px;
}

/* Tenant & receipt metadata (two columns) */
.meta-section {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 32px;
  margin-top: 32px;
}

.meta-left {
  flex: 1;
  min-width: 0;
}

.field-label {
  font-size: 12px;
  font-weight: 700;
  color: var(--navy);
  line-height: 1.55;
}

.tenant-name {
  font-size: 17px;
  font-weight: 600;
  color: var(--text);
  margin-top: 2px;
  line-height: 1.65;
  word-break: break-word;
}

.meta-line {
  font-size: 13px;
  color: var(--text);
  margin-top: 3px;
  line-height: 1.65;
}

.room-row {
  margin-top: 12px;
}

.room-value {
  font-family: 'Inter', Arial, 'Kantumruy Pro', sans-serif;
  font-size: 16px;
  font-weight: 700;
  color: var(--text);
  margin-top: 1px;
}

.meta-right {
  width: 315px;
  flex-shrink: 0;
  border-collapse: collapse;
}

.meta-right td {
  padding: 4px 0;
  vertical-align: baseline;
  font-size: 13px;
  line-height: 1.6;
}

.meta-right td.k {
  color: var(--navy);
  font-weight: 700;
  font-size: 12px;
  text-align: right;
  padding-right: 16px;
  white-space: nowrap;
}

.meta-right td.v {
  color: var(--text);
  font-weight: 600;
  text-align: right;
  white-space: nowrap;
}

/* Traditional invoice billing table */
.billing-table {
  width: 100%;
  border-collapse: collapse;
  margin-top: 40px;
}

.billing-table thead tr {
  background: var(--navy);
}

.billing-table th {
  color: var(--white);
  font-size: 12px;
  font-weight: 700;
  padding: 11px 12px;
  text-align: left;
  letter-spacing: 0.02em;
  line-height: 1.5;
  white-space: nowrap;
}

.billing-table th.num-col,
.billing-table td.num-col {
  text-align: right;
}

.billing-table th.qty-col,
.billing-table td.qty-col {
  text-align: left;
  width: 108px;
  white-space: nowrap;
}

.billing-table th.price-col,
.billing-table td.price-col {
  width: 138px;
  white-space: nowrap;
}

.billing-table th.amt-col,
.billing-table td.amt-col {
  width: 148px;
  white-space: nowrap;
}

.billing-table tbody td {
  padding: 16px 12px;
  vertical-align: top;
  border-bottom: 1px solid var(--border);
  font-size: 13.5px;
  color: var(--text);
  background: var(--white);
  line-height: 1.65;
}

.billing-table tbody tr:last-child td {
  border-bottom: 1.5px solid var(--navy);
}

.desc-title {
  font-weight: 600;
  color: var(--text);
  line-height: 1.65;
}

.desc-sub {
  font-size: 12px;
  color: var(--muted);
  margin-top: 2px;
  line-height: 1.6;
}

/* Right-aligned payment summary */
.summary-wrap {
  display: flex;
  justify-content: flex-end;
  margin-top: 10px;
}

.summary-table {
  width: 340px;
  border-collapse: collapse;
}

.summary-table td {
  padding: 9px 10px;
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--text);
}

.summary-table td.v {
  text-align: right;
  font-weight: 600;
  white-space: nowrap;
}

.summary-table tr.total-row {
  background: var(--light-blue);
}

.summary-table tr.total-row td {
  border-top: 1.5px solid var(--navy);
  border-bottom: 1.5px solid var(--navy);
  color: var(--navy);
  font-weight: 700;
  font-size: 14.5px;
  padding: 11px 10px;
}

/* Payment status (restrained inline indicator) */
.status-wrap {
  display: flex;
  justify-content: flex-end;
  margin-top: 16px;
}

.status-line {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 5px 12px;
  border: 1px solid var(--border);
  font-size: 13px;
  font-weight: 700;
  line-height: 1.55;
  background: var(--white);
}

.status-dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  display: inline-block;
  flex-shrink: 0;
}

.status-PAID { color: var(--paid); border-color: #BBF7D0; }
.status-PAID .status-dot { background: var(--paid); }
.status-UNPAID { color: var(--unpaid); border-color: #FECACA; }
.status-UNPAID .status-dot { background: var(--unpaid); }
.status-PENDING { color: var(--pending); border-color: #FDE68A; }
.status-PENDING .status-dot { background: var(--pending); }

/* Footer pushed cleanly to bottom of A4 page */
.footer {
  margin-top: auto;
  padding-top: 28px;
  border-top: 1px solid var(--border);
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 28px;
}

.notes {
  flex: 1;
  min-width: 0;
}

.notes-text {
  font-size: 13px;
  color: var(--text);
  margin-top: 5px;
  line-height: 1.75;
}

.notes-contact {
  font-size: 12.5px;
  color: var(--muted);
  margin-top: 8px;
  line-height: 1.65;
}

.barcode-box {
  text-align: right;
  flex-shrink: 0;
}

.barcode {
  display: inline-flex;
  align-items: stretch;
  height: 30px;
}

.barcode i {
  display: block;
  background: var(--text);
}

.receipt-ref {
  font-family: 'Inter', Arial, monospace;
  font-size: 11.5px;
  color: var(--muted);
  margin-top: 5px;
  letter-spacing: 0.04em;
}

@media print {
  html, body { width: 210mm; min-height: 297mm; margin: 0; padding: 0; }
  .page { width: 210mm; min-height: 297mm; margin: 0; }
}

@media screen and (max-width: 820px) {
  body { overflow-x: auto; }
}
"""


def _usd(v: float) -> str:
    return f"${v:,.2f}"


def _khr(v: int) -> str:
    return f"{v:,} ៛"


def _barcode(text: str) -> str:
    """Decorative only; not scannable."""
    bars = []
    for i, ch in enumerate((text * 2)[:52]):
        width = 2 if (ord(ch) + i) % 3 == 0 else 3 if (ord(ch) + i) % 5 == 0 else 1
        bars.append(f'<i style="width:{width}px;margin-right:{2 + i % 2}px"></i>')
    return "".join(bars)


def _load_logo_data_uri(logo_path: str | Path | None = None) -> str:
    raw = str(logo_path) if logo_path is not None else os.getenv("RECEIPT_LOGO_PATH", "").strip()
    if not raw:
        return ""
    path = Path(raw)
    if not path.is_file():
        return ""
    mime = mimetypes.guess_type(path.name)[0] or "image/png"
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _status_meta(raw_status: str) -> tuple[str, str]:
    status = str(raw_status or "").strip().upper()
    if status == "PAID":
        return "PAID", "បានបង់ (PAID)"
    if status == "PENDING":
        return "PENDING", "កំពុងរង់ចាំ (PENDING)"
    return "UNPAID", "មិនទាន់បង់ (UNPAID)"


def build_receipt_html(inv: dict[str, Any], logo_path: str | Path | None = None) -> str:
    status_cls, status_label = _status_meta(inv.get("status", "UNPAID"))
    due_usd = max(0.0, round(inv["total_usd"] - inv["paid_usd"], 2))
    due_khr = max(0, inv["total_khr"] - inv["paid_khr"])
    esc = {k: html.escape(str(v)) for k, v in inv.items()}

    logo_uri = _load_logo_data_uri(logo_path)
    logo_html = f'<img src="{logo_uri}" alt="Logo">' if logo_uri else ""

    addr_line = f'<div>{html.escape(SHOP_ADDRESS)}</div>' if SHOP_ADDRESS else ""
    paid_date_row = (
        f'<tr><td class="k">ថ្ងៃបង់ប្រាក់ / PAID DATE</td><td class="v num">{esc["paid_at"]}</td></tr>'
        if status_cls == "PAID" and inv.get("paid_at")
        else ""
    )
    phone_line = (
        f'<div class="meta-line">ទូរស័ព្ទ៖ <span class="num">{esc["tenant_phone"]}</span></div>'
        if inv.get("tenant_phone") and inv["tenant_phone"] != "---"
        else ""
    )

    due_combined = f"{_usd(due_usd)} + {_khr(due_khr)}"
    return f"""<!DOCTYPE html>
<html lang="km">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width,initial-scale=1.0">
  <style>{CSS}</style>
</head>
<body>
  <div class="page">
    <div class="header">
      <div>
        <h1 class="brand-name">{html.escape(SHOP_NAME)}</h1>
        <div class="brand-meta">
          {addr_line}
          <div>{html.escape(OWNER_INFO)}</div>
          <div>ទូរស័ព្ទ៖ <span class="num">{html.escape(SHOP_PHONE)}</span></div>
        </div>
      </div>
      <div class="logo-slot">{logo_html}</div>
    </div>

    <div class="title-block">
      <div class="title-km">បង្កាន់ដៃបង់ប្រាក់</div>
      <div class="title-en">RENT RECEIPT</div>
    </div>

    <div class="meta-section">
      <div class="meta-left">
        <div class="field-label">អ្នកជួល</div>
        <div class="tenant-name">{esc['tenant_name']}</div>
        {phone_line}
        <div class="room-row">
          <div class="field-label">បន្ទប់ / ROOM</div>
          <div class="room-value">{esc['room_no']}</div>
        </div>
      </div>
      <table class="meta-right">
        <tr>
          <td class="k">លេខបង្កាន់ដៃ / RECEIPT NO.</td>
          <td class="v num">{esc['receipt_no']}</td>
        </tr>
        <tr>
          <td class="k">ខែសម្រាប់បង់ / BILLING MONTH</td>
          <td class="v num">{esc['billing_month']}</td>
        </tr>
        <tr>
          <td class="k">ថ្ងៃចេញវិក្កយបត្រ / RECEIPT DATE</td>
          <td class="v num">{esc['issue_date']}</td>
        </tr>
        {paid_date_row}
      </table>
    </div>

    <table class="billing-table">
      <thead>
        <tr>
          <th class="qty-col">បរិមាណ / QTY</th>
          <th>បរិយាយ / DESCRIPTION</th>
          <th class="num-col price-col">តម្លៃឯកតា / UNIT PRICE</th>
          <th class="num-col amt-col">សរុប / AMOUNT</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td class="qty-col num">1</td>
          <td>
            <div class="desc-title">ថ្លៃបន្ទប់ / Monthly Room Rent</div>
            <div class="desc-sub">ប្រចាំខែ {esc['billing_month']}</div>
          </td>
          <td class="num-col price-col num">{_usd(inv['rent_usd'])}</td>
          <td class="num-col amt-col num">{_usd(inv['rent_usd'])}</td>
        </tr>
        <tr>
          <td class="qty-col num">{inv['occupants']} នាក់</td>
          <td>
            <div class="desc-title">ថ្លៃទឹក / Water Charge</div>
            <div class="desc-sub num">{_khr(inv['water_rate_khr'])} × {inv['occupants']} នាក់</div>
          </td>
          <td class="num-col price-col num">{_khr(inv['water_rate_khr'])}</td>
          <td class="num-col amt-col num">{_khr(inv['water_total_khr'])}</td>
        </tr>
        <tr>
          <td class="qty-col num">{inv['elec_kwh']} kWh</td>
          <td>
            <div class="desc-title">ថ្លៃភ្លើង / Electricity Charge</div>
            <div class="desc-sub num">កុងទ័រ៖ {inv['prev_meter']} → {inv['curr_meter']} = {inv['elec_kwh']} kWh × {_khr(inv['elec_rate_khr'])}</div>
          </td>
          <td class="num-col price-col num">{_khr(inv['elec_rate_khr'])}</td>
          <td class="num-col amt-col num">{_khr(inv['elec_total_khr'])}</td>
        </tr>
      </tbody>
    </table>

    <div class="summary-wrap">
      <table class="summary-table">
        <tr>
          <td>សរុបទឹកប្រាក់ (USD)</td>
          <td class="v num">{_usd(inv['total_usd'])}</td>
        </tr>
        <tr>
          <td>សរុបប្រាក់រៀល (ទឹក + ភ្លើង)</td>
          <td class="v num">{_khr(inv['total_khr'])}</td>
        </tr>
        <tr>
          <td>បានបង់</td>
          <td class="v num">{_usd(inv['paid_usd'])} + {_khr(inv['paid_khr'])}</td>
        </tr>
        <tr class="total-row">
          <td>នៅសល់ត្រូវបង់</td>
          <td class="v num">{due_combined}</td>
        </tr>
      </table>
    </div>

    <div class="status-wrap">
      <span class="status-line status-{status_cls}">
        <span class="status-dot"></span>
        <span>{status_label}</span>
      </span>
    </div>

    <div class="footer">
      <div class="notes">
        <div class="field-label">កំណត់ចំណាំ / NOTES</div>
        <div class="notes-text">{html.escape(FOOTER_NOTE)}</div>
        <div class="notes-contact">{html.escape(OWNER_INFO)} | ទូរស័ព្ទ៖ <span class="num">{html.escape(SHOP_PHONE)}</span></div>
      </div>
      <div class="barcode-box">
        <div class="barcode">{_barcode(inv['receipt_no'])}</div>
        <div class="receipt-ref">{esc['receipt_no']}</div>
      </div>
    </div>
  </div>
</body>
</html>"""


class ReceiptRenderer:
    """One shared Chromium instance, started on first use."""

    def __init__(self) -> None:
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._lock = asyncio.Lock()

    async def start(self) -> None:
        async with self._lock:
            if self._browser and self._browser.is_connected():
                return
            if self._pw is None:
                self._pw = await async_playwright().start()
            self._browser = await self._pw.chromium.launch()

    async def stop(self) -> None:
        if self._browser:
            await self._browser.close()
        if self._pw:
            await self._pw.stop()
        self._browser = self._pw = None

    async def _open_receipt_page(self, invoice: dict[str, Any]):
        await self.start()
        page = await self._browser.new_page(viewport={"width": 794, "height": 1123},
                                            device_scale_factor=2)
        await page.set_content(build_receipt_html(invoice), wait_until="networkidle")
        await page.evaluate("document.fonts.ready.then(() => true)")
        return page

    async def render_png(self, invoice: dict[str, Any]) -> bytes:
        page = await self._open_receipt_page(invoice)
        try:
            return await page.locator(".page").screenshot(type="png")
        finally:
            await page.close()

    async def render_pdf(self, invoice: dict[str, Any]) -> bytes:
        page = await self._open_receipt_page(invoice)
        try:
            return await page.pdf(
                format="A4",
                print_background=True,
                margin={"top": "0mm", "right": "0mm", "bottom": "0mm", "left": "0mm"},
            )
        finally:
            await page.close()
