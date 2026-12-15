"""Blocks every handler of the admin routers for non-administrators."""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, TelegramObject

from app.utils.security import is_admin

log = logging.getLogger(__name__)


class AdminGuard(BaseMiddleware):
    def __init__(self, admin_ids: tuple[int, ...] | None = None):
        self._admin_ids = admin_ids

    async def __call__(self, handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]], event: TelegramObject, data: dict[str, Any]) -> Any:
        user = data.get("event_from_user") or getattr(event, "from_user", None)
        uid = getattr(user, "id", None)
        ids = self._admin_ids if self._admin_ids is not None else data["ctx"].settings.admin_ids
        if is_admin(uid, ids):
            return await handler(event, data)
        log.warning("blocked non-admin access user=%s", uid)
        if isinstance(event, CallbackQuery):
            await event.answer("⛔ شما دسترسی مدیریتی ندارید.", show_alert=True)
        return None  # silently ignore messages
