"""/start, native command menu, and routing of the custom reply-keyboard buttons."""
from __future__ import annotations

import logging
from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton as B, InlineKeyboardMarkup as M, Message

from app.bot.handlers import customers, subscriptions
from app.bot.handlers import support as support_h
from app.bot.keyboards import reply as rk
from app.context import AppContext
from app.database import repositories as repo
from app.services import referral_service as refs
from app.services import settings_service as cfg
from app.services import wallet_service
from app.services.order_service import OrderError
from app.services.panel_client import PanelError
from app.utils.formatters import TEHRAN, esc, fmt_dt
from app.utils.security import is_admin

log = logging.getLogger(__name__)
router = Router(name="menu")        # commands: always win, clear FSM state
buttons = Router(name="menu_buttons")  # reply-keyboard labels

DEFAULT_WELCOME = (
    "👋 به Viva VPN خوش اومدی! 💛\n\n🌐 خرید و تمدید سرویس VPN\n⚡ اتصال پایدار و قیمت مناسب\n\n"
    "👇 برای خرید، تمدید یا دریافت راهنمایی، یکی از گزینه‌های زیر رو انتخاب کن.\n\n🛟 پشتیبانی: {support}"
)
DEFAULT_TUTORIAL = (
    "📘 <b>آموزش اتصال</b>\n\n۱. لینک اشتراک خود را از «📦 سرویس‌های شما» کپی کنید.\n"
    "۲. یک برنامه‌ی سازگار نصب کنید (اندروید: v2rayNG / Hiddify، iOS: Streisand / Hiddify، ویندوز: Hiddify / v2rayN).\n"
    "۳. در برنامه گزینه‌ی افزودن اشتراک از کلیپ‌بورد (Import from clipboard / Subscription) را بزنید.\n"
    "۴. پس از به‌روزرسانی اشتراک، سرور را انتخاب و وصل شوید.\n\nدر صورت مشکل «🧰 ابزار عیب‌یابی» یا «🆘 پشتیبانی» را بزنید."
)


async def support_handle(ctx: AppContext) -> str:
    async with ctx.session_factory() as s:
        v = (await cfg.get(s, "support_url")) or ctx.settings.support_url or cfg.DEFAULT_SUPPORT
    return cfg.display_handle(v)


async def send_welcome(bot: Bot, chat_id: int, ctx: AppContext) -> None:
    """Welcome message + the customer reply keyboard in the SAME message."""
    async with ctx.session_factory() as s:
        enabled = await cfg.get_bool(s, "welcome_enabled")
        text = (await cfg.get(s, "welcome_message")) or DEFAULT_WELCOME
        image = await cfg.get(s, "welcome_image")
    text = text.replace("{support}", await support_handle(ctx))
    kb = rk.customer_keyboard()
    if not enabled:
        await bot.send_message(chat_id, "🏠 منوی اصلی VIVA", reply_markup=kb)
        return
    try:
        if image:
            await bot.send_photo(chat_id, image, caption=text[:1024], parse_mode="HTML", reply_markup=kb)
        else:
            await bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
    except Exception:  # bad HTML / stale file_id in an admin-edited message: fall back, never leave the user stuck
        log.warning("welcome rendering failed; sending plain fallback")
        await bot.send_message(chat_id, text, reply_markup=kb)


# ---------------- /start ----------------
@router.message(Command("start"))
async def start(message: Message, command: CommandObject, ctx: AppContext, bot: Bot, state: FSMContext) -> None:
    await state.clear()
    u = message.from_user
    async with ctx.session_factory() as s, s.begin():
        customer, is_new = await refs.get_or_create_customer(s, u.id, u.username, u.first_name)
        await refs.note_referral_param(s, customer, is_new, refs.parse_start_param(command.args))
        banned = customer.is_banned
    if banned and not is_admin(u.id, ctx.settings.admin_ids):
        return await message.answer("⛔ دسترسی حساب شما محدود شده است. برای پیگیری با پشتیبانی تماس بگیرید.")
    if is_admin(u.id, ctx.settings.admin_ids):
        res_allowed = True
    else:
        res = await ctx.membership.check(u.id, fresh=True)
        res_allowed = res.allowed
        if not res_allowed:
            from app.bot.handlers.membership import send_membership_screen
            return await send_membership_screen(message, ctx, error=res.status in ("error", "misconfigured"))
    async with ctx.session_factory() as s, s.begin():
        customer = await repo.get_customer(s, u.id)
        if (await cfg.get_bool(s, "required_membership_enabled")) and not is_admin(u.id, ctx.settings.admin_ids):
            await ctx.membership.mark_verified(s, u.id)
        await refs.attribute_pending(s, customer)
    await send_welcome(bot, u.id, ctx)


@router.message(Command("menu"))
async def cmd_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("🏠 <b>منوی اصلی VIVA</b>\nاز کیبورد زیر یک گزینه انتخاب کنید 👇", reply_markup=rk.customer_keyboard(), parse_mode="HTML")


@router.callback_query(F.data == "menu")
async def menu_cb(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await cb.message.answer("🏠 <b>منوی اصلی VIVA</b>\nاز کیبورد زیر یک گزینه انتخاب کنید 👇", reply_markup=rk.customer_keyboard(), parse_mode="HTML")
    await cb.answer()


@router.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("انصراف داده شد.", reply_markup=rk.customer_keyboard())


# ---------------- section openers (used by both commands and buttons) ----------------
async def open_account(event: Message, ctx: AppContext) -> None:
    u = event.from_user
    async with ctx.session_factory() as s:
        c = await repo.get_customer(s, u.id)
    bal = c.wallet_balance if c else 0
    now = datetime.now(TEHRAN).strftime("%Y-%m-%d %H:%M")
    await event.answer(
        f"👤 <b>حساب کاربری</b>\n\n🆔 شناسه: <code>{u.id}</code>\n💰 موجودی کیف پول: {bal:,} تومان\n"
        f"🗓 تاریخ ثبت‌نام: {fmt_dt(c.created_at) if c else '—'}\n🕒 اکنون: {now}", parse_mode="HTML")


async def open_wallet(event: Message, ctx: AppContext) -> None:
    async with ctx.session_factory() as s:
        bal = await wallet_service.get_balance(s, event.from_user.id)
        txs = await wallet_service.history(s, event.from_user.id, limit=5)
    lines = [f"💰 <b>کیف پول</b>\nموجودی: {bal:,} تومان\n"]
    names = {"topup": "افزایش موجودی", "purchase": "خرید سرویس", "referral_commission": "پاداش معرفی", "referral_reversal": "اصلاح پاداش معرفی",
             "admin_adjust": "اصلاح مدیر", "refund": "بازگشت وجه"}
    for t in txs:
        lines.append(f"• {'➕' if t.amount > 0 else '➖'} {abs(t.amount):,} تومان — {names.get(t.kind, t.kind)} — {fmt_dt(t.created_at)}")
    await event.answer("\n".join(lines), parse_mode="HTML",
                       reply_markup=M(inline_keyboard=[[B(text="➕ افزایش موجودی", callback_data="topup:start")]]))


async def open_trial(event: Message, ctx: AppContext, bot: Bot) -> None:
    try:
        order = await ctx.orders.create_trial_order(event.from_user.id)
    except OrderError as exc:
        return await event.answer(str(exc))
    await event.answer("⏳ در حال ساخت سرویس تست شما…")
    await ctx.subscriptions.provision_order(order.id)


async def open_tutorial(event: Message, ctx: AppContext) -> None:
    async with ctx.session_factory() as s:
        text = (await cfg.get(s, "tutorial_text")) or DEFAULT_TUTORIAL
    await event.answer(text, parse_mode="HTML")


async def open_diag(event: Message, ctx: AppContext) -> None:
    await event.answer(
        "🧰 <b>ابزار عیب‌یابی</b>\n\n۱. ساعت و تاریخ گوشی را روی «خودکار» بگذارید.\n۲. اشتراک را در برنامه به‌روزرسانی (Update) کنید.\n"
        "۳. حجم و تاریخ انقضا را با «🔌 تست اتصال» بررسی کنید.\n۴. شبکه را عوض کنید (Wi‑Fi ↔ اینترنت همراه).\n"
        "۵. برنامه را ببندید و دوباره باز کنید یا سرور دیگری انتخاب کنید.\n۶. اگر حل نشد، «🆘 پشتیبانی» را بزنید.", parse_mode="HTML")


async def open_connection(event: Message, ctx: AppContext) -> None:
    async with ctx.session_factory() as s:
        subs = await repo.list_user_subscriptions(s, event.from_user.id, limit=5)
    if not subs:
        return await event.answer("📦 هنوز سرویسی ندارید؛ ابتدا «🛒 سفارش سرویس جدید» را بزنید.")
    lines = ["🔌 <b>نتیجه‌ی تست اتصال</b>\n"]
    gb = 1024 ** 3
    for sub in subs:
        try:
            u = await ctx.users.get_user(sub.panel_username)
        except PanelError:
            lines.append(f"• <code>{esc(sub.panel_username)}</code>: ⚠️ سرور موقتاً پاسخ نمی‌دهد؛ چند دقیقه بعد تکرار کنید.")
            continue
        limit = f"{u.data_limit / gb:.2f} GB" if u.data_limit else "نامحدود"
        lines.append(f"• <code>{esc(sub.panel_username)}</code>\n  وضعیت: {esc(u.status)} | مصرف: {u.used_traffic / gb:.2f} / {limit} | انقضا: {fmt_dt(sub.expires_at) if sub.expires_at else 'نامحدود'}")
    lines.append("\n✅ سرور VIVA در دسترس است.")
    await event.answer("\n".join(lines), parse_mode="HTML")


async def open_renew(event: Message, ctx: AppContext) -> None:
    await event.answer("🔁 <b>تمدید سرویس</b>\nتمدید خودکار هنوز فعال نشده است. برای تمدید، پلن مورد نظر را دوباره از «🛒 سفارش سرویس جدید» بخرید؛ "
                       "سرویس فعلی شما دست‌نخورده می‌ماند. برای کمک با پشتیبانی در تماس باشید.", parse_mode="HTML")


# ---------------- slash commands (native menu) ----------------
def _cmd(name, fn):
    @router.message(Command(name))
    async def _h(message: Message, ctx: AppContext, bot: Bot, state: FSMContext) -> None:
        await state.clear()
        await fn(message, ctx, bot)
    _h.__name__ = f"cmd_{name}"
    return _h


async def _buy(m, c, b): await customers.buy(m, c)
async def _subs(m, c, b): await subscriptions.my_subs(m, c)
async def _hist(m, c, b): await customers.history(m, c)
async def _support(m, c, b): await support_h.support(m, c)
async def _acct(m, c, b): await open_account(m, c)
async def _wallet(m, c, b): await open_wallet(m, c)
async def _trial(m, c, b): await open_trial(m, c, b)
async def _tut(m, c, b): await open_tutorial(m, c)
async def _diag(m, c, b): await open_diag(m, c)
async def _conn(m, c, b): await open_connection(m, c)
async def _renew(m, c, b): await open_renew(m, c)
async def _ref(m, c, b):
    from app.bot.handlers.referral import referral_home
    await referral_home(m, c)

for _n, _f in [("buy", _buy), ("renew", _renew), ("account", _acct), ("wallet", _wallet), ("subscriptions", _subs), ("trial", _trial),
               ("referral", _ref), ("tutorial", _tut), ("diagnostics", _diag), ("connection", _conn), ("support", _support)]:
    _cmd(_n, _f)


# ---------------- reply-keyboard buttons ----------------
def _button(label, fn):
    @buttons.message(F.text == label)
    async def _h(message: Message, ctx: AppContext, bot: Bot, state: FSMContext) -> None:
        if await state.get_state() is not None:
            await state.clear()          # pressing a menu label abandons a half-finished input flow
        await fn(message, ctx, bot, state)
    _h.__name__ = f"btn_{abs(hash(label))}"
    return _h


async def _b_buy(m, c, b, s): await customers.buy(m, c)
async def _b_trial(m, c, b, s): await open_trial(m, c, b)
async def _b_acct(m, c, b, s): await open_account(m, c)
async def _b_topup(m, c, b, s):
    from app.bot.handlers.wallet import begin_topup
    await begin_topup(m, c, s)
async def _b_subs(m, c, b, s): await subscriptions.my_subs(m, c)
async def _b_ref(m, c, b, s):
    from app.bot.handlers.referral import referral_home
    await referral_home(m, c)
async def _b_hist(m, c, b, s): await customers.history(m, c)
async def _b_tut(m, c, b, s): await open_tutorial(m, c)
async def _b_diag(m, c, b, s): await open_diag(m, c)
async def _b_conn(m, c, b, s):
    # "🔌 تست اتصال" exists on BOTH keyboards with the same text: administrators get the panel connection test
    if is_admin(m.from_user.id, c.settings.admin_ids):
        from app.bot.handlers import admin as admin_h
        return await admin_h.panel_test(m, c)
    await open_connection(m, c)
async def _b_support(m, c, b, s): await support_h.support(m, c)

for _l, _f in [(rk.BUY, _b_buy), (rk.TRIAL, _b_trial), (rk.ACCOUNT, _b_acct), (rk.TOPUP, _b_topup), (rk.SUBS, _b_subs),
               (rk.REFERRAL, _b_ref), (rk.HISTORY, _b_hist), (rk.TUTORIAL, _b_tut), (rk.DIAG, _b_diag), (rk.CONNECTION, _b_conn),
               (rk.SUPPORT, _b_support)]:
    _button(_l, _f)
