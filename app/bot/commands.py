"""Native Telegram command menu (setMyCommands + MenuButtonCommands) with an admin-only scope."""
from __future__ import annotations

import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BotCommand, BotCommandScopeChat, BotCommandScopeDefault, MenuButtonCommands

log = logging.getLogger(__name__)

CUSTOMER_COMMANDS = [
    ("start", "شروع ربات"), ("menu", "منوی اصلی"), ("buy", "سفارش سرویس جدید"), ("renew", "تمدید سرویس"),
    ("account", "حساب کاربری"), ("wallet", "کیف پول"), ("topup", "افزایش موجودی"), ("subscriptions", "سرویس‌های شما"),
    ("trial", "دریافت سرویس تست"), ("referral", "دعوت دوستان و دریافت پاداش"), ("tutorial", "آموزش اتصال"),
    ("diagnostics", "ابزار عیب‌یابی"), ("connection", "تست اتصال"), ("support", "پشتیبانی"),
]
ADMIN_COMMAND = ("admin", "پنل مدیریت")


def _cmds(extra=()):
    return [BotCommand(command=c, description=d) for c, d in [*CUSTOMER_COMMANDS, *extra]]


async def setup_default_commands(bot: Bot) -> None:
    await bot.set_my_commands(_cmds(), scope=BotCommandScopeDefault())
    await bot.set_chat_menu_button(menu_button=MenuButtonCommands())   # the native commands menu entry point


async def setup_admin_commands(bot: Bot, admin_id: int) -> bool:
    """Admin-only scope; ordinary users never see /admin. (Backend still re-checks ADMIN_ID.)"""
    try:
        await bot.set_my_commands(_cmds([ADMIN_COMMAND]), scope=BotCommandScopeChat(chat_id=admin_id))
        return True
    except TelegramAPIError as exc:   # the admin has not opened the bot yet
        log.info("admin command scope not set yet for %s: %s", admin_id, type(exc).__name__)
        return False


async def setup_all(bot: Bot, admin_ids) -> None:
    await setup_default_commands(bot)
    for aid in admin_ids:
        await setup_admin_commands(bot, aid)
