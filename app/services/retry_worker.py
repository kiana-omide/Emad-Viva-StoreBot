"""Persistent retry loop: the database is the queue, so restarts lose nothing."""
from __future__ import annotations

import asyncio
import logging

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database import repositories as repo
from app.services.order_service import OrderService
from app.services.subscription_service import SubscriptionService

log = logging.getLogger(__name__)


class RetryWorker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        subscriptions: SubscriptionService,
        orders: OrderService,
        max_attempts: int,
        interval: float = 30.0,
        referral=None,
    ):
        self._sf = session_factory
        self._subs = subscriptions
        self._orders = orders
        self._max = max_attempts
        self._interval = interval
        self._referral = referral
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="retry-worker")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def run_once(self) -> dict:
        stats = {"delivered": 0, "failed": 0, "renotified": 0, "cancelled": 0}
        async with self._sf() as session:
            due = await repo.due_orders(session, repo.utcnow(), self._max)
        for order_id in due:
            result = await self._subs.provision_order(order_id)
            if result in stats:
                stats[result] += 1
        async with self._sf() as session:
            pending_notify = [s.id for s in await repo.unnotified_subscriptions(session)]
        for sub_id in pending_notify:
            if await self._subs.notify_subscription(sub_id):
                stats["renotified"] += 1
        stats["cancelled"] = await self._orders.cancel_stale_pending()
        if self._referral is not None:
            stats["referral_reconciled"] = await self._referral.reconcile()
        return stats

    async def _run(self) -> None:
        while True:
            try:
                stats = await self.run_once()
                if any(stats.values()):
                    log.info("retry worker pass %s", stats)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("retry worker pass failed (will retry)")
            await asyncio.sleep(self._interval)
