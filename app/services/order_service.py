from __future__ import annotations

from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database import repositories as repo
from app.database.models import Customer, Order, OrderStatus
from app.services import settings_service as cfg, wallet_service
from sqlalchemy import update


class OrderError(Exception):
    """Message is customer-safe Persian text."""


class OrderService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._sf = session_factory

    async def sales_state(self, session: AsyncSession) -> tuple[bool, bool]:
        enabled = (await repo.get_setting(session, "sales_enabled", "0")) == "1"
        maintenance = (await repo.get_setting(session, "maintenance", "0")) == "1"
        return enabled, maintenance

    async def create_order(self, telegram_user_id: int, plan_id: int, *, bypass_sales_gate: bool = False) -> Order:
        async with self._sf() as session, session.begin():
            enabled, maintenance = await self.sales_state(session)
            if maintenance and not bypass_sales_gate:
                raise OrderError("🛠️ ربات در حال به‌روزرسانی است. لطفاً کمی بعد دوباره تلاش کنید.")
            if not enabled and not bypass_sales_gate:
                raise OrderError("⛔ فروش موقتاً متوقف است.")
            plan = await repo.get_plan(session, plan_id)
            if plan is None or not plan.is_active:
                raise OrderError("این پلن در حال حاضر موجود نیست.")
            if not plan.panel_group_ids:
                raise OrderError("این پلن هنوز کامل تنظیم نشده است.")
            eligible = None
            rate = (await cfg.get(session, "stars_to_toman_rate")).strip()
            if rate.isdigit() and int(rate) > 0:
                eligible = plan.price_stars * int(rate)   # Toman-equivalent snapshot, only from an explicit rate
            return await repo.create_order(session, telegram_user_id, plan, eligible_amount_toman=eligible)

    async def pay_with_wallet(self, telegram_user_id: int, plan_id: int, *, bypass_sales_gate: bool = False) -> Order:
        """Debit the wallet and create a PAID order atomically; delivery is triggered by the caller."""
        async with self._sf() as session, session.begin():
            enabled, maintenance = await self.sales_state(session)
            if (maintenance or not enabled) and not bypass_sales_gate:
                raise OrderError("⛔ فروش موقتاً متوقف است.")
            plan = await repo.get_plan(session, plan_id)
            if plan is None or not plan.is_active or not plan.panel_group_ids:
                raise OrderError("این پلن در حال حاضر موجود نیست.")
            if not plan.price_toman:
                raise OrderError("برای این پلن پرداخت با کیف پول فعال نیست.")
            # Debit FIRST (atomic, never below zero): a refused payment must not leave any order row behind.
            from app.utils.usernames import new_public_order_id
            public_id = new_public_order_id()
            res = await wallet_service.apply(session, telegram_user_id, -int(plan.price_toman), "purchase",
                                             f"orderpay:{public_id}", reference=public_id)
            if res.status != "ok":
                raise OrderError("💰 موجودی کیف پول کافی نیست.")
            order = await repo.create_order(session, telegram_user_id, plan, payment_method="wallet", amount=plan.price_toman,
                                            currency="IRT", eligible_amount_toman=plan.price_toman, status=OrderStatus.PENDING,
                                            public_id=public_id)
            order.status, order.paid_at = OrderStatus.PAID, repo.utcnow()
            return order

    async def create_trial_order(self, telegram_user_id: int) -> Order:
        """One free trial per customer: the claim and the order are created in one transaction."""
        async with self._sf() as session, session.begin():
            if (await cfg.get(session, "trial_enabled")) != "1":
                raise OrderError("سرویس تست در حال حاضر فعال نیست.")
            gids = [int(x) for x in (await cfg.get(session, "trial_group_ids")).split(",") if x.strip().isdigit()]
            if not gids:
                raise OrderError("سرویس تست هنوز تنظیم نشده است.")
            claim = await session.execute(update(Customer).where(Customer.telegram_id == telegram_user_id, Customer.trial_used_at.is_(None))
                                          .values(trial_used_at=repo.utcnow()))
            if claim.rowcount != 1:
                raise OrderError("شما قبلاً از سرویس تست استفاده کرده‌اید.")
            snap = {"name": "VIVA TEST", "traffic_gb": float(await cfg.get(session, "trial_traffic_gb") or 1),
                    "duration_days": await cfg.get_int(session, "trial_days", 1), "price_stars": 0, "price_toman": 0, "panel_group_ids": gids}
            class _P:  # minimal plan stand-in; trials have no Plan row
                id = None; price_stars = 0
            order = await repo.create_order(session, telegram_user_id, _P, payment_method="trial", amount=0, currency="IRT",
                                            snapshot=snap, status=OrderStatus.PAID)
            order.paid_at = repo.utcnow()
            return order

    async def cancel_stale_pending(self, older_than: timedelta = timedelta(hours=1)) -> int:
        async with self._sf() as session, session.begin():
            stale = await repo.stale_pending_orders(session, older_than)
            for o in stale:
                o.status = OrderStatus.CANCELLED
            return len(stale)
