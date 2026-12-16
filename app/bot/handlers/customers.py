from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery, LabeledPrice

from app.bot.helpers import show
from app.bot.keyboards.main import back_to_menu
from app.bot.keyboards.plans import plan_detail, plans_for_customer
from app.context import AppContext
from app.database import repositories as repo
from app.database.models import Plan
from app.services.notification_service import safe_call
from app.services.order_service import OrderError
from app.services.payment_service import invoice_kwargs
from app.utils.security import is_admin
from app.utils.formatters import esc, fmt_dt, fmt_duration, fmt_price, fmt_traffic, status_label

log = logging.getLogger(__name__)
router = Router(name="customers")


def plan_card(plan: Plan, group_names: dict[int, str], available: bool) -> str:
    groups = "، ".join(group_names.get(g, f"گروه #{g}") for g in (plan.panel_group_ids or [])) or "—"
    desc = f"\n{esc(plan.description)}" if plan.description else ""
    return (
        f"┌──────────────────────┐\n<b>{esc(plan.name)}</b>\n"
        f"حجم: {fmt_traffic(plan.traffic_gb)}\n"
        f"مدت: {fmt_duration(plan.duration_days)}\n"
        f"قیمت: {fmt_price(plan.price_stars)}" + (f" | {plan.price_toman:,} تومان" if plan.price_toman else "") + "\n"
        f"گروه EMAD: {esc(groups)}\n"
        f"وضعیت: {'موجود ✅' if available else 'ناموجود ⛔'}\n"
        f"└──────────────────────┘{desc}"
    )


@router.callback_query(F.data == "buy")
async def buy(cb: CallbackQuery, ctx: AppContext) -> None:
    async with ctx.session_factory() as session:
        plans = await repo.list_plans(session, active_only=True)
        enabled, maintenance = await ctx.orders.sales_state(session)
    if is_admin(cb.from_user.id, ctx.settings.admin_ids):
        enabled, maintenance = True, False  # admins can test-buy while the store is closed
    if maintenance:
        return await show(cb, "🛠️ ربات در حال به‌روزرسانی است. کمی بعد دوباره سر بزنید.", back_to_menu())
    if not enabled:
        return await show(cb, "⛔ فروش موقتاً متوقف است.", back_to_menu())
    plans = [p for p in plans if p.panel_group_ids]
    if not plans:
        return await show(cb, "هنوز پلنی برای فروش فعال نشده است.", back_to_menu())
    await show(cb, "🛒 <b>اشتراک مورد نظر خود را انتخاب کنید:</b>", plans_for_customer(plans))


@router.callback_query(F.data.regexp(r"^plan:\d+$"))
async def plan_view(cb: CallbackQuery, ctx: AppContext) -> None:
    plan_id = int(cb.data.split(":")[1])
    async with ctx.session_factory() as session:
        plan = await repo.get_plan(session, plan_id)
        enabled, maintenance = await ctx.orders.sales_state(session)
    if plan is None or not plan.is_active:
        return await cb.answer("این پلن دیگر موجود نیست.", show_alert=True)
    if is_admin(cb.from_user.id, ctx.settings.admin_ids):
        enabled, maintenance = True, False
    names = await ctx.groups.names()
    await show(cb, plan_card(plan, names, enabled and not maintenance), plan_detail(plan.id, bool(plan.price_toman)))


@router.callback_query(F.data.regexp(r"^buy:\d+$"))
async def confirm_purchase(cb: CallbackQuery, ctx: AppContext, bot: Bot) -> None:
    plan_id = int(cb.data.split(":")[1])
    u = cb.from_user
    async with ctx.session_factory() as session, session.begin():
        await repo.upsert_customer(session, u.id, u.username, u.first_name)
    try:
        order = await ctx.orders.create_order(u.id, plan_id, bypass_sales_gate=is_admin(u.id, ctx.settings.admin_ids))
    except OrderError as exc:
        return await cb.answer(str(exc), show_alert=True)
    kw = invoice_kwargs(order)
    kw["prices"] = [LabeledPrice(**p) for p in kw["prices"]]
    try:
        await safe_call(lambda: bot.send_invoice(chat_id=u.id, **kw))
    except Exception:
        log.exception("send_invoice failed order=%s", order.public_order_id)
        return await cb.answer("خطا در ساخت فاکتور. لطفاً دوباره تلاش کنید.", show_alert=True)
    await cb.answer("فاکتور ارسال شد ✅")


@router.callback_query(F.data == "hist")
async def history(cb: CallbackQuery, ctx: AppContext) -> None:
    async with ctx.session_factory() as session:
        orders = await repo.list_orders(session, user_id=cb.from_user.id, limit=10)
    if not orders:
        return await show(cb, "🧾 هنوز سفارشی ثبت نکرده‌اید.", back_to_menu())
    lines = ["🧾 <b>سوابق خرید</b> (۱۰ مورد آخر)\n"]
    for o in orders:
        lines.append(
            f"• <code>{esc(o.public_order_id)}</code> — {esc(o.plan_snapshot.get('name', ''))}\n"
            f"  {fmt_price(o.amount)} | {status_label(o.status)} | {fmt_dt(o.created_at)}"
        )
    await show(cb, "\n".join(lines), back_to_menu())
