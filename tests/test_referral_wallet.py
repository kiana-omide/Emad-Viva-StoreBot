import asyncio
import re

import pytest
from aiogram.methods import SendMessage
from sqlalchemy import select

from app.database import repositories as repo
from app.database.models import Customer, Order, ReferralCommission, Subscription, WalletTransaction
from app.services import referral_service as refs
from app.services import wallet_service
from app.services.order_service import OrderError
from tests import tgutil as t
from tests.conftest import ADMINS, enable_membership, make_plan, open_store
from tests.test_membership_and_menu import _unthrottle

REF, BUYER = 810001, 810002


async def reg(ctx, uid, param=None):
    async with ctx.session_factory() as s, s.begin():
        c, new = await refs.get_or_create_customer(s, uid, f"u{uid}", "N")
        await refs.note_referral_param(s, c, new, refs.parse_start_param(param))
        await refs.attribute_pending(s, c)
    return c


async def code_of(ctx, uid):
    async with ctx.session_factory() as s:
        return (await repo.get_customer(s, uid)).referral_code


async def wallet_order(ctx, uid, price_toman=100_000, **plan_kw):
    await open_store(ctx)
    plan = await make_plan(ctx, price_toman=price_toman, **plan_kw)
    async with ctx.session_factory() as s, s.begin():
        await wallet_service.apply(s, uid, price_toman, "topup", f"seed:{uid}:{price_toman}:{plan.id}")
    return await ctx.orders.pay_with_wallet(uid, plan.id)


async def balance(ctx, uid):
    async with ctx.session_factory() as s:
        return await wallet_service.get_balance(s, uid)


# ---------------- codes & links ----------------
async def test_referral_code_is_random_unique_and_start_safe(ctx):
    codes = set()
    for i in range(30):
        c = await reg(ctx, 700000 + i)
        assert re.fullmatch(r"[A-Za-z0-9_-]{10,40}", c.referral_code) and str(700000 + i) not in c.referral_code
        codes.add(c.referral_code)
    assert len(codes) == 30
    link = refs.referral_link("viva_vpn_Ibot", c.referral_code)
    assert link.startswith("https://t.me/viva_vpn_Ibot?start=ref_") and len(link.split("start=")[1]) <= 64


def test_parse_start_param():
    assert refs.parse_start_param("ref_ABC123xyz") == "ABC123xyz"
    for bad in (None, "", "ref_", "ref_a b", "abc", "ref_" + "x" * 60, "ref_ا"):
        assert refs.parse_start_param(bad) is None


# ---------------- attribution ----------------
async def test_attribution_via_start_is_permanent_and_one_level(ctx, dp):
    await reg(ctx, REF)
    code = await code_of(ctx, REF)
    await dp.feed_update(ctx.bot, t.msg(BUYER, f"/start ref_{code}"))
    async with ctx.session_factory() as s:
        b = await repo.get_customer(s, BUYER)
    assert b.referred_by_user_id == REF and b.referred_at and b.pending_referral_code is None
    # third person with the same link, and the buyer re-opening another link, change nothing
    other = await reg(ctx, 810003)
    await dp.feed_update(ctx.bot, t.msg(BUYER, f"/start ref_{other.referral_code}"))
    async with ctx.session_factory() as s:
        assert (await repo.get_customer(s, BUYER)).referred_by_user_id == REF
        st = await refs.stats(s, REF)
    assert st["count"] == 1


async def test_self_referral_invalid_code_and_existing_users_are_rejected(ctx):
    me = await reg(ctx, REF)
    async with ctx.session_factory() as s, s.begin():           # self link on a brand-new account object
        c = await repo.get_customer(s, REF)
        c.pending_referral_code = c.referral_code
        await refs.attribute_pending(s, c)
        assert c.referred_by_user_id is None
    new = await reg(ctx, BUYER, "ref_doesNotExist1")
    assert new.referred_by_user_id is None and new.pending_referral_code is None
    code = await code_of(ctx, REF)
    existing = await reg(ctx, BUYER, f"ref_{code}")            # already registered -> not "new"
    assert existing.referred_by_user_id is None


async def test_pending_referral_survives_until_membership_is_verified(ctx, dp):
    await enable_membership(ctx)
    await reg(ctx, REF)
    code = await code_of(ctx, REF)
    await dp.feed_update(ctx.bot, t.msg(BUYER, f"/start ref_{code}"))     # not a member yet
    async with ctx.session_factory() as s:
        b = await repo.get_customer(s, BUYER)
    assert b.pending_referral_code == code and b.referred_by_user_id is None
    await dp.feed_update(ctx.bot, t.msg(BUYER, "/start"))                  # repeated /start keeps it
    async with ctx.session_factory() as s:
        assert (await repo.get_customer(s, BUYER)).pending_referral_code == code
    ctx.tg.member_status[BUYER] = "member"
    await dp.feed_update(ctx.bot, t.cb(BUYER, "mem:check"))
    async with ctx.session_factory() as s:
        b = await repo.get_customer(s, BUYER)
    assert b.referred_by_user_id == REF and b.pending_referral_code is None


# ---------------- commission ----------------
@pytest.mark.parametrize("eligible,expected", [(100_000, 10_000), (99_999, 9_999), (5, 0), (1_000_001, 100_000)])
def test_commission_is_integer_floor(eligible, expected):
    assert refs.commission_for(eligible, 10) == expected


async def test_ten_percent_commission_credited_once_with_notification(ctx):
    await reg(ctx, REF)
    await reg(ctx, BUYER, f"ref_{await code_of(ctx, REF)}")
    order = await wallet_order(ctx, BUYER, 100_000)
    assert await ctx.subscriptions.provision_order(order.id) == "delivered"
    assert await balance(ctx, REF) == 10_000
    async with ctx.session_factory() as s:
        row = (await s.execute(select(ReferralCommission))).scalar_one()
    assert (row.status, row.eligible_amount_toman, row.commission_percent, row.commission_amount_toman) == ("CREDITED", 100_000, 10, 10_000)
    msg = [c.text for c in ctx.tg.sent(SendMessage) if c.chat_id == REF][-1]
    assert "100,000 تومان" in msg and "10,000 تومان" in msg and "موجودی جدید کیف پول: 10,000" in msg
    # replays never pay twice
    assert await ctx.referral.award_for_order(order.id) == "duplicate"
    results = await asyncio.gather(*[ctx.referral.award_for_order(order.id) for _ in range(4)])
    assert "credited" not in results and await balance(ctx, REF) == 10_000
    assert await ctx.referral.reconcile() == 0 and await balance(ctx, REF) == 10_000


async def test_no_commission_cases(ctx):
    await reg(ctx, REF)
    code = await code_of(ctx, REF)
    # buyer without referrer
    await reg(ctx, 810010)
    o1 = await wallet_order(ctx, 810010, 50_000)
    await ctx.subscriptions.provision_order(o1.id)
    # referral program off
    await reg(ctx, BUYER, f"ref_{code}")
    async with ctx.session_factory() as s, s.begin():
        await repo.set_setting(s, "referral_enabled", "0")
    o2 = await wallet_order(ctx, BUYER, 70_000, name="B")
    await ctx.subscriptions.provision_order(o2.id)
    async with ctx.session_factory() as s:
        assert (await s.execute(select(ReferralCommission))).first() is None
    assert await balance(ctx, REF) == 0


async def test_trial_topup_and_failed_orders_never_generate_commission(ctx):
    await reg(ctx, REF)
    await reg(ctx, BUYER, f"ref_{await code_of(ctx, REF)}")
    async with ctx.session_factory() as s, s.begin():
        for k, v in (("trial_enabled", "1"), ("trial_group_ids", "1")):
            await repo.set_setting(s, k, v)
        await wallet_service.apply(s, BUYER, 500_000, "topup", "topup:x")       # a top-up is not a purchase
    trial = await ctx.orders.create_trial_order(BUYER)
    assert await ctx.subscriptions.provision_order(trial.id) == "delivered"
    assert await ctx.referral.award_for_order(trial.id) == "skipped"
    assert await balance(ctx, REF) == 0
    # a paid-but-undelivered order (panel down) pays nothing until delivery
    ctx.panel._auth._api_key = "pg_key_wrong"
    paid = await wallet_order(ctx, BUYER, 40_000, name="C")
    assert await ctx.subscriptions.provision_order(paid.id) == "failed"
    assert await ctx.referral.award_for_order(paid.id) == "skipped" and await balance(ctx, REF) == 0


async def test_stars_order_without_rate_is_pending_not_invented(ctx):
    await reg(ctx, REF)
    await reg(ctx, BUYER, f"ref_{await code_of(ctx, REF)}")
    from tests.conftest import make_paid_order
    order = await make_paid_order(ctx, user_id=BUYER)
    await ctx.subscriptions.provision_order(order.id)
    assert await balance(ctx, REF) == 0
    async with ctx.session_factory() as s:
        row = (await s.execute(select(ReferralCommission))).scalar_one()
    assert row.status == "PENDING" and row.eligible_amount_toman is None
    assert any(c.chat_id in ADMINS and "نرخ تبدیل" in (c.text or "") for c in ctx.tg.sent(SendMessage))
    async with ctx.session_factory() as s, s.begin():
        await repo.set_setting(s, "stars_to_toman_rate", "1000")
    assert await ctx.referral.settle_pending() == 1
    assert await balance(ctx, REF) == 10_000                       # 100 Stars * 1000 * 10%
    assert await ctx.referral.settle_pending() == 0


async def test_stars_rate_snapshot_and_percent_change_only_affect_new_orders(ctx):
    await reg(ctx, REF)
    await reg(ctx, BUYER, f"ref_{await code_of(ctx, REF)}")
    async with ctx.session_factory() as s, s.begin():
        await repo.set_setting(s, "stars_to_toman_rate", "2000")
    from tests.conftest import make_paid_order
    o1 = await make_paid_order(ctx, user_id=BUYER, charge="c-a")
    await ctx.subscriptions.provision_order(o1.id)
    assert await balance(ctx, REF) == 20_000
    async with ctx.session_factory() as s, s.begin():
        await repo.set_setting(s, "referral_commission_percent", "20")
        await repo.set_setting(s, "stars_to_toman_rate", "5000")
    plan = await make_plan(ctx, name="D")
    o2 = await ctx.orders.create_order(BUYER, plan.id)
    await ctx.payments.handle_successful_payment(user_id=BUYER, payload=o2.invoice_payload, currency="XTR", total_amount=100, charge_id="c-b")
    await ctx.subscriptions.provision_order(o2.id)
    assert await balance(ctx, REF) == 20_000 + 100_000            # 100*5000*20%
    async with ctx.session_factory() as s:
        first = (await s.execute(select(ReferralCommission).where(ReferralCommission.order_id == o1.id))).scalar_one()
    assert (first.commission_percent, first.commission_amount_toman) == (10, 20_000)   # history untouched


# ---------------- reversal ----------------
async def test_reversal_preserves_history_and_never_goes_negative(ctx):
    await reg(ctx, REF)
    await reg(ctx, BUYER, f"ref_{await code_of(ctx, REF)}")
    o1 = await wallet_order(ctx, BUYER, 100_000)
    await ctx.subscriptions.provision_order(o1.id)
    assert await ctx.referral.reverse_for_order(o1.id, "refund") == "REVERSED"
    assert await balance(ctx, REF) == 0
    async with ctx.session_factory() as s:
        kinds = [x.kind for x in await wallet_service.history(s, REF, 10)]
        row = (await s.execute(select(ReferralCommission))).scalar_one()
    assert kinds == ["referral_reversal", "referral_commission"] and row.reversed_toman == 10_000 and row.reversal_reason == "refund"
    assert await ctx.referral.reverse_for_order(o1.id, "again") == "skipped"      # idempotent


async def test_reversal_after_reward_was_spent_creates_recovery_debt(ctx):
    await reg(ctx, REF)
    await reg(ctx, BUYER, f"ref_{await code_of(ctx, REF)}")
    o1 = await wallet_order(ctx, BUYER, 100_000)
    await ctx.subscriptions.provision_order(o1.id)
    async with ctx.session_factory() as s, s.begin():
        await wallet_service.apply(s, REF, -7_000, "purchase", "spend:1")            # referrer spent most of the reward
    assert await ctx.referral.reverse_for_order(o1.id, "refund") == "RECOVERY_PENDING"
    async with ctx.session_factory() as s:
        ref = await repo.get_customer(s, REF)
    assert ref.wallet_balance == 0 and ref.referral_recovery_due == 7_000
    # the next commission first repays the debt
    o2 = await wallet_order(ctx, BUYER, 100_000, name="E")
    await ctx.subscriptions.provision_order(o2.id)
    async with ctx.session_factory() as s:
        ref = await repo.get_customer(s, REF)
        row = (await s.execute(select(ReferralCommission).where(ReferralCommission.order_id == o2.id))).scalar_one()
    assert ref.referral_recovery_due == 0 and ref.wallet_balance == 3_000 and row.recovered_toman == 7_000 and row.commission_amount_toman == 10_000


# ---------------- wallet ----------------
async def test_wallet_idempotent_and_never_negative(ctx):
    await reg(ctx, REF)
    async with ctx.session_factory() as s, s.begin():
        assert (await wallet_service.apply(s, REF, 1000, "topup", "k1")).status == "ok"
        assert (await wallet_service.apply(s, REF, 1000, "topup", "k1")).status == "duplicate"
        assert (await wallet_service.apply(s, REF, -5000, "purchase", "k2")).status == "insufficient"
        assert (await wallet_service.apply(s, REF, -400, "purchase", "k3")).balance == 600
    assert await balance(ctx, REF) == 600
    async with ctx.session_factory() as s:
        assert (await s.execute(select(WalletTransaction).where(WalletTransaction.idempotency_key == "k2"))).first() is None


async def test_wallet_payment_flow_and_insufficient_funds(ctx):
    await reg(ctx, BUYER)
    await open_store(ctx)
    plan = await make_plan(ctx, price_toman=80_000)
    with pytest.raises(OrderError):
        await ctx.orders.pay_with_wallet(BUYER, plan.id)
    async with ctx.session_factory() as s:
        assert (await s.execute(select(Order))).first() is None            # failed payment leaves no order behind
    async with ctx.session_factory() as s, s.begin():
        await wallet_service.apply(s, BUYER, 100_000, "topup", "t1")
    order = await ctx.orders.pay_with_wallet(BUYER, plan.id)
    assert order.status == "paid" and order.payment_method == "wallet" and await balance(ctx, BUYER) == 20_000
    assert await ctx.subscriptions.provision_order(order.id) == "delivered"


async def test_concurrent_wallet_debits_cannot_overspend(ctx):
    await reg(ctx, BUYER)
    async with ctx.session_factory() as s, s.begin():
        await wallet_service.apply(s, BUYER, 1000, "topup", "seed")

    async def spend(i):
        async with ctx.session_factory() as s, s.begin():
            return (await wallet_service.apply(s, BUYER, -600, "purchase", f"sp{i}")).status

    res = await asyncio.gather(*[spend(i) for i in range(4)])
    assert res.count("ok") == 1 and await balance(ctx, BUYER) == 400


async def test_topup_flow_receipt_review_credits_once(ctx, dp):
    async with ctx.session_factory() as s, s.begin():
        await repo.set_setting(s, "card_number", "6037 9981 0000 0000")
        await repo.set_setting(s, "card_holder", "VIVA")
    await dp.feed_update(ctx.bot, t.msg(BUYER, "/start"))
    await dp.feed_update(ctx.bot, t.msg(BUYER, "/topup"))
    await dp.feed_update(ctx.bot, t.msg(BUYER, "20000"))                       # below minimum
    assert "مبلغ باید" in [c.text for c in ctx.tg.sent(SendMessage)][-1]
    await dp.feed_update(ctx.bot, t.msg(BUYER, "۱۰۰۰۰۰"))                      # Persian digits accepted
    assert "6037 9981" in [c.text for c in ctx.tg.sent(SendMessage)][-1]
    await dp.feed_update(ctx.bot, t.msg(BUYER, photo=True))
    from aiogram.methods import SendPhoto
    assert {c.chat_id for c in ctx.tg.sent(SendPhoto)} == set(ADMINS)
    async with ctx.session_factory() as s:
        tid = (await s.execute(select(__import__("app.database.models", fromlist=["Topup"]).Topup.id))).scalar_one()
    await dp.feed_update(ctx.bot, t.cb(BUYER, f"top:ok:{tid}"))                 # a customer cannot approve
    assert await balance(ctx, BUYER) == 0
    await dp.feed_update(ctx.bot, t.cb(ADMINS[0], f"top:ok:{tid}"))
    await dp.feed_update(ctx.bot, t.cb(ADMINS[1], f"top:ok:{tid}"))             # second reviewer loses the race
    assert await balance(ctx, BUYER) == 100_000


# ---------------- trial ----------------
async def test_trial_is_single_use_even_concurrently(ctx, panel_fake):
    await reg(ctx, BUYER)
    async with ctx.session_factory() as s, s.begin():
        for k, v in (("trial_enabled", "1"), ("trial_group_ids", "2"), ("trial_traffic_gb", "0.5"), ("trial_days", "2")):
            await repo.set_setting(s, k, v)

    async def go():
        try:
            return (await ctx.orders.create_trial_order(BUYER)).id
        except OrderError:
            return None

    ids = [i for i in await asyncio.gather(go(), go(), go()) if i]
    assert len(ids) == 1
    assert await ctx.subscriptions.provision_order(ids[0]) == "delivered"
    user = next(iter(panel_fake.users.values()))
    assert user["group_ids"] == [2] and user["data_limit"] == 512 * 1024 ** 2
    with pytest.raises(OrderError):
        await ctx.orders.create_trial_order(BUYER)
    await reg(ctx, 810099)
    async with ctx.session_factory() as s, s.begin():
        await repo.set_setting(s, "trial_enabled", "0")
    with pytest.raises(OrderError):
        await ctx.orders.create_trial_order(810099)


# ---------------- referral screens ----------------
async def test_referral_dashboard_uses_real_bot_username_and_hides_private_data(ctx, dp):
    await dp.feed_update(ctx.bot, t.msg(REF, "/start"))
    await dp.feed_update(ctx.bot, t.msg(REF, "/referral"))
    m = ctx.tg.sent(SendMessage)[-1]
    code = await code_of(ctx, REF)
    assert f"https://t.me/viva_vpn_Ibot?start=ref_{code}" in m.text and "لینک معرفی اختصاصی شما" in m.text and "10٪" in m.text
    flat = [b for row in m.reply_markup.inline_keyboard for b in row]
    assert any(b.copy_text and b.copy_text.text.endswith(code) for b in flat) and any(b.url and "t.me/share/url" in b.url for b in flat)
    assert {b.callback_data for b in flat if b.callback_data} >= {"ref:list:0", "ref:rewards:0", "menu"}
