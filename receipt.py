"""Thermal-style receipt PNG rendered with headless Chromium."""
import asyncio
import html
from typing import Any

from playwright.async_api import Browser, Playwright, async_playwright

SHOP_NAME = "ផ្ទះជួលម៉ាក់លីហេង"
OWNER_INFO = "ម្ចាស់ផ្ទះ៖ វ៉ាងគីមហ៊័រ"
SHOP_PHONE = "066 399 934"
FOOTER_NOTE = "សូមអរគុណសម្រាប់ការស្នាក់នៅ និងការបង់ប្រាក់ទាន់ពេលវេលា!"

CSS = """
@import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@500;700&family=Noto+Sans+Khmer:wght@400;600;700&display=swap');
* { box-sizing: border-box; margin: 0; padding: 0; }
body { background:#e9edf2; padding:18px; width:440px; color:#1a1a1a;
       font-family:'Noto Sans Khmer','Khmer OS Siemreap','Khmer UI','Leelawadee UI',sans-serif; }
.paper { background:#fff; padding:24px 22px; border-top:6px solid #1e293b;
         box-shadow:0 8px 24px rgba(15,23,42,.12); position:relative; }
.paper::after { content:''; position:absolute; left:0; right:0; bottom:-10px; height:10px; background-size:16px 10px;
  background-image:linear-gradient(135deg,#fff 50%,transparent 50%),linear-gradient(225deg,#fff 50%,transparent 50%); }
.mono { font-family:'JetBrains Mono','Noto Sans Khmer',monospace; font-variant-numeric:tabular-nums; }
.center { text-align:center; }
h1 { font-size:21px; color:#0f172a; }
.sub, .footer { font-size:12px; color:#475569; margin-top:4px; }
.title { display:inline-block; margin-top:12px; padding:4px 16px; font-size:14px; font-weight:700;
         border-top:1.5px solid #0f172a; border-bottom:1.5px solid #0f172a; }
.row { display:flex; justify-content:space-between; gap:10px; font-size:13px; line-height:1.9; }
.banner { display:flex; justify-content:space-between; margin:14px 0 8px; padding:8px 12px;
          background:#f8fafc; border:1px solid #cbd5e1; border-radius:6px; }
.banner b { display:block; font-size:19px; }
.small { font-size:11px; color:#64748b; }
hr { border:none; border-top:1.5px dashed #94a3b8; margin:12px 0; }
.item { padding:6px 0; }
.item .row { font-size:14px; font-weight:700; }
.total { font-size:15px; font-weight:700; }
.stamp { display:inline-block; margin:14px 0 10px; padding:5px 18px; border:2px solid;
         border-radius:4px; font-size:13.5px; font-weight:700; }
.UNPAID { color:#b91c1c; } .PAID { color:#15803d; }
.barcode { display:flex; justify-content:center; height:30px; }
.barcode i { background:#1e293b; }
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


def _row(label: str, value: str, cls: str = "") -> str:
    return f'<div class="row {cls}"><span>{label}</span><span class="mono">{value}</span></div>'


def _item(name: str, desc: str, amount: str) -> str:
    return f'<div class="item">{_row(name, amount)}<div class="small">{desc}</div></div>'


def build_receipt_html(inv: dict[str, Any]) -> str:
    paid = inv["status"] == "PAID"
    due_usd = max(0.0, round(inv["total_usd"] - inv["paid_usd"], 2))
    due_khr = max(0, inv["total_khr"] - inv["paid_khr"])
    esc = {k: html.escape(str(v)) for k, v in inv.items()}
    meta = (_row("អ្នកជួល", esc["tenant_name"]) + _row("ទូរស័ព្ទ", esc["tenant_phone"])
            + _row("ថ្ងៃចេញវិក្កយបត្រ", esc["issue_date"]))
    if paid and inv.get("paid_at"):
        meta += _row("ថ្ងៃបង់ប្រាក់", esc["paid_at"])
    items = (
        _item("ថ្លៃបន្ទប់", "ប្រចាំខែ", _usd(inv["rent_usd"]))
        + _item("ថ្លៃទឹក", f"{_khr(inv['water_rate_khr'])} × {inv['occupants']} នាក់",
                _khr(inv["water_total_khr"]))
        + _item("ថ្លៃភ្លើង", f"{inv['prev_meter']} → {inv['curr_meter']} = {inv['elec_kwh']} kWh"
                f" × {_khr(inv['elec_rate_khr'])}", _khr(inv["elec_total_khr"]))
    )
    status = "បានបង់រួច (PAID)" if paid else "មិនទាន់បង់ (UNPAID)"
    cls = "PAID" if paid else "UNPAID"
    return f"""<!DOCTYPE html><html lang="km"><head><meta charset="UTF-8"><style>{CSS}</style></head>
<body><div class="paper">
<div class="center"><h1>{SHOP_NAME}</h1><div class="sub">{OWNER_INFO} | ទូរស័ព្ទ៖ {SHOP_PHONE}</div>
<div class="title">វិក្កយបត្រប្រចាំខែ</div></div>
<div class="banner"><div><span class="small">បន្ទប់ / ROOM</span><b>{esc['room_no']}</b></div>
<div style="text-align:right"><span class="small">សម្រាប់ខែ / MONTH</span><b>{esc['billing_month']}</b></div></div>
{meta}<hr>{items}<hr>
{_row("សរុបដុល្លារ (USD)", _usd(inv['total_usd']), "total")}
{_row("សរុបរៀល (ទឹក+ភ្លើង)", _khr(inv['total_khr']), "total")}
{_row("បានបង់", f"{_usd(inv['paid_usd'])} + {_khr(inv['paid_khr'])}")}
{_row("នៅខ្វះ", f"{_usd(due_usd)} + {_khr(due_khr)}", f"total {cls}")}
<div class="center"><span class="stamp {cls}">ស្ថានភាព៖ {status}</span></div>
<div class="barcode">{_barcode(inv['receipt_no'])}</div>
<div class="center small mono">{esc['receipt_no']}</div>
<div class="center footer">{FOOTER_NOTE}</div>
</div></body></html>"""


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
        page = await self._browser.new_page(viewport={"width": 440, "height": 600},
                                            device_scale_factor=2)
        try:
            await page.set_content(build_receipt_html(invoice), wait_until="networkidle")
            await page.evaluate("document.fonts.ready.then(() => true)")
            return await page.locator("body").screenshot(type="png")
        finally:
            await page.close()
