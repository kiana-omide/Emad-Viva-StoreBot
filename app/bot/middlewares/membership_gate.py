"""One centralized gate: ban check + mandatory channel membership for every customer update."""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from app.utils.security import is_admin

log = logging.getLogger(__name__)
ALLOWED_CALLBACKS = {"mem:check"}


class MembershipGate(BaseMiddleware):
    async def __call__(self, handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]], event: TelegramObject, data: dict[str, Any]) -> Any:
        user, ctx = data.get("event_from_user"), data.get("ctx")
        if user is None or ctx is None or is_admin(user.id, ctx.settings.admin_ids):
            return await handler(event, data)            # administrators keep management access
        if isinstance(event, Message):
            if event.successful_payment:
                return await handler(event, data)         # never block a completed payment
            text = event.text or ""
            if text == "/start" or text.startswith("/start ") or text.startswith("/start@"):
                return await handler(event, data)         # /start performs its own gating
        elif isinstance(event, CallbackQuery) and event.data in ALLOWED_CALLBACKS:
            return await handler(event, data)

        from app.database import repositories as repo
        async with ctx.session_factory() as s:
            c = await repo.get_customer(s, user.id)
        if c is not None and c.is_banned:
            msg = "⛔ دسترسی حساب شما محدود شده است. برای پیگیری با پشتیبانی تماس بگیرید."
            if isinstance(event, CallbackQuery):
                await event.answer(msg, show_alert=True)
            elif isinstance(event, Message):
                await event.answer(msg)
            return None

        res = await ctx.membership.check(user.id)          # cached only for positive results (60s)
        if res.allowed:
            return await handler(event, data)
        from app.bot.handlers.membership import send_membership_screen
        await send_membership_screen(event, ctx, error=res.status in ("error", "misconfigured"))
        if isinstance(event, CallbackQuery):
            await event.answer()
        return None   # fail closed
