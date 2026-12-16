import sqlite3

from alembic import command
from alembic.config import Config

from app.database.engine import ROOT


def _cfg(url):
    c = Config(str(ROOT / "alembic.ini"))
    c.set_main_option("script_location", str(ROOT / "app" / "database" / "migrations"))
    c.attributes["database_url"] = url
    return c


def test_upgrade_from_0001_keeps_existing_customer_and_order_data(tmp_path):
    db = tmp_path / "old.db"
    url = f"sqlite+aiosqlite:///{db}"
    command.upgrade(_cfg(url), "0001")
    con = sqlite3.connect(db)
    con.execute("INSERT INTO customers (telegram_id, username, first_name) VALUES (123456, 'old', 'Old')")
    con.execute("INSERT INTO plans (name, traffic_gb, duration_days, price_stars, panel_group_ids, is_active) VALUES ('P', 10, 30, 50, '[1]', 1)")
    con.execute("INSERT INTO orders (public_order_id, telegram_user_id, plan_snapshot, amount, currency, invoice_payload, status) "
                "VALUES ('abcdefghij', 123456, '{}', 50, 'XTR', 'ord:abcdefghij', 'delivered')")
    con.commit(); con.close()
    command.upgrade(_cfg(url), "head")
    con = sqlite3.connect(db)
    cust = con.execute("SELECT username, wallet_balance, membership_verified, is_banned, referral_code, referred_by_user_id FROM customers").fetchall()
    order = con.execute("SELECT status, payment_method, eligible_amount_toman FROM orders").fetchall()
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()
    assert cust == [("old", 0, 0, 0, None, None)]          # nothing reset; new columns get safe defaults
    assert order == [("delivered", "stars", None)]
    assert {"wallet_transactions", "referral_commissions", "topups", "audit_logs"} <= tables


async def test_referral_commission_unique_per_order(ctx):
    import pytest
    from sqlalchemy.exc import IntegrityError
    from app.database.models import ReferralCommission
    from tests.conftest import make_paid_order
    o = await make_paid_order(ctx)
    with pytest.raises(IntegrityError):
        async with ctx.session_factory() as s, s.begin():
            for _ in range(2):
                s.add(ReferralCommission(referrer_telegram_id=1, referred_telegram_id=2, order_id=o.id, commission_amount_toman=1))
