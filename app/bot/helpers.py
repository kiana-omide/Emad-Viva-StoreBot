from __future__ import annotations

import logging

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from app.context import AppContext
from app.database import repositories as repo

log = logging.getLogger(__name__)

DEFAULT_WELCOME = (
    "✨ <b>به VIVA خوش آمدید</b> ✨\n\n"
    "فروشگاه رسمی اشتراک VPN — سریع، پایدار و با تحویل خودکار.\n"
    "از منوی زیر یکی از گزینه‌ها را انتخاب کنید 👇"
)
DEFAULT_RULES = (
    "📜 <b>قوانین استفاده</b>\n\n"
    "۱. اشتراک فقط برای استفاده‌ی شخصی است و فروش مجدد آن مجاز نیست.\n"
    "۲. اشتراک پس از تحویل قابل استرداد نیست، مگر اینکه خطا از سمت فروشگاه باشد.\n"
    "۳. لینک اشتراک را در اختیار دیگران قرار ندهید.\n"
    "۴. در صورت بروز مشکل، از بخش پشتیبانی کمک بگیرید."
)


async def get_links(ctx: AppContext) -> dict[str, str]:
    async with ctx.session_factory() as session:
        s = await repo.get_settings(session)
    return {
        "channel": s.get("channel_url") or ctx.settings.public_channel_url,
        "support": s.get("support_url") or ctx.settings.support_url,
        "welcome": s.get("welcome_message") or DEFAULT_WELCOME,
        "description": s.get("store_description") or "",
        "rules": s.get("rules_text") or DEFAULT_RULES,
    }


async def show(event: CallbackQuery | Message, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
    """Edit the callback's message when possible, otherwise send a new one."""
    if isinstance(event, CallbackQuery):
        try:
            await event.message.edit_text(text, reply_markup=markup, parse_mode="HTML", disable_web_page_preview=True)
        except TelegramBadRequest as exc:
            if "message is not modified" not in str(exc):
                await event.message.answer(text, reply_markup=markup, parse_mode="HTML", disable_web_page_preview=True)
        await event.answer()
    else:
        await event.answer(text, reply_markup=markup, parse_mode="HTML", disable_web_page_preview=True)
