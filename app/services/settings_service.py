"""Typed access to admin-editable settings stored in the database (no source edits needed)."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.database import repositories as repo

DEFAULTS: dict[str, str] = {
    "welcome_enabled": "1",
    "welcome_message": "",           # empty -> built-in default text
    "welcome_image": "",             # Telegram file_id
    "support_url": "",               # empty -> env SUPPORT_URL -> @Viva_VPN_ir
    "channel_url": "",               # empty -> env PUBLIC_CHANNEL_URL
    "required_membership_enabled": "0",   # off until the admin verified channel access
    "required_channel_id": "",
    "required_channel_username": "",
    "required_channel_url": "",
    "membership_last_checked_at": "",
    "referral_enabled": "1",
    "referral_commission_percent": "10",
    "default_referral_commission_percent": "10",
    "stars_to_toman_rate": "",       # Toman per 1 Star; empty = not configured (never guessed)
    "referral_terms": "",
    "trial_enabled": "0",
    "trial_traffic_gb": "1",
    "trial_days": "1",
    "trial_group_ids": "",
    "tutorial_text": "",
    "card_number": "",
    "card_holder": "",
    "topup_min_toman": "50000",
    "topup_max_toman": "5000000",
    "sales_enabled": "0",
    "maintenance": "0",
}
DEFAULT_SUPPORT = "@Viva_VPN_ir"


async def get(session: AsyncSession, key: str) -> str:
    v = await repo.get_setting(session, key, None)
    return DEFAULTS.get(key, "") if v is None else v


async def get_bool(session: AsyncSession, key: str) -> bool:
    return (await get(session, key)) == "1"


async def get_int(session: AsyncSession, key: str, default: int = 0) -> int:
    try:
        return int((await get(session, key)).strip())
    except ValueError:
        return default


async def set_(session: AsyncSession, key: str, value: str) -> None:
    await repo.set_setting(session, key, value)


def tg_url(value: str) -> str:
    """Accepts '@name', 'name', 't.me/name' or a full URL and returns a clickable https URL."""
    v = (value or "").strip()
    if not v:
        return ""
    if v.startswith(("http://", "https://")):
        return v
    if v.startswith("t.me/"):
        return "https://" + v
    return "https://t.me/" + v.lstrip("@")


def display_handle(value: str) -> str:
    v = (value or "").strip()
    if v.startswith(("http://", "https://", "t.me/")):
        tail = v.rstrip("/").rsplit("/", 1)[-1]
        return "@" + tail if tail and "+" not in tail else v
    return v if v.startswith("@") else "@" + v
