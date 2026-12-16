"""Mandatory channel membership via the official Bot API getChatMember. Fails CLOSED."""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database import repositories as repo
from app.services import settings_service as cfg

log = logging.getLogger(__name__)
ACTIVE = {"creator", "administrator", "member"}


@dataclass
class MembershipResult:
    status: str  # member | not_member | error | disabled | misconfigured
    detail: str = ""

    @property
    def allowed(self) -> bool:
        return self.status in ("member", "disabled")


def is_active_member(member) -> bool:
    st = getattr(member, "status", None)
    if st in ACTIVE:
        return True
    return st == "restricted" and bool(getattr(member, "is_member", False))


def chat_ref_from(channel_id: str, username: str, url: str) -> str | None:
    """Numeric id wins; else @username; else derived from a public t.me URL."""
    if channel_id.strip():
        v = channel_id.strip()
        return int(v) if re.fullmatch(r"-?\d+", v) else (v if v.startswith("@") else "@" + v)
    if username.strip():
        return "@" + username.strip().lstrip("@")
    m = re.match(r"^https?://t\.me/([A-Za-z0-9_]{4,})/?$", url.strip())
    return "@" + m.group(1) if m else None


class MembershipService:
    def __init__(self, bot: Bot, session_factory: async_sessionmaker[AsyncSession], default_channel_url: str,
                 cache_ttl: float = 60.0):
        self._bot, self._sf, self._default_url, self._ttl = bot, session_factory, default_channel_url, cache_ttl
        self._cache: dict[int, float] = {}          # only positive results are cached
        self._last_admin_alert: float | None = None
        self.alert_cb = None                         # async callable(text) set by main

    async def config(self, session: AsyncSession) -> dict:
        return {
            "enabled": await cfg.get_bool(session, "required_membership_enabled"),
            "channel_id": await cfg.get(session, "required_channel_id"),
            "username": await cfg.get(session, "required_channel_username"),
            "url": (await cfg.get(session, "required_channel_url")) or (await cfg.get(session, "channel_url")) or self._default_url,
        }

    async def chat_ref(self) -> tuple[int | str | None, dict]:
        async with self._sf() as s:
            c = await self.config(s)
        return chat_ref_from(c["channel_id"], c["username"], c["url"]), c

    async def check(self, user_id: int, *, fresh: bool = False) -> MembershipResult:
        ref, c = await self.chat_ref()
        if not c["enabled"]:
            return MembershipResult("disabled")
        if ref is None:
            await self._alert("عضویت اجباری فعال است اما کانال معتبر تنظیم نشده. کاربران مسدود می‌مانند.")
            return MembershipResult("misconfigured", "no channel")
        now = time.monotonic()
        cached_at = self._cache.get(user_id)
        if not fresh and cached_at is not None and now - cached_at < self._ttl:
            return MembershipResult("member")
        try:
            member = await self._bot.get_chat_member(chat_id=ref, user_id=user_id)
        except TelegramAPIError as exc:
            # NEVER fail open: an API error blocks the customer and alerts the admin.
            log.warning("getChatMember failed: %s", type(exc).__name__)
            await self._alert("⚠️ بررسی عضویت با خطا مواجه شد؛ مطمئن شوید ربات در کانال ادمین است. تا رفع مشکل کاربران عبور داده نمی‌شوند.")
            return MembershipResult("error", type(exc).__name__)
        async with self._sf() as s, s.begin():
            await cfg.set_(s, "membership_last_checked_at", repo.utcnow().isoformat())
        if is_active_member(member):
            self._cache[user_id] = now
            return MembershipResult("member")
        self._cache.pop(user_id, None)
        return MembershipResult("not_member")

    async def check_bot_access(self) -> tuple[bool, str]:
        """Admin tool: channel exists + bot is administrator there (required for getChatMember)."""
        ref, c = await self.chat_ref()
        if ref is None:
            return False, "کانال تنظیم نشده یا شناسه/نام کاربری نامعتبر است."
        try:
            chat = await self._bot.get_chat(ref)
            me = await self._bot.get_me()
            m = await self._bot.get_chat_member(chat_id=ref, user_id=me.id)
        except TelegramAPIError as exc:
            return False, f"تلگرام کانال را نپذیرفت ({type(exc).__name__}). ربات را ادمین کانال کنید و شناسه را بررسی کنید."
        if getattr(m, "status", None) not in ("administrator", "creator"):
            return False, "ربات در این کانال ادمین نیست؛ بدون ادمین بودن، تلگرام عضویت کاربران را برنمی‌گرداند."
        url = c["url"]
        if getattr(chat, "username", None) is None and not url.startswith("https://t.me/"):
            return False, "کانال خصوصی است؛ لینک دعوت معتبر (https://t.me/+...) را تنظیم کنید."
        return True, f"✅ کانال «{getattr(chat, 'title', '')}» معتبر است و ربات ادمین است."

    def forget(self, user_id: int) -> None:
        self._cache.pop(user_id, None)

    async def _alert(self, text: str) -> None:
        if self.alert_cb and (self._last_admin_alert is None or time.monotonic() - self._last_admin_alert > 600):
            self._last_admin_alert = time.monotonic()
            try:
                await self.alert_cb(text)
            except Exception:
                log.exception("admin alert failed")

    async def mark_verified(self, session: AsyncSession, user_id: int) -> None:
        c = await repo.get_customer(session, user_id)
        if c is not None:
            c.membership_verified = True
            c.membership_verified_at = repo.utcnow()
