from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton as B, InlineKeyboardMarkup as M, Message, ReplyKeyboardRemove

from app.context import AppContext
from app.database import repositories as repo
from app.services import referral_service as refs
from app.services import settings_service as cfg
from app.utils.validators import is_http_url

log = logging.getLogger(__name__)
router = Router(name="membership")

NOT_MEMBER = (
    "🔒 <b>عضویت در کانال رسمی VIVA</b>\n\nبرای استفاده از امکانات ربات، ابتدا باید عضو کانال رسمی ما شوید.\n\n"
    "📢 کانال رسمی:\n{handle}\n\nپس از عضویت، روی دکمه زیر بزنید تا عضویت شما بررسی شود."
)
STILL_NOT = "❌ هنوز عضویت شما در کانال تأیید نشده است.\n\nلطفا ابتدا عضو کانال شوید و دوباره دکمه بررسی عضویت را بزنید."
UNAVAILABLE = "⚠️ بررسی عضویت موقتاً امکان‌پذیر نیست. چند لحظه بعد دوباره «بررسی عضویت» را بزنید."


async def _channel(ctx: AppContext) -> tuple[str, str]:
    ref, c = await ctx.membership.chat_ref()
    url = c["url"]
    handle = ref if isinstance(ref, str) else (cfg.display_handle(url) if url else "")
    return handle, url


async def send_membership_screen(event: Message | CallbackQuery, ctx: AppContext, *, error: bool = False) -> None:
    handle, url = await _channel(ctx)
    text = NOT_MEMBER.format(handle=handle or "—")
    if error:
        text += "\n\n" + UNAVAILABLE
    rows = []
    if is_http_url(url):
        rows.append([B(text="📢 عضویت در کانال", url=url)])
    rows.append([B(text="✅ عضو شدم | بررسی عضویت", callback_data="mem:check")])
    msg = event.message if isinstance(event, CallbackQuery) else event
    # Remove the customer reply keyboard when access is lost (then delete the helper message).
    try:
        tmp = await msg.answer("🔒", reply_markup=ReplyKeyboardRemove())
        await tmp.delete()
    except Exception:
        pass
    await msg.answer(text, reply_markup=M(inline_keyboard=rows), parse_mode="HTML", disable_web_page_preview=True)


@router.callback_query(F.data == "mem:check")
async def check_membership(cb: CallbackQuery, ctx: AppContext, bot: Bot) -> None:
    res = await ctx.membership.check(cb.from_user.id, fresh=True)   # never trust a cached result here
    if res.status in ("error", "misconfigured"):
        return await cb.answer(UNAVAILABLE, show_alert=True)
    if not res.allowed:
        return await cb.answer(STILL_NOT, show_alert=True)
    async with ctx.session_factory() as s, s.begin():
        c = await repo.get_customer(s, cb.from_user.id)
        if c is None:
            c, _ = await refs.get_or_create_customer(s, cb.from_user.id, cb.from_user.username, cb.from_user.first_name)
        await ctx.membership.mark_verified(s, cb.from_user.id)
        await refs.attribute_pending(s, c)          # pending referral completes only now
    await cb.answer("✅ عضویت تأیید شد")
    try:
        await cb.message.delete()
    except Exception:
        pass
    from app.bot.handlers.menu import send_welcome
    await send_welcome(bot, cb.from_user.id, ctx)
