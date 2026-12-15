from __future__ import annotations

from datetime import datetime, timezone

from aiogram import F, Router
from aiogram.types import CallbackQuery

from app.bot.helpers import show
from app.bot.keyboards.main import back_to_menu
from app.bot.keyboards.plans import sub_detail, subs_list
from app.context import AppContext
from app.database import repositories as repo
from app.utils.formatters import aware, esc, fmt_dt, fmt_traffic

router = Router(name="subscriptions")
GB = 1024 ** 3


def sub_status(sub) -> str:
    exp = aware(sub.expires_at)
    if sub.status != "active":
        return "⛔ غیرفعال"
    if exp is not None and exp < datetime.now(timezone.utc):
        return "⌛ منقضی شده"
    return "🟢 فعال"


@router.callback_query(F.data == "subs")
async def my_subs(cb: CallbackQuery, ctx: AppContext) -> None:
    async with ctx.session_factory() as session:
        subs = await repo.list_user_subscriptions(session, cb.from_user.id)  # only the caller's rows
    if not subs:
        return await show(cb, "📦 هنوز اشتراکی ندارید.", back_to_menu())
    await show(cb, "📦 <b>اشتراک‌های شما</b>\nیکی را برای مشاهده‌ی جزئیات و لینک انتخاب کنید:", subs_list(subs))


@router.callback_query(F.data.regexp(r"^sub:\d+$"))
async def sub_view(cb: CallbackQuery, ctx: AppContext) -> None:
    sub_id = int(cb.data.split(":")[1])
    async with ctx.session_factory() as session:
        sub = await repo.get_user_subscription(session, sub_id, cb.from_user.id)  # ownership check
        if sub is None:
            return await cb.answer("اشتراک پیدا نشد.", show_alert=True)
        order = await repo.get_order(session, sub.order_id)
    url = ctx.subscriptions.decrypt_url(sub)
    plan_name = (order.plan_snapshot or {}).get("name", "VIVA") if order else "VIVA"
    text = (
        f"📦 <b>{esc(plan_name)}</b>\n\n"
        f"👤 نام کاربری: <code>{esc(sub.panel_username)}</code>\n"
        f"📊 حجم: {fmt_traffic(round(sub.traffic_limit / GB, 2)) if sub.traffic_limit else 'نامحدود'}\n"
        f"⏰ انقضا: {fmt_dt(sub.expires_at) if sub.expires_at else 'نامحدود'}\n"
        f"وضعیت: {sub_status(sub)}\n\n"
        f"🔗 لینک اشتراک:\n<code>{esc(url)}</code>"
    )
    await show(cb, text, sub_detail(url))
