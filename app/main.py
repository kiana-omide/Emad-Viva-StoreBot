"""Entry point: health server + migrations + retry worker + Telegram long polling (one process)."""
from __future__ import annotations

import asyncio
import logging
import sys

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.types import BotCommand

from app.bot.dispatcher import build_dispatcher
from app.config.logging import setup_logging
from app.config.settings import ConfigError, Settings
from app.context import AppContext
from app.database import repositories as repo
from app.database.engine import make_engine, make_session_factory, run_migrations
from app.bot.commands import setup_all
from app.services.group_service import GroupService
from app.services.membership_service import MembershipService
from app.services.referral_service import ReferralService
from app.services.notification_service import Notifier
from app.services.order_service import OrderService
from app.services.panel_auth import ApiKeyAuth
from app.services.panel_client import PanelClient
from app.services.payment_service import PaymentService
from app.services.retry_worker import RetryWorker
from app.services.subscription_service import SubscriptionService
from app.services.user_service import UserService
from app.utils.security import SecretBox
from app.web.health import start_health_server

log = logging.getLogger("app.main")


def build_context(settings: Settings, bot: Bot) -> AppContext:
    engine = make_engine(settings.database_url)
    sf = make_session_factory(engine)
    panel = PanelClient(settings.panel_url, ApiKeyAuth(settings.panel_api_key))
    notifier = Notifier(bot, settings.admin_ids)
    users = UserService(panel)
    orders = OrderService(sf)
    referral = ReferralService(sf, notifier)
    subs = SubscriptionService(sf, users, settings.panel_url, SecretBox(settings.fernet_key), notifier, settings.max_delivery_attempts, referral=referral)
    ctx = AppContext(
        settings=settings, engine=engine, session_factory=sf, panel=panel, groups=GroupService(panel), users=users,
        orders=orders, payments=PaymentService(sf), subscriptions=subs, notifier=notifier,
        membership=MembershipService(bot, sf, settings.public_channel_url), referral=referral, bot_username=settings.public_bot_username,
    )
    ctx.worker = RetryWorker(sf, subs, orders, settings.max_delivery_attempts, referral=referral)
    return ctx


async def run() -> None:
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(f"CONFIG ERROR: {exc}", file=sys.stderr)
        sys.exit(2)
    setup_logging(settings.log_level)
    runner = await start_health_server(settings.port)  # up first so Railway's health check passes
    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode="HTML"))
    ctx = None
    try:
        me = await bot.get_me()  # authenticates the bot token
        log.info("telegram bot authenticated username=%s", me.username)
        await run_migrations(settings.database_url)
        ctx = build_context(settings, bot)
        ctx.bot_username = me.username or settings.public_bot_username   # real username from getMe, never hardcoded
        ctx.membership.alert_cb = ctx.notifier.notify_admins
        async with ctx.session_factory() as session, session.begin():
            await repo.sync_admins(session, settings.admin_ids)
        if not settings.api_key_format_ok:
            log.warning("EMAD_API_KEY does not look like pg_key_<uuid>; panel calls will probably be rejected")
        try:
            await setup_all(bot, settings.admin_ids)   # setMyCommands + MenuButtonCommands + admin scope
        except Exception:
            log.exception("could not configure the Telegram command menu (continuing)")
        await bot.delete_webhook(drop_pending_updates=False)  # long polling must not coexist with a webhook
        ctx.worker.start()
        dp = build_dispatcher(ctx)
        await ctx.notifier.notify_admins("✅ ربات VIVA StoreBot راه‌اندازی شد. برای مدیریت: /admin")
        log.info("starting long polling")
        await dp.start_polling(bot, allowed_updates=["message", "callback_query", "pre_checkout_query"], handle_signals=True)
    finally:
        log.info("shutting down")
        if ctx is not None:
            await ctx.worker.stop()
            await ctx.panel.close()
            await ctx.engine.dispose()
        await bot.session.close()
        await runner.cleanup()


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
