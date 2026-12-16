"""Idempotent provisioning: paid order -> panel user -> stored subscription -> customer message."""
from __future__ import annotations

import logging
from datetime import timedelta
from urllib.parse import urljoin

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database import repositories as repo
from app.database.models import Order, OrderStatus, Subscription
from app.services.panel_client import PanelError
from app.services.user_service import UserService, build_create_payload, expire_at, traffic_bytes
from app.utils.security import SecretBox
from app.utils.usernames import panel_username_for_order

log = logging.getLogger(__name__)


def backoff_delay(attempts: int) -> timedelta:
    return timedelta(seconds=min(60 * 2 ** max(attempts - 1, 0), 3600))


def normalize_subscription_url(url: str, panel_base_url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    if url.startswith(("http://", "https://")):
        return url
    return urljoin(panel_base_url.rstrip("/") + "/", url.lstrip("/"))


class SubscriptionService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        users: UserService,
        panel_base_url: str,
        secret_box: SecretBox,
        notifier,
        max_attempts: int = 12,
        referral=None,
    ):
        self._sf = session_factory
        self._users = users
        self._base = panel_base_url
        self._box = secret_box
        self._notifier = notifier
        self._max_attempts = max_attempts
        self._referral = referral

    def decrypt_url(self, sub: Subscription) -> str:
        return self._box.decrypt(sub.subscription_url)

    async def provision_order(self, order_id: int, *, refresh_groups_from_plan: bool = False) -> str:
        """Returns one of: delivered, skipped, failed. Safe to call repeatedly / concurrently."""
        async with self._sf() as session, session.begin():
            claimed = await repo.claim_order_for_delivery(session, order_id)
            if claimed and refresh_groups_from_plan:
                order = await repo.get_order(session, order_id)
                if order and order.plan is not None:
                    snap = dict(order.plan_snapshot)
                    snap["panel_group_ids"] = list(order.plan.panel_group_ids or [])
                    order.plan_snapshot = snap
        if not claimed:
            return "skipped"

        async with self._sf() as session:
            order = await repo.get_order(session, order_id)
            assert order is not None
            existing = await repo.get_subscription_for_order(session, order_id)
            snapshot, public_id, user_id = dict(order.plan_snapshot), order.public_order_id, order.telegram_user_id

        try:
            if existing is None:
                existing = await self._create_subscription(order_id, public_id, user_id, snapshot)
        except PanelError as exc:
            await self._mark_failed(order_id, f"{type(exc).__name__}: {exc}")
            return "failed"
        except Exception as exc:  # unexpected: still never lose a paid order
            log.exception("unexpected provisioning error order=%s", public_id)
            await self._mark_failed(order_id, f"unexpected {type(exc).__name__}")
            return "failed"

        async with self._sf() as session, session.begin():
            order = await repo.get_order(session, order_id)
            order.status = OrderStatus.DELIVERED
            order.delivered_at = order.delivered_at or repo.utcnow()
            order.last_error = None
            order.next_retry_at = None
        await self.notify_subscription(existing.id)
        if self._referral is not None:
            try:
                await self._referral.award_for_order(order_id)   # idempotent; reconciled by the worker if this fails
            except Exception:
                log.exception("referral award failed order=%s (will be reconciled)", public_id)
        return "delivered"

    async def _create_subscription(self, order_id: int, public_id: str, user_id: int, snapshot: dict) -> Subscription:
        username = panel_username_for_order(public_id)
        marker = f"order:{public_id}"
        payload = build_create_payload(
            username,
            list(snapshot.get("panel_group_ids") or []),
            float(snapshot.get("traffic_gb") or 0),
            int(snapshot.get("duration_days") or 0),
            note=f"VIVA {marker} tg:{user_id}",
        )
        panel_user = await self._users.create_or_adopt(payload, marker)
        sub_url = normalize_subscription_url(panel_user.subscription_url, self._base)
        if not sub_url:
            # user exists on the panel (adopted on retry); fetch the real URL explicitly
            fetched = await self._users.get_user(username)
            sub_url = normalize_subscription_url(fetched.subscription_url, self._base)
        if not sub_url:
            raise PanelError("panel did not return a subscription URL")
        exp = expire_at(int(snapshot.get("duration_days") or 0))
        async with self._sf() as session, session.begin():
            sub = Subscription(
                order_id=order_id,
                telegram_user_id=user_id,
                panel_username=panel_user.username or username,
                panel_user_id=panel_user.panel_id,
                subscription_url=self._box.encrypt(sub_url),
                traffic_limit=traffic_bytes(float(snapshot.get("traffic_gb") or 0)),
                expires_at=exp,
                status="active",
            )
            session.add(sub)
            await session.flush()
            return sub

    async def _mark_failed(self, order_id: int, error: str) -> None:
        alert = False
        async with self._sf() as session, session.begin():
            order = await repo.get_order(session, order_id)
            order.status = OrderStatus.DELIVERY_FAILED
            order.last_error = error[:500]
            order.next_retry_at = repo.utcnow() + backoff_delay(order.attempts)
            if order.admin_alerted_at is None:
                order.admin_alerted_at = repo.utcnow()
                alert = True
            exhausted = order.attempts >= self._max_attempts
            public_id, attempts, customer_id = order.public_order_id, order.attempts, order.telegram_user_id
        log.warning("delivery failed order=%s attempts=%s error=%s", public_id, attempts, error)
        if alert or exhausted:
            await self._notifier.notify_admins_delivery_failed(public_id, error, attempts, exhausted)
        if alert:
            await self._notifier.send_delay_notice(customer_id, public_id)

    async def notify_subscription(self, sub_id: int) -> bool:
        async with self._sf() as session:
            sub = await session.get(Subscription, sub_id)
            if sub is None:
                return False
            url, user_id = self.decrypt_url(sub), sub.telegram_user_id
            order = await repo.get_order(session, sub.order_id)
            plan_name = (order.plan_snapshot or {}).get("name", "VIVA")
            info = {"username": sub.panel_username, "traffic": sub.traffic_limit, "expires": sub.expires_at, "plan": plan_name}
        ok = await self._notifier.send_subscription(user_id, url, info, sub_id)
        if ok:
            async with self._sf() as session, session.begin():
                s = await session.get(Subscription, sub_id)
                if s and s.notified_at is None:
                    s.notified_at = repo.utcnow()
        return ok
