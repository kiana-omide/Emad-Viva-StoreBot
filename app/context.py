"""Application context shared with handlers through aiogram workflow data."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.config.settings import Settings
from app.services.group_service import GroupService
from app.services.membership_service import MembershipService
from app.services.notification_service import Notifier
from app.services.referral_service import ReferralService
from app.services.order_service import OrderService
from app.services.panel_client import PanelClient
from app.services.payment_service import PaymentService
from app.services.retry_worker import RetryWorker
from app.services.subscription_service import SubscriptionService
from app.services.user_service import UserService


@dataclass
class AppContext:
    settings: Settings
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    panel: PanelClient
    groups: GroupService
    users: UserService
    orders: OrderService
    payments: PaymentService
    subscriptions: SubscriptionService
    notifier: Notifier
    membership: MembershipService | None = None
    referral: ReferralService | None = None
    bot_username: str = ""
    worker: RetryWorker | None = None
