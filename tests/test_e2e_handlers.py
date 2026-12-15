"""Feeds real Telegram updates through the real dispatcher + handlers (Bot API mocked)."""
from datetime import datetime, timezone

import pytest
from aiogram import Dispatcher
from aiogram.methods import AnswerPreCheckoutQuery, SendInvoice, SendMessage
from aiogram.types import CallbackQuery, Chat, Message, PreCheckoutQuery, SuccessfulPayment, Update, User

from app.bot.dispatcher import build_dispatcher
from app.database import repositories as repo
from tests.conftest import ADMINS, CUSTOMER, make_plan, open_store

_dp_cache: dict = {}


@pytest.fixture
def dp(ctx):
    # routers can attach to one dispatcher only; build once per process, rebind ctx per test
    if "dp" not in _dp_cache:
        _dp_cache["dp"] = build_dispatcher(ctx)
    d = _dp_cache["dp"]
    d["ctx"] = ctx
    d.workflow_data["ctx"] = ctx
    return d


def _user(uid):
    return User(id=uid, is_bot=False, first_name="T", username=f"u{uid}")


def _msg(uid, text=None, sp=None, mid=1):
    return Update(update_id=mid, message=Message(message_id=mid, date=datetime.now(timezone.utc), chat=Chat(id=uid, type="private"),
                                                 from_user=_user(uid), text=text, successful_payment=sp))


def _cb(uid, data, mid=100):
    m = Message(message_id=5, date=datetime.now(timezone.utc), chat=Chat(id=uid, type="private"), from_user=User(id=42, is_bot=True, first_name="b"), text="x")
    return Update(update_id=mid, callback_query=CallbackQuery(id=f"cb{mid}", from_user=_user(uid), chat_instance="ci", data=data, message=m))


def _pre(uid, payload, amount, cur="XTR", mid=300):
    return Update(update_id=mid, pre_checkout_query=PreCheckoutQuery(id=f"pq{mid}", from_user=_user(uid), currency=cur, total_amount=amount, invoice_payload=payload))


async def test_full_purchase_flow_through_handlers(ctx, dp, panel_fake):
    await open_store(ctx)
    plan = await make_plan(ctx, name="VIVA PRIME", price_stars=100)
    bot, tg = ctx.bot, ctx.tg

    await dp.feed_update(bot, _msg(CUSTOMER, "/start"))
    assert any("خوش آمدید" in c.text for c in tg.sent(SendMessage))

    await dp.feed_update(bot, _cb(CUSTOMER, "buy", 101))
    await dp.feed_update(bot, _cb(CUSTOMER, f"plan:{plan.id}", 102))
    await dp.feed_update(bot, _cb(CUSTOMER, f"buy:{plan.id}", 103))
    invoices = tg.sent(SendInvoice)
    assert len(invoices) == 1 and invoices[0].currency == "XTR" and invoices[0].prices[0].amount == 100
    payload = invoices[0].payload

    await dp.feed_update(bot, _pre(CUSTOMER, payload, 100))
    ans = tg.sent(AnswerPreCheckoutQuery)
    assert ans[-1].ok is True
    async with ctx.session_factory() as s:
        assert (await repo.get_order_by_public_id(s, payload[4:])).status == "pending"  # pre-checkout != paid

    sp = SuccessfulPayment(currency="XTR", total_amount=100, invoice_payload=payload, telegram_payment_charge_id="tgc_1", provider_payment_charge_id="p1")
    await dp.feed_update(bot, _msg(CUSTOMER, sp=sp, mid=400))
    await dp.feed_update(bot, _msg(CUSTOMER, sp=sp, mid=401))   # Telegram redelivers the same payment
    assert len(panel_fake.users) == 1
    user_url = list(panel_fake.users.values())[0]["subscription_url"]
    assert any(c.chat_id == CUSTOMER and user_url in c.text for c in tg.sent(SendMessage))

    await dp.feed_update(bot, _cb(CUSTOMER, "subs", 104))
    await dp.feed_update(bot, _cb(CUSTOMER, "hist", 105))
    texts = [c.text for c in tg.sent(SendMessage)]  # edit_text isn't SendMessage; just ensure no crash
    assert texts


async def test_pre_checkout_rejects_tampered_amount_through_handler(ctx, dp):
    await open_store(ctx)
    plan = await make_plan(ctx)
    order = await ctx.orders.create_order(CUSTOMER, plan.id)
    await dp.feed_update(ctx.bot, _pre(CUSTOMER, order.invoice_payload, 1, mid=310))
    last = ctx.tg.sent(AnswerPreCheckoutQuery)[-1]
    assert last.ok is False and last.error_message


async def test_customer_cannot_reach_admin_handlers(ctx, dp):
    before = len(ctx.tg.calls)
    outsider = 777000  # fresh user id so the shared throttle window is not involved
    plan = await make_plan(ctx, name="GUARDED")
    await dp.feed_update(ctx.bot, _msg(outsider, "/admin", mid=500))
    await dp.feed_update(ctx.bot, _cb(outsider, "adm:orders:0", 501))
    await dp.feed_update(ctx.bot, _cb(outsider, f"adm:plan_toggle:{plan.id}", 502))
    async with ctx.session_factory() as s:
        assert (await repo.get_plan(s, plan.id)).is_active is True  # the toggle handler never ran
    from aiogram.methods import AnswerCallbackQuery
    new = ctx.tg.calls[before:]
    assert not any(isinstance(c, SendMessage) and "پنل مدیریت" in (c.text or "") for c in new)
    assert sum(isinstance(c, AnswerCallbackQuery) and c.show_alert for c in new) == 2


async def test_admin_can_open_panel_and_test_connection(ctx, dp, panel_fake):
    await dp.feed_update(ctx.bot, _msg(ADMINS[0], "/admin", mid=510))
    assert any("پنل مدیریت VIVA" in (c.text or "") for c in ctx.tg.sent(SendMessage))
    await dp.feed_update(ctx.bot, _cb(ADMINS[0], "adm:panel_test", 511))   # edits message, must not crash
    await dp.feed_update(ctx.bot, _cb(ADMINS[0], "adm:groups", 512))
    assert panel_fake.seen_headers and all(h["x-api-key"] for h in panel_fake.seen_headers)
