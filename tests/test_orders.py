from datetime import timedelta

import pytest

from app.database import repositories as repo
from app.services.order_service import OrderError
from tests.conftest import CUSTOMER, make_plan, open_store


async def test_order_snapshot_is_frozen_when_plan_changes(ctx):
    await open_store(ctx)
    plan = await make_plan(ctx)
    order = await ctx.orders.create_order(CUSTOMER, plan.id)
    async with ctx.session_factory() as s, s.begin():
        p = await repo.get_plan(s, plan.id)
        p.price_stars, p.name = 999, "CHANGED"
    async with ctx.session_factory() as s:
        o = await repo.get_order(s, order.id)
    assert o.amount == 100 and o.plan_snapshot["name"] == "TEST PLAN" and o.status == "pending"


async def test_orders_have_unique_ids_and_payloads(ctx):
    await open_store(ctx)
    plan = await make_plan(ctx)
    orders = [await ctx.orders.create_order(CUSTOMER, plan.id) for _ in range(5)]
    assert len({o.public_order_id for o in orders}) == 5 and len({o.invoice_payload for o in orders}) == 5


async def test_sales_gate_and_maintenance(ctx):
    plan = await make_plan(ctx)
    with pytest.raises(OrderError):
        await ctx.orders.create_order(CUSTOMER, plan.id)  # store closed by default
    await open_store(ctx)
    async with ctx.session_factory() as s, s.begin():
        await repo.set_setting(s, "maintenance", "1")
    with pytest.raises(OrderError):
        await ctx.orders.create_order(CUSTOMER, plan.id)
    assert (await ctx.orders.create_order(CUSTOMER, plan.id, bypass_sales_gate=True)).status == "pending"


async def test_inactive_or_groupless_plan_cannot_be_ordered(ctx):
    await open_store(ctx)
    off = await make_plan(ctx, is_active=False)
    nogroup = await make_plan(ctx, panel_group_ids=[])
    for p in (off, nogroup):
        with pytest.raises(OrderError):
            await ctx.orders.create_order(CUSTOMER, p.id)


async def test_history_only_shows_own_orders(ctx):
    await open_store(ctx)
    plan = await make_plan(ctx)
    await ctx.orders.create_order(CUSTOMER, plan.id)
    await ctx.orders.create_order(777, plan.id)
    async with ctx.session_factory() as s:
        mine = await repo.list_orders(s, user_id=CUSTOMER)
    assert len(mine) == 1 and mine[0].telegram_user_id == CUSTOMER


async def test_stale_pending_orders_are_cancelled_but_paid_never(ctx):
    from tests.conftest import make_paid_order
    paid = await make_paid_order(ctx)
    plan = await make_plan(ctx, name="B")
    stale = await ctx.orders.create_order(CUSTOMER, plan.id)
    async with ctx.session_factory() as s, s.begin():
        for o in (await repo.get_order(s, stale.id), await repo.get_order(s, paid.id)):
            o.created_at = repo.utcnow() - timedelta(hours=3)
    assert await ctx.orders.cancel_stale_pending() == 1
    async with ctx.session_factory() as s:
        assert (await repo.get_order(s, stale.id)).status == "cancelled"
        assert (await repo.get_order(s, paid.id)).status == "paid"


async def test_sales_report(ctx):
    from tests.conftest import make_paid_order
    await make_paid_order(ctx)
    async with ctx.session_factory() as s:
        r = await repo.sales_report(s)
    assert r["revenue"]["all"] == (100, 1) and r["by_status"]["paid"] == 1
