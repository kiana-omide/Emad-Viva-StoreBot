import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

from app.database import repositories as repo
from app.database.engine import ping_db
from app.database.models import PaymentEvent, Subscription
from tests.conftest import make_paid_order


async def test_migration_creates_all_tables_and_db_ping(ctx):
    async with ctx.engine.connect() as conn:
        tables = await conn.run_sync(lambda c: set(inspect(c).get_table_names()))
    assert {"administrators", "customers", "plans", "orders", "subscriptions", "settings", "payment_events"} <= tables
    assert await ping_db(ctx.engine)


async def test_charge_id_unique_across_orders(ctx):
    a = await make_paid_order(ctx, charge="same-charge")
    from tests.conftest import make_plan
    plan = await make_plan(ctx, name="B")
    b = await ctx.orders.create_order(5, plan.id)
    with pytest.raises(IntegrityError):
        async with ctx.session_factory() as s, s.begin():
            (await repo.get_order(s, b.id)).telegram_payment_charge_id = "same-charge"


async def test_payment_event_unique_per_charge_and_type(ctx):
    async with ctx.session_factory() as s, s.begin():
        assert await repo.record_payment_event(s, "c9", None, "successful_payment")
        assert not await repo.record_payment_event(s, "c9", None, "successful_payment")
        assert await repo.record_payment_event(s, "c9", None, "other")


async def test_one_subscription_per_order(ctx):
    order = await make_paid_order(ctx)
    await ctx.subscriptions.provision_order(order.id)
    with pytest.raises(IntegrityError):
        async with ctx.session_factory() as s, s.begin():
            s.add(Subscription(order_id=order.id, telegram_user_id=1, panel_username="other", subscription_url="u"))


async def test_data_persists_across_engine_restart(ctx, tmp_path):
    order = await make_paid_order(ctx)
    from app.database.engine import make_engine, make_session_factory
    e2 = make_engine(ctx.engine.url.render_as_string(hide_password=False))
    async with make_session_factory(e2)() as s:
        again = await repo.get_order_by_public_id(s, order.public_order_id)
    await e2.dispose()
    assert again is not None and again.status == "paid"


async def test_customer_only_sees_own_subscriptions(ctx):
    order = await make_paid_order(ctx, user_id=111)
    await ctx.subscriptions.provision_order(order.id)
    async with ctx.session_factory() as s:
        assert len(await repo.list_user_subscriptions(s, 111)) == 1
        sub = (await repo.list_user_subscriptions(s, 111))[0]
        assert await repo.list_user_subscriptions(s, 222) == []
        assert await repo.get_user_subscription(s, sub.id, 222) is None
        assert await repo.get_user_subscription(s, sub.id, 111) is not None
