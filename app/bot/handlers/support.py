from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from app.bot.helpers import get_links, show
from app.bot.keyboards.main import back_to_menu, url_or_back
from app.context import AppContext

router = Router(name="support")


@router.callback_query(F.data == "channel")
async def channel(cb: CallbackQuery, ctx: AppContext) -> None:
    links = await get_links(ctx)
    await show(cb, "📢 <b>کانال رسمی Viva</b>\nاخبار، اطلاعیه‌ها و آموزش‌ها در کانال ما منتشر می‌شود.",
               url_or_back(links["channel"], "📢 ورود به کانال"))


@router.callback_query(F.data == "support")
async def support(cb: CallbackQuery, ctx: AppContext) -> None:
    links = await get_links(ctx)
    if links["support"]:
        await show(cb, "🆘 <b>پشتیبانی</b>\nبرای دریافت راهنمایی روی دکمه‌ی زیر بزنید.", url_or_back(links["support"], "💬 ارتباط با پشتیبانی"))
    else:
        await show(cb, f"🆘 <b>پشتیبانی</b>\nلطفاً از طریق کانال رسمی با ما در ارتباط باشید.",
                   url_or_back(links["channel"], "📢 کانال رسمی"))


@router.callback_query(F.data == "rules")
async def rules(cb: CallbackQuery, ctx: AppContext) -> None:
    links = await get_links(ctx)
    await show(cb, links["rules"], back_to_menu())


@router.message(Command("paysupport"))
async def paysupport(message: Message, ctx: AppContext) -> None:
    """Required by Telegram for bots that accept payments."""
    links = await get_links(ctx)
    await message.answer(
        "💳 <b>پشتیبانی پرداخت</b>\nاگر پرداخت انجام شد اما اشتراک دریافت نکردید، شناسه‌ی سفارش را از بخش "
        "«🧾 سوابق خرید» کپی کرده و برای پشتیبانی بفرستید.",
        reply_markup=url_or_back(links["support"] or links["channel"], "🆘 ارتباط با پشتیبانی"),
        parse_mode="HTML",
    )
