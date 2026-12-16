"""Simple per-user sliding-window rate limit for customer interactions."""
from __future__ import annotations

import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from app.utils.security import is_admin


class ThrottleMiddleware(BaseMiddleware):
    def __init__(self, admin_ids: tuple[int, ...], limit: int = 8, window: float = 5.0):
        self._admins, self._limit, self._window = admin_ids, limit, window
        self._hits: dict[int, deque[float]] = defaultdict(deque)
        self._warned: dict[int, float] = {}

    def allow(self, user_id: int, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        q = self._hits[user_id]
        while q and now - q[0] > self._window:
            q.popleft()
        if len(q) >= self._limit:
            return False
        q.append(now)
        return True

    async def __call__(self, handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]], event: TelegramObject, data: dict[str, Any]) -> Any:
        if isinstance(event, Message) and event.successful_payment:
            return await handler(event, data)  # never throttle payment confirmations
        user = data.get("event_from_user")
        if user is None or is_admin(user.id, self._admins) or self.allow(user.id):
            return await handler(event, data)
        if isinstance(event, CallbackQuery):
            await event.answer("⏳ لطفاً کمی آهسته‌تر.", show_alert=False)
        elif isinstance(event, Message):
            now = time.monotonic()
            last = self._warned.get(user.id)
            if last is None or now - last > 10:
                self._warned[user.id] = now
                await event.answer("⏳ درخواست‌های شما زیاد است؛ چند ثانیه صبر کنید.")
        return None
