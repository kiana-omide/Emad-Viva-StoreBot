import asyncio

from sqlalchemy import select

from app.database import repositories as repo
from app.database.models import Subscription
from app.services.subscription_service import SubscriptionService
from app.services.user_service import build_create_payload
from app.utils.security import SecretBox
from app.utils.usernames import panel_username_for_order
from tests.conftest import CUSTOMER, make_paid_order


async def _order(ctx, oid):
    async with ctx.session_factory() as s:
        return await repo.get_order(s, oid)


async def _subs(ctx):
    async with ctx.session_factory() as s:
        return list((await s.execute(select(Subscription))).scalars())


def _texts(ctx):
    from aiogram.methods import SendMessage
    return [(c.chat_id, c.text) for c in ctx.tg.sent(SendMessage)]


async def test_happy_path_creates_one_user_and_delivers_url(ctx, panel_fake):
    order = await make_paid_order(ctx)
    assert await ctx.subscriptions.provision_order(order.id) == "delivered"
    o = await _order(ctx, order.id)
    assert o.status == "delivered" and o.delivered_at is not None
    subs = await _subs(ctx)
    assert len(subs) == 1 and subs[0].notified_at is not None
    username = panel_username_for_order(order.public_order_id)
    user = panel_fake.users[username]
    assert user["group_ids"] == [1] and user["data_limit"] == 30 * 1024 ** 3 and user["status"] == "active"
    assert order.public_order_id in user["note"]
    sent = [t for cid, t in _texts(ctx) if cid == CUSTOMER]
    assert any(user["subscription_url"] in t for t in sent)  # the REAL url from the panel is sent


async def test_calling_provision_repeatedly_never_creates_two_accounts(ctx, panel_fake):
    order = await make_paid_order(ctx)
    results = await asyncio.gather(*[ctx.subscriptions.provision_order(order.id) for _ in range(4)])
    assert results.count("delivered") == 1
    assert await ctx.subscriptions.provision_order(order.id) == "skipped"
    assert panel_fake.create_calls == 1 and len(panel_fake.users) == 1 and len(await _subs(ctx)) == 1


async def test_duplicate_payment_event_then_provision_yields_single_account(ctx, panel_fake):
    order = await make_paid_order(ctx, charge="dup")
    dup = await ctx.payments.handle_successful_payment(user_id=CUSTOMER, payload=order.invoice_payload, currency="XTR", total_amount=100, charge_id="dup")
    assert dup.status == "duplicate"
    await ctx.subscriptions.provision_order(order.id)
    assert len(panel_fake.users) == 1


async def test_panel_down_keeps_paid_order_alerts_admin_and_recovers(ctx, panel_fake):
    order = await make_paid_order(ctx)
    panel_fake.down = True
    assert await ctx.subscriptions.provision_order(order.id) == "failed"
    o = await _order(ctx, order.id)
    assert o.status == "delivery_failed" and o.last_error and o.next_retry_at is not None
    assert o.telegram_payment_charge_id == "chg_1"  # paid order is never discarded
    texts = _texts(ctx)
    assert any(cid in (1001, 1002) and "خطا در تحویل" in t for cid, t in texts)       # admins alerted
    assert any(cid == CUSTOMER and "محفوظ" in t for cid, t in texts)                   # customer reassured
    n_admin_msgs = len([1 for cid, _ in texts if cid in (1001, 1002)])
    # retry while still down: not yet due -> worker does nothing, and no alert spam
    assert (await ctx.worker.run_once())["delivered"] == 0
    # panel recovers; make the retry due
    panel_fake.down = False
    async with ctx.session_factory() as s, s.begin():
        (await repo.get_order(s, order.id)).next_retry_at = repo.utcnow()
    stats = await ctx.worker.run_once()
    assert stats["delivered"] == 1
    assert (await _order(ctx, order.id)).status == "delivered" and len(panel_fake.users) == 1
    assert len([1 for cid, _ in _texts(ctx) if cid in (1001, 1002)]) == n_admin_msgs


async def test_invalid_credentials_keep_order_awaiting_delivery(ctx, panel_fake):
    order = await make_paid_order(ctx)
    ctx.panel._auth._api_key = "pg_key_wrong"  # credentials become invalid
    assert await ctx.subscriptions.provision_order(order.id) == "failed"
    o = await _order(ctx, order.id)
    assert o.status == "delivery_failed" and "PanelAuthError" in o.last_error


async def test_deleted_group_fails_safely_and_admin_retry_uses_current_plan_groups(ctx, panel_fake):
    plan_order = await make_paid_order(ctx)
    panel_fake.groups = [g for g in panel_fake.groups if g["id"] != 1]  # group 1 deleted in panel
    assert await ctx.subscriptions.provision_order(plan_order.id) == "failed"
    assert (await _order(ctx, plan_order.id)).status == "delivery_failed" and not panel_fake.users
    async with ctx.session_factory() as s, s.begin():       # admin points the plan at group 2
        (await repo.get_order(s, plan_order.id)).plan.panel_group_ids = [2]
    res = await ctx.subscriptions.provision_order(plan_order.id, refresh_groups_from_plan=True)
    assert res == "delivered" and list(panel_fake.users.values())[0]["group_ids"] == [2]


async def test_panel_user_exists_but_db_has_no_subscription_adopts_instead_of_duplicating(ctx, panel_fake):
    """Crash between 'panel user created' and 'subscription row saved'."""
    order = await make_paid_order(ctx)
    username = panel_username_for_order(order.public_order_id)
    payload = build_create_payload(username, [1], 30, 30, f"VIVA order:{order.public_order_id} tg:{CUSTOMER}")
    await ctx.users.create_user(payload)  # the earlier, interrupted attempt
    assert await ctx.subscriptions.provision_order(order.id) == "delivered"
    assert len(panel_fake.users) == 1 and len(await _subs(ctx)) == 1


async def test_empty_url_in_create_response_is_fetched_from_user_endpoint(ctx, panel_fake):
    panel_fake.empty_url = True
    order = await make_paid_order(ctx)
    assert await ctx.subscriptions.provision_order(order.id) == "delivered"
    assert (await _subs(ctx))[0].subscription_url.startswith("https://panel.test/sub/")


async def test_telegram_send_failure_keeps_subscription_and_worker_resends(ctx, panel_fake):
    order = await make_paid_order(ctx)
    ctx.tg.fail_send_message = True
    assert await ctx.subscriptions.provision_order(order.id) == "delivered"   # provisioned in panel + DB
    assert (await _subs(ctx))[0].notified_at is None                           # but customer not yet told
    ctx.tg.fail_send_message = False
    stats = await ctx.worker.run_once()
    assert stats["renotified"] == 1 and (await _subs(ctx))[0].notified_at is not None
    assert len(panel_fake.users) == 1                                          # no second account


async def test_restart_during_processing_is_recovered_after_stale_lock(ctx, panel_fake):
    order = await make_paid_order(ctx)
    async with ctx.session_factory() as s, s.begin():
        assert await repo.claim_order_for_delivery(s, order.id)               # worker "died" here
    assert await ctx.subscriptions.provision_order(order.id) == "skipped"      # lock still fresh
    async with ctx.session_factory() as s, s.begin():
        (await repo.get_order(s, order.id)).locked_at = repo.utcnow() - repo.STALE_LOCK * 2
    assert (await ctx.worker.run_once())["delivered"] == 1 and len(panel_fake.users) == 1


async def test_retry_limit_is_respected_and_admin_gets_final_alert(ctx, panel_fake):
    order = await make_paid_order(ctx)
    panel_fake.down = True
    ctx.subscriptions._max_attempts = 2
    for _ in range(2):
        async with ctx.session_factory() as s, s.begin():
            o = await repo.get_order(s, order.id)
            o.next_retry_at = repo.utcnow()
        await ctx.subscriptions.provision_order(order.id)
    assert any("توقف تلاش" in t for _, t in _texts(ctx))
    async with ctx.session_factory() as s:
        assert await repo.due_orders(s, repo.utcnow() + __import__("datetime").timedelta(days=1), 2) == []


async def test_subscription_url_encrypted_at_rest_when_fernet_key_set(ctx, panel_fake):
    from cryptography.fernet import Fernet
    box = SecretBox(Fernet.generate_key().decode())
    svc = SubscriptionService(ctx.session_factory, ctx.users, "https://panel.test", box, ctx.notifier)
    order = await make_paid_order(ctx)
    assert await svc.provision_order(order.id) == "delivered"
    sub = (await _subs(ctx))[0]
    assert sub.subscription_url.startswith("enc:") and "panel.test" not in sub.subscription_url
    assert svc.decrypt_url(sub).startswith("https://panel.test/sub/")
