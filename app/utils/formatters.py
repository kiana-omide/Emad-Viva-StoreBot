from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

TEHRAN = ZoneInfo("Asia/Tehran")

STATUS_LABELS = {
    "pending": "⏳ در انتظار پرداخت",
    "paid": "✅ پرداخت تأیید شد",
    "processing": "⚙️ در حال تحویل",
    "delivered": "🎉 تحویل شد",
    "delivery_failed": "⚠️ خطا در تحویل (در حال پیگیری)",
    "cancelled": "🚫 لغو شد",
    "refunded": "↩️ بازپرداخت شد",
}


def fmt_traffic(gb: float) -> str:
    return "نامحدود" if not gb else f"{gb:g} GB"


def fmt_duration(days: int) -> str:
    return "نامحدود" if not days else f"{days} روز"


def fmt_price(stars: int) -> str:
    return f"{stars:,} Stars"


def aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def fmt_dt(dt: datetime | None) -> str:
    dt = aware(dt)
    return "—" if dt is None else dt.astimezone(TEHRAN).strftime("%Y-%m-%d %H:%M")


def status_label(status: str) -> str:
    return STATUS_LABELS.get(status, status)


def esc(text: object) -> str:
    """Escape for Telegram HTML parse mode."""
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
