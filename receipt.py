"""Modern Khmer rental receipt PNG rendered with headless Chromium."""
import asyncio
import html
from typing import Any

from playwright.async_api import Browser, Playwright, async_playwright

SHOP_NAME = "ផ្ទះជួលម៉ាក់លីហេង"
OWNER_INFO = "ម្ចាស់ផ្ទះ៖ វ៉ាងគីមហ៊័រ"
SHOP_PHONE = "066 399 934"
FOOTER_NOTE = "សូមអរគុណសម្រាប់ការស្នាក់នៅ និងការបង់ប្រាក់ទាន់ពេលវេលា!"

CSS = """
@import url('https://fonts.googleapis.com/css2?family=Battambang:wght@400;700&family=JetBrains+Mono:wght@500;700&family=Kantumruy+Pro:wght@400;500;600;700&family=Moul&display=swap');

:root {
  --blue: #2563EB;
  --navy: #1E293B;
  --blue-soft: #EFF6FF;
  --blue-border: #BFDBFE;
  --white: #FFFFFF;
  --bg: #F8FAFC;
  --border: #E2E8F0;
  --muted: #64748B;
  --paid: #16A34A;
  --paid-bg: #F0FDF4;
  --paid-border: #BBF7D0;
  --unpaid: #DC2626;
  --unpaid-bg: #FEF2F2;
  --unpaid-border: #FECACA;
  --pending: #D97706;
  --pending-bg: #FFFBEB;
  --pending-border: #FDE68A;
}

* { box-sizing: border-box; margin: 0; padding: 0; }

body {
  background: var(--bg);
  padding: 20px;
  width: 480px;
  max-width: 100%;
  margin: 0 auto;
  color: var(--navy);
  font-family: 'Kantumruy Pro', 'Noto Sans Khmer', 'Khmer OS Siemreap', 'Leelawadee UI', sans-serif;
  line-height: 1.7;
  -webkit-font-smoothing: antialiased;
}

.paper {
  background: var(--white);
  border: 1px solid var(--border);
  border-radius: 16px;
  overflow: hidden;
}

.accent-bar {
  height: 6px;
  background: var(--blue);
}

.content {
  padding: 24px 24px 26px;
}

.mono {
  font-family: 'Battambang', 'JetBrains Mono', 'Noto Sans Khmer', sans-serif;
  font-variant-numeric: tabular-nums;
}

.ref-mono {
  font-family: 'JetBrains Mono', 'Kantumruy Pro', monospace;
  font-variant-numeric: tabular-nums;
}

.center { text-align: center; }

/* Section A: Header */
.header {
  text-align: center;
  padding-bottom: 18px;
  border-bottom: 1px solid var(--border);
}

.shop-name {
  font-family: 'Moul', 'Kantumruy Pro', 'Noto Sans Khmer', serif;
  font-size: 21px;
  font-weight: 400;
  color: var(--navy);
  line-height: 1.85;
}

.owner-line {
  font-size: 13.5px;
  color: var(--muted);
  margin-top: 2px;
  line-height: 1.7;
}

.receipt-heading {
  margin-top: 12px;
}

.receipt-title {
  font-size: 17px;
  font-weight: 700;
  color: var(--blue);
  line-height: 1.65;
}

.receipt-subtitle {
  font-size: 11px;
  font-weight: 600;
  color: var(--muted);
  letter-spacing: 0.08em;
  margin-top: 1px;
}

/* Section B: Room & Billing Month Card */
.info-banner {
  display: flex;
  justify-content: space-between;
  align-items: stretch;
  gap: 12px;
  margin-top: 18px;
  padding: 14px 18px;
  background: var(--blue-soft);
  border: 1px solid var(--blue-border);
  border-radius: 12px;
}

.info-banner .label {
  display: block;
  font-size: 12px;
  font-weight: 500;
  color: var(--muted);
  line-height: 1.5;
}

.info-banner .big-val {
  display: block;
  font-family: 'JetBrains Mono', 'Kantumruy Pro', sans-serif;
  font-size: 22px;
  font-weight: 700;
  color: var(--navy);
  line-height: 1.35;
  margin-top: 2px;
}

.align-right { text-align: right; }

/* Section C: Tenant Details */
.details {
  margin-top: 16px;
  padding: 4px 0;
}

.detail-row {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 14px;
  padding: 7px 2px;
  font-size: 14.5px;
  line-height: 1.7;
  border-bottom: 1px solid #F1F5F9;
}

.detail-row:last-child { border-bottom: none; }
.detail-row .k { color: var(--muted); font-weight: 400; flex-shrink: 0; }
.detail-row .v { color: var(--navy); font-weight: 600; text-align: right; word-break: break-word; }

/* Section D: Billing Breakdown */
.section-label {
  font-size: 14px;
  font-weight: 700;
  color: var(--navy);
  margin: 18px 0 10px;
  line-height: 1.6;
}

.items-card {
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 4px 16px;
  background: var(--white);
}

.charge-row {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  padding: 13px 0;
  border-bottom: 1px solid var(--border);
}

.charge-row:last-child { border-bottom: none; }

.charge-name {
  font-size: 15.5px;
  font-weight: 700;
  color: var(--navy);
  line-height: 1.6;
}

.charge-detail {
  font-size: 13px;
  color: var(--muted);
  margin-top: 2px;
  line-height: 1.6;
}

.charge-amount {
  font-size: 17px;
  font-weight: 700;
  white-space: nowrap;
  text-align: right;
  line-height: 1.6;
}

.amt-rent { color: var(--navy); }
.amt-water { color: var(--blue); }
.amt-elec { color: var(--pending); }

/* Section E: Payment Summary */
.summary-card {
  margin-top: 18px;
  padding: 16px 18px;
  background: var(--blue-soft);
  border: 1.5px solid var(--blue-border);
  border-left: 4px solid var(--blue);
  border-radius: 12px;
}

.sum-row {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 10px;
  font-size: 14px;
  line-height: 1.75;
  color: var(--navy);
  padding: 2px 0;
}

.sum-row .k { color: var(--muted); font-weight: 500; }
.sum-row .v { font-weight: 700; white-space: nowrap; text-align: right; }

.summary-divider {
  border: none;
  border-top: 1px dashed var(--blue-border);
  margin: 12px 0 10px;
}

.due-block {
  text-align: center;
}

.due-label {
  font-size: 14px;
  font-weight: 600;
  color: var(--navy);
  line-height: 1.6;
}

.due-value {
  font-size: 23px;
  font-weight: 700;
  color: var(--blue);
  line-height: 1.45;
  margin-top: 2px;
}

.due-value.PAID { color: var(--paid); }

/* Section F: Payment Status & Footer */
.status-section {
  margin-top: 20px;
  text-align: center;
}

.status-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 7px 20px;
  border-radius: 999px;
  font-size: 14.5px;
  font-weight: 700;
  line-height: 1.6;
  border: 1.5px solid transparent;
}

.status-badge.PAID {
  color: var(--paid);
  background: var(--paid-bg);
  border-color: var(--paid-border);
}

.status-badge.UNPAID {
  color: var(--unpaid);
  background: var(--unpaid-bg);
  border-color: var(--unpaid-border);
}

.status-badge.PENDING {
  color: var(--pending);
  background: var(--pending-bg);
  border-color: var(--pending-border);
}

.barcode-wrap {
  margin-top: 18px;
  padding-top: 16px;
  border-top: 1px dashed var(--border);
}

.barcode {
  display: flex;
  justify-content: center;
  align-items: stretch;
  height: 30px;
}

.barcode i {
  display: block;
  background: var(--navy);
  border-radius: 1px;
}

.receipt-ref {
  font-size: 12px;
  color: var(--muted);
  margin-top: 6px;
  letter-spacing: 0.03em;
}

.footer-note {
  font-size: 12.5px;
  color: var(--muted);
  margin-top: 10px;
  line-height: 1.7;
}

@media print {
  body { background: var(--white); padding: 0; width: 100%; }
  .paper { border: none; border-radius: 0; }
}
"""


def _usd(v: float) -> str:
    return f"${v:,.2f}"


def _khr(v: int) -> str:
    return f"{v:,} ៛"


def _barcode(text: str) -> str:
    """Decorative only; not scannable."""
    bars = []
    for i, ch in enumerate((text * 2)[:58]):
        width = 2 if (ord(ch) + i) % 3 == 0 else 4 if (ord(ch) + i) % 5 == 0 else 1
        bars.append(f'<i style="width:{width}px;margin-right:{2 + i % 2}px"></i>')
    return "".join(bars)


def _detail_row(label: str, value: str, mono: bool = False) -> str:
    cls = "v mono" if mono else "v"
    return f'<div class="detail-row"><span class="k">{label}</span><span class="{cls}">{value}</span></div>'


def _charge_row(name: str, detail: str, amount: str, amt_cls: str) -> str:
    return (
        '<div class="charge-row">'
        f'<div><div class="charge-name">{name}</div><div class="charge-detail">{detail}</div></div>'
        f'<div class="charge-amount mono {amt_cls}">{amount}</div>'
        '</div>'
    )


def _sum_row(label: str, value: str) -> str:
    return f'<div class="sum-row"><span class="k">{label}</span><span class="v mono">{value}</span></div>'


def _status_meta(raw_status: str) -> tuple[str, str]:
    status = str(raw_status or "").strip().upper()
    if status == "PAID":
        return "PAID", "🟢 បានបង់ (PAID)"
    if status == "PENDING":
        return "PENDING", "🟠 កំពុងរង់ចាំ (PENDING)"
    return "UNPAID", "🔴 មិនទាន់បង់ (UNPAID)"


def build_receipt_html(inv: dict[str, Any]) -> str:
    status_cls, status_label = _status_meta(inv.get("status", "UNPAID"))
    due_usd = max(0.0, round(inv["total_usd"] - inv["paid_usd"], 2))
    due_khr = max(0, inv["total_khr"] - inv["paid_khr"])
    esc = {k: html.escape(str(v)) for k, v in inv.items()}

    details_html = (
        _detail_row("អ្នកជួល", esc["tenant_name"])
        + _detail_row("ទូរស័ព្ទ", esc["tenant_phone"], mono=True)
        + _detail_row("ថ្ងៃចេញវិក្កយបត្រ", esc["issue_date"], mono=True)
    )
    if status_cls == "PAID" and inv.get("paid_at"):
        details_html += _detail_row("ថ្ងៃបង់ប្រាក់", esc["paid_at"], mono=True)

    items_html = (
        _charge_row("ថ្លៃបន្ទប់", "ប្រចាំខែ", _usd(inv["rent_usd"]), "amt-rent")
        + _charge_row(
            "ថ្លៃទឹក",
            f"{_khr(inv['water_rate_khr'])} × {inv['occupants']} នាក់",
            _khr(inv["water_total_khr"]),
            "amt-water",
        )
        + _charge_row(
            "ថ្លៃភ្លើង",
            f"{inv['prev_meter']} → {inv['curr_meter']} = {inv['elec_kwh']} kWh × {_khr(inv['elec_rate_khr'])}",
            _khr(inv["elec_total_khr"]),
            "amt-elec",
        )
    )

    due_combined = f"{_usd(due_usd)} + {_khr(due_khr)}"
    return f"""<!DOCTYPE html>
<html lang="km">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0"><style>{CSS}</style></head>
<body>
  <div class="paper">
    <div class="accent-bar"></div>
    <div class="content">
      <div class="header">
        <h1 class="shop-name">{SHOP_NAME}</h1>
        <div class="owner-line">{OWNER_INFO} | ទូរស័ព្ទ៖ <span class="mono">{SHOP_PHONE}</span></div>
        <div class="receipt-heading">
          <div class="receipt-title">បង្កាន់ដៃបង់ប្រាក់</div>
          <div class="receipt-subtitle">PAYMENT RECEIPT</div>
        </div>
      </div>

      <div class="info-banner">
        <div>
          <span class="label">បន្ទប់ / ROOM</span>
          <span class="big-val">{esc['room_no']}</span>
        </div>
        <div class="align-right">
          <span class="label">ខែសម្រាប់បង់ / BILLING MONTH</span>
          <span class="big-val">{esc['billing_month']}</span>
        </div>
      </div>

      <div class="details">
        {details_html}
      </div>

      <div class="section-label">បញ្ជីលម្អិតថ្លៃសេវា</div>
      <div class="items-card">
        {items_html}
      </div>

      <div class="summary-card">
        {_sum_row("សរុបទឹកប្រាក់ (USD)", _usd(inv['total_usd']))}
        {_sum_row("សរុបរៀល (ទឹក + ភ្លើង)", _khr(inv['total_khr']))}
        {_sum_row("បានបង់", f"{_usd(inv['paid_usd'])} + {_khr(inv['paid_khr'])}")}
        <hr class="summary-divider">
        <div class="due-block">
          <div class="due-label">នៅសល់ត្រូវបង់</div>
          <div class="due-value mono {status_cls}">{due_combined}</div>
        </div>
      </div>

      <div class="status-section">
        <span class="status-badge {status_cls}">{status_label}</span>
        <div class="barcode-wrap">
          <div class="barcode">{_barcode(inv['receipt_no'])}</div>
          <div class="receipt-ref ref-mono">{esc['receipt_no']}</div>
          <div class="footer-note">{FOOTER_NOTE}</div>
        </div>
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

    async def render_png(self, invoice: dict[str, Any]) -> bytes:
        await self.start()
        page = await self._browser.new_page(viewport={"width": 480, "height": 900},
                                            device_scale_factor=2)
        try:
            await page.set_content(build_receipt_html(invoice), wait_until="networkidle")
            await page.evaluate("document.fonts.ready.then(() => true)")
            return await page.locator("body").screenshot(type="png")
        finally:
            await page.close()
