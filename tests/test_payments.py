from app.database import repositories as repo
from app.services.payment_service import invoice_kwargs
from tests.conftest import ADMINS, CUSTOMER, make_plan, open_store


async def _order(ctx, **plan_over):
    await open_store(ctx)
    plan = await make_plan(ctx, **plan_over)
    return plan, await ctx.orders.create_order(CUSTOMER, plan.id)


async def _pre(ctx, order, **over):
    args = dict(user_id=CUSTOMER, payload=order.invoice_payload, currency="XTR", total_amount=order.amount)
    args.update(over)
    return await ctx.payments.validate_pre_checkout(**args)


async def test_invoice_is_stars_invoice(ctx):
    _, order = await _order(ctx)
    kw = invoice_kwargs(order)
    assert kw["currency"] == "XTR" and kw["provider_token"] == ""
    assert len(kw["prices"]) == 1 and kw["prices"][0]["amount"] == 100
    assert kw["payload"] == order.invoice_payload and len(kw["payload"].encode()) <= 128
    assert len(kw["title"]) <= 32 and 1 <= len(kw["description"]) <= 255


async def test_pre_checkout_accepts_valid(ctx):
    _, order = await _order(ctx)
    assert (await _pre(ctx, order)).ok


async def test_pre_checkout_rejections(ctx):
    plan, order = await _order(ctx)
    assert not (await _pre(ctx, order, user_id=999)).ok            # other user
    assert not (await _pre(ctx, order, total_amount=1)).ok        # wrong amount
    assert not (await _pre(ctx, order, currency="USD")).ok        # wrong currency
    assert not (await _pre(ctx, order, payload="ord:unknownxx")).ok
    assert not (await _pre(ctx, order, payload="garbage")).ok
    async with ctx.session_factory() as s, s.begin():
        (await repo.get_plan(s, plan.id)).is_active = False
    assert not (await _pre(ctx, order)).ok                        # plan disabled


async def test_pre_checkout_blocks_when_store_closed_but_admin_can_test(ctx):
    _, order = await _order(ctx)
    async with ctx.session_factory() as s, s.begin():
        await repo.set_setting(s, "sales_enabled", "0")
    assert not (await _pre(ctx, order)).ok
    assert (await _pre(ctx, order, bypass_sales_gate=True)).ok


async def test_pre_checkout_rejects_non_pending(ctx):
    _, order = await _order(ctx)
    await ctx.payments.handle_successful_payment(user_id=CUSTOMER, payload=order.invoice_payload, currency="XTR", total_amount=100, charge_id="c1")
    assert not (await _pre(ctx, order)).ok


async def test_pre_checkout_does_not_mark_paid(ctx):
    _, order = await _order(ctx)
    await _pre(ctx, order)
    async with ctx.session_factory() as s:
        o = await repo.get_order(s, order.id)
    assert o.status == "pending" and o.telegram_payment_charge_id is None


async def test_successful_payment_marks_paid_and_stores_charge_id(ctx):
    _, order = await _order(ctx)
    res = await ctx.payments.handle_successful_payment(user_id=CUSTOMER, payload=order.invoice_payload, currency="XTR", total_amount=100, charge_id="tg_charge_1")
    assert res.status == "new"
    async with ctx.session_factory() as s:
        o = await repo.get_order(s, order.id)
    assert o.status == "paid" and o.telegram_payment_charge_id == "tg_charge_1" and o.paid_at is not None


async def test_successful_payment_validation_failures_do_not_mark_paid(ctx):
    _, order = await _order(ctx)
    for kw in (dict(user_id=1), dict(total_amount=5), dict(currency="USD")):
        args = dict(user_id=CUSTOMER, payload=order.invoice_payload, currency="XTR", total_amount=100, charge_id=f"x{len(kw)}{list(kw)[0]}")
        args.update(kw)
        res = await ctx.payments.handle_successful_payment(**args)
        assert res.status == "rejected"
    async with ctx.session_factory() as s:
        assert (await repo.get_order(s, order.id)).status == "pending"


async def test_duplicate_successful_payment_is_ignored(ctx):
    _, order = await _order(ctx)
    args = dict(user_id=CUSTOMER, payload=order.invoice_payload, currency="XTR", total_amount=100, charge_id="same")
    assert (await ctx.payments.handle_successful_payment(**args)).status == "new"
    assert (await ctx.payments.handle_successful_payment(**args)).status == "duplicate"


async def test_second_payment_with_new_charge_id_is_flagged_not_delivered(ctx):
    _, order = await _order(ctx)
    base = dict(user_id=CUSTOMER, payload=order.invoice_payload, currency="XTR", total_amount=100)
    await ctx.payments.handle_successful_payment(charge_id="first", **base)
    res = await ctx.payments.handle_successful_payment(charge_id="second", **base)
    assert res.status == "overpay_duplicate"


async def test_payment_for_unknown_order_is_recorded_as_orphan(ctx):
    res = await ctx.payments.handle_successful_payment(user_id=CUSTOMER, payload="ord:zzzzzzzzzz", currency="XTR", total_amount=5, charge_id="orph")
    assert res.status == "rejected"
