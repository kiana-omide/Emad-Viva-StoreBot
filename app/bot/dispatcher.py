from __future__ import annotations

from aiogram import Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from app.bot.handlers import admin, customers, payments, plans, start, subscriptions, support
from app.bot.middlewares.throttle import ThrottleMiddleware
from app.context import AppContext


def build_dispatcher(ctx: AppContext) -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    dp["ctx"] = ctx
    throttle = ThrottleMiddleware(ctx.settings.admin_ids)
    dp.message.outer_middleware(throttle)
    dp.callback_query.outer_middleware(throttle)
    # admin routers first so their FSM states take precedence
    dp.include_routers(admin.router, plans.router, payments.router, start.router, customers.router, subscriptions.router, support.router)
    return dp
