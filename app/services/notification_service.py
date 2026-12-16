"""All outgoing Telegram messages triggered by background logic."""
from __future__ import annotations

import asyncio
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.utils.formatters import esc, fmt_dt, fmt_traffic
from app.utils.validators import is_http_url

log = logging.getLogger(__name__)
GB = 1024 ** 3


async def safe_call(coro_factory, retries: int = 3):
    """Run a Telegram call, honoring flood-control (RetryAfter)."""
    for attempt in range(1, retries + 1):
        try:
            return await coro_factory()
        except TelegramRetryAfter as exc:
            if attempt == retries:
                raise
            await asyncio.sleep(min(exc.retry_after + 1, 30))


class Notifier:
    def __init__(self, bot: Bot, admin_ids: tuple[int, ...]):
        self._bot = bot
        self._admins = admin_ids

    async def notify_admins(self, text: str) -> None:
        for aid in self._admins:
            try:
                await safe_call(lambda aid=aid: self._bot.send_message(aid, text, parse_mode="HTML"))
            except TelegramAPIError as exc:
                log.warning("could not notify admin %s: %s", aid, type(exc).__name__)

    async def notify_admins_delivery_failed(self, public_id: str, error: str, attempts: int, exhausted: bool) -> None:
        head = "🚨 <b>توقف تلاش‌های خودکار تحویل</b>" if exhausted else "⚠️ <b>خطا در تحویل سفارش پرداخت‌شده</b>"
        await self.notify_admins(
            f"{head}\nسفارش: <code>{esc(public_id)}</code>\nتلاش: {attempts}\nخطا: <code>{esc(error[:300])}</code>\n"
            "سفارش حفظ شده و به‌صورت خودکار دوباره تلاش می‌شود. از /admin ← مدیریت سفارش‌ها می‌توانید دستی تکرار کنید."
        )

    async def send_delay_notice(self, user_id: int, public_id: str) -> None:
        try:
            await safe_call(
                lambda: self._bot.send_message(
                    user_id,
                    "✅ پرداخت شما تأیید شد.\n⏳ ساخت اشتراک کمی طول کشیده است؛ سفارش شما محفوظ است و "
                    f"به‌صورت خودکار تحویل داده می‌شود.\nشناسه سفارش: <code>{esc(public_id)}</code>",
                    parse_mode="HTML",
                )
            )
        except TelegramAPIError:
            pass

    async def send_subscription(self, user_id: int, url: str, info: dict, sub_id: int) -> bool:
        traffic = info.get("traffic") or 0
        text = (
            "🎉 <b>اشتراک VIVA شما آماده شد!</b>\n\n"
            f"📦 پلن: {esc(info.get('plan', ''))}\n"
            f"👤 نام کاربری: <code>{esc(info['username'])}</code>\n"
            f"📊 حجم: {fmt_traffic(round(traffic / GB, 2)) if traffic else 'نامحدود'}\n"
            f"⏰ انقضا: {fmt_dt(info.get('expires')) if info.get('expires') else 'نامحدود'}\n\n"
            f"🔗 لینک اشتراک (برای کپی روی آن بزنید):\n<code>{esc(url)}</code>"
        )
        rows = []
        if is_http_url(url):
            rows.append([InlineKeyboardButton(text="🔗 باز کردن لینک اشتراک", url=url)])
        markup = InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
        try:
            await safe_call(lambda: self._bot.send_message(user_id, text, parse_mode="HTML", reply_markup=markup))
            return True
        except TelegramForbiddenError:
            log.warning("customer blocked the bot; subscription kept in database user=%s", user_id)
            return False
        except TelegramAPIError as exc:
            log.warning("sending subscription failed: %s", type(exc).__name__)
            return False

    async def send_referral_reward(self, user_id: int, purchase: int, reward: int, balance: int) -> None:
        text = (
            "💰 <b>پاداش دعوت دوستان</b>\n\n🎉 یکی از دوستان شما با لینک دعوتتان سرویس خریداری کرد!\n\n"
            f"💸 مبلغ خرید: {purchase:,} تومان\n🎁 پاداش شما: {reward:,} تومان\n"
            f"💰 موجودی جدید کیف پول: {balance:,} تومان\n\nمتشکریم که VIVA را به دوستانتان معرفی می‌کنید! 💛"
        )
        try:
            await safe_call(lambda: self._bot.send_message(user_id, text, parse_mode="HTML"))
        except TelegramAPIError:
            pass
