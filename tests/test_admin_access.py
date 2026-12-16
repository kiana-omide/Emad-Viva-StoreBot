from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.types import CallbackQuery, Message, User

from app.bot.handlers import admin as admin_handlers
from app.bot.handlers import plans as plan_handlers
from app.bot.middlewares.admin_guard import AdminGuard
from app.bot.middlewares.throttle import ThrottleMiddleware
from app.utils.security import is_admin


def _cb(uid):
    cb = MagicMock(spec=CallbackQuery)
    cb.from_user = User(id=uid, is_bot=False, first_name="x")
    cb.answer = AsyncMock()
    return cb


async def test_guard_allows_every_configured_admin():
    guard, handler = AdminGuard((1001, 1002)), AsyncMock(return_value="ok")
    for uid in (1001, 1002):
        assert await guard(handler, _cb(uid), {"event_from_user": User(id=uid, is_bot=False, first_name="x")}) == "ok"
    assert handler.await_count == 2


async def test_guard_blocks_non_admin_callback_with_alert():
    guard, handler, cb = AdminGuard((1001,)), AsyncMock(), _cb(5)
    assert await guard(handler, cb, {"event_from_user": cb.from_user}) is None
    handler.assert_not_awaited()
    cb.answer.assert_awaited_once()
    assert cb.answer.await_args.kwargs.get("show_alert") is True


async def test_guard_silently_ignores_non_admin_messages():
    guard, handler = AdminGuard((1001,)), AsyncMock()
    msg = MagicMock(spec=Message)
    msg.from_user = User(id=5, is_bot=False, first_name="x")
    assert await guard(handler, msg, {"event_from_user": msg.from_user}) is None
    handler.assert_not_awaited()


async def test_guard_without_user_is_denied():
    handler = AsyncMock()
    assert await AdminGuard((1001,))(handler, MagicMock(spec=Message, from_user=None), {}) is None
    handler.assert_not_awaited()


def test_is_admin_helper():
    assert is_admin(1, (1, 2)) and not is_admin(3, (1, 2)) and not is_admin(None, (1,))


@pytest.mark.parametrize("router", [admin_handlers.router, plan_handlers.router, __import__("app.bot.handlers.admin_ext", fromlist=["router"]).router,
                                    __import__("app.bot.handlers.wallet", fromlist=["admin_router"]).admin_router])
def test_admin_routers_have_guard_on_messages_and_callbacks(router):
    observers = [router.callback_query] if router.name == "wallet_admin" else [router.message, router.callback_query]
    for observer in observers:
        assert any(isinstance(m, AdminGuard) for m in observer.middleware._middlewares)


def test_customer_keyboard_never_contains_admin_buttons():
    from app.bot.keyboards import reply as rk
    texts = {b.text for row in rk.customer_keyboard().keyboard for b in row}
    assert texts == rk.CUSTOMER_LABELS
    assert (texts & rk.ADMIN_LABELS) == {rk.CONNECTION}   # the only shared label; admins get the panel test for it
    assert "adm:menu" not in str(__import__("app.bot.keyboards.main", fromlist=["x"]).main_menu(False))


def test_throttle_limits_bursts():
    t = ThrottleMiddleware((1,), limit=3, window=5)
    assert [t.allow(9, now=0.0) for _ in range(4)] == [True, True, True, False]
    assert t.allow(9, now=6.0)  # window expired
