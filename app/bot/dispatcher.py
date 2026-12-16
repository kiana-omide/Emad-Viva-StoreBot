from __future__ import annotations

from aiogram import Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from app.bot.handlers import admin, admin_ext, customers, membership, menu, payments, plans, referral, subscriptions, support, wallet
from app.bot.middlewares.membership_gate import MembershipGate
from app.bot.middlewares.throttle import ThrottleMiddleware
from app.context import AppContext


def build_dispatcher(ctx: AppContext) -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    dp["ctx"] = ctx
    throttle, gate = ThrottleMiddleware(ctx.settings.admin_ids), MembershipGate()
    for observer in (dp.message, dp.callback_query):
        observer.outer_middleware(throttle)
        observer.outer_middleware(gate)    # ban + mandatory membership, one central place (payments are exempt)
    # order matters: slash commands first, then reply-keyboard labels, then FSM-driven admin/customer flows
    dp.include_routers(menu.router, menu.buttons, admin.router, admin_ext.router, plans.router, wallet.admin_router, wallet.router,
                       membership.router, payments.router, referral.router, customers.router, subscriptions.router, support.router)
    return dp
