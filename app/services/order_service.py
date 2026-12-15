from __future__ import annotations

from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database import repositories as repo
from app.database.models import Order, OrderStatus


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
            return await repo.create_order(session, telegram_user_id, plan)

    async def cancel_stale_pending(self, older_than: timedelta = timedelta(hours=1)) -> int:
        async with self._sf() as session, session.begin():
            stale = await repo.stale_pending_orders(session, older_than)
            for o in stale:
                o.status = OrderStatus.CANCELLED
            return len(stale)
