"""Admin reply-keyboard sections: membership, referral, trial, finance, users, broadcast, stats, settings."""
from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton as B, InlineKeyboardMarkup as M, Message
from sqlalchemy import func, select

from app.bot.handlers import admin as admin_h
from app.bot.helpers import show
from app.bot.keyboards import admin as kb
from app.bot.keyboards import reply as rk
from app.bot.middlewares.admin_guard import AdminGuard
from app.bot.states.admin_states import AdminInput
from app.context import AppContext
from app.database import repositories as repo
from app.database.models import Customer, Order, OrderStatus, ReferralCommission, Subscription, Topup, WalletTransaction
from app.services import referral_service as refs
from app.services import settings_service as cfg
from app.services import wallet_service
from app.utils.formatters import esc, fmt_dt
from app.utils.security import is_admin
from app.utils.validators import to_ascii_digits

log = logging.getLogger(__name__)
router = Router(name="admin_ext")
router.message.middleware(AdminGuard())
router.callback_query.middleware(AdminGuard())
PAGE = 8
BACK = [B(text="⬅️ پنل مدیریت", callback_data="adm:menu")]


def _mk(rows): return M(inline_keyboard=rows)
def _set(label, key): return [B(text=label, callback_data=f"adm:set:{key}")]


# ---------- screens ----------
async def membership_screen(event, ctx):
    async with ctx.session_factory() as s:
        c = await ctx.membership.config(s)
        last = await cfg.get(s, "membership_last_checked_at")
    ref, _ = await ctx.membership.chat_ref()
    text = (f"🔒 <b>تنظیمات عضویت اجباری</b>\n\nوضعیت: {'🟢 فعال' if c['enabled'] else '🔴 غیرفعال'}\nکانال: <code>{esc(ref or '—')}</code>\n"
            f"لینک: {esc(c['url'])}\nآخرین بررسی موفق: {esc(last or '—')}\n\n"
            "⚠️ ربات باید در کانال <b>ادمین</b> باشد. فعال‌سازی فقط پس از تأیید دسترسی انجام می‌شود و در صورت خطا هیچ‌کس عبور داده نمی‌شود.")
    rows = [[B(text="⛔ غیرفعال‌سازی عضویت اجباری" if c["enabled"] else "✅ فعال‌سازی عضویت اجباری", callback_data="adm:mem_toggle")],
            _set("📢 تنظیم کانال اصلی", "required_channel_id"), _set("🔗 تنظیم لینک عضویت", "required_channel_url"),
            [B(text="🛡 بررسی دسترسی ربات به کانال", callback_data="adm:mem_check")], BACK]
    await show(event, text, _mk(rows))


async def referral_screen(event, ctx):
    async with ctx.session_factory() as s:
        on, pct = await cfg.get_bool(s, "referral_enabled"), await cfg.get_int(s, "referral_commission_percent", 10)
        rate = await cfg.get(s, "stars_to_toman_rate")
    text = (f"🤝 <b>مدیریت سیستم معرفی</b>\nوضعیت: {'🟢 روشن' if on else '🔴 خاموش'}\nدرصد پاداش فعلی: {pct}٪ (پیش‌فرض ۱۰٪؛ فقط روی سفارش‌های جدید اثر دارد)\n"
            f"نرخ هر Star به تومان: {esc(rate or 'تنظیم نشده')}")
    rows = [[B(text="⛔ خاموش کردن" if on else "✅ روشن کردن", callback_data="adm:toggle:referral_enabled")],
            _set("✏️ تغییر درصد پاداش", "referral_commission_percent"), _set("💱 نرخ Stars به تومان", "stars_to_toman_rate"),
            [B(text="📈 مشاهده تمام معرفی‌ها", callback_data="adm:ref_all:0"), B(text="🔎 جستجوی معرف", callback_data="adm:ref_search")],
            [B(text="💸 پاداش‌های پرداخت‌شده", callback_data="adm:ref_paid:0"), B(text="⏳ پاداش‌های در انتظار", callback_data="adm:ref_pending:0")],
            [B(text="🔄 پردازش پاداش‌های در انتظار", callback_data="adm:ref_settle")],
            [B(text="📊 گزارش مالی معرفی‌ها", callback_data="adm:ref_fin"), B(text="🧾 تاریخچه اصلاح‌ها", callback_data="adm:ref_rev:0")],
            _set("📝 شرایط سیستم معرفی", "referral_terms"), BACK]
    await show(event, text, _mk(rows))


async def trial_screen(event, ctx):
    async with ctx.session_factory() as s:
        on = await cfg.get_bool(s, "trial_enabled")
        gb, days, gids = await cfg.get(s, "trial_traffic_gb"), await cfg.get(s, "trial_days"), await cfg.get(s, "trial_group_ids")
        used = (await s.execute(select(func.count(Customer.id)).where(Customer.trial_used_at.is_not(None)))).scalar_one()
    text = f"🧪 <b>مدیریت سرویس تست</b>\nوضعیت: {'🟢 فعال' if on else '🔴 غیرفعال'}\nحجم: {gb} GB | مدت: {days} روز\nگروه‌ها: {esc(gids or '—')}\nتعداد استفاده‌شده: {used}\nهر مشتری فقط یک‌بار می‌تواند تست بگیرد."
    rows = [[B(text="⛔ غیرفعال کردن" if on else "✅ فعال کردن", callback_data="adm:toggle:trial_enabled")],
            _set("📊 حجم", "trial_traffic_gb"), _set("⏰ مدت (روز)", "trial_days"), _set("👥 گروه‌ها", "trial_group_ids"), BACK]
    await show(event, text, _mk(rows))


async def finance_screen(event, ctx):
    async with ctx.session_factory() as s:
        wallets = (await s.execute(select(func.coalesce(func.sum(Customer.wallet_balance), 0)))).scalar_one()
        pend = (await s.execute(select(func.count(Topup.id)).where(Topup.status == "awaiting_review"))).scalar_one()
        card = await cfg.get(s, "card_number")
    text = f"💰 <b>مالی و حسابداری</b>\nمجموع موجودی کیف پول‌ها: {int(wallets):,} تومان\nرسیدهای در انتظار بررسی: {pend}\nکارت: {esc(card or 'تنظیم نشده')}"
    rows = [[B(text="📊 گزارش فروش", callback_data="adm:report")], [B(text="🧾 رسیدهای در انتظار", callback_data="adm:topups")],
            _set("💳 شماره کارت", "card_number"), _set("👤 نام صاحب کارت", "card_holder"),
            _set("⬇️ حداقل شارژ", "topup_min_toman"), _set("⬆️ حداکثر شارژ", "topup_max_toman"), _set("💱 نرخ Stars به تومان", "stars_to_toman_rate"), BACK]
    await show(event, text, _mk(rows))


async def stats_screen(event, ctx):
    async with ctx.session_factory() as s:
        n = await repo.count_customers(s)
        ver = (await s.execute(select(func.count(Customer.id)).where(Customer.membership_verified.is_(True)))).scalar_one()
        subs = (await s.execute(select(func.count(Subscription.id)))).scalar_one()
        delivered = await repo.count_orders(s, OrderStatus.DELIVERED)
        failed = await repo.count_orders(s, OrderStatus.DELIVERY_FAILED)
        refd = (await s.execute(select(func.count(Customer.id)).where(Customer.referred_by_user_id.is_not(None)))).scalar_one()
    await show(event, f"📊 <b>آمار ربات</b>\n👥 مشتریان: {n}\n✅ عضویت تأییدشده: {ver}\n📦 اشتراک‌های ساخته‌شده: {subs}\n🎉 سفارش تحویل‌شده: {delivered}\n⚠️ خطای تحویل: {failed}\n🤝 معرفی‌شده‌ها: {refd}", _mk([BACK]))


async def settings_screen(event, ctx):
    async with ctx.session_factory() as s:
        en = await cfg.get_bool(s, "welcome_enabled")
    await show(event, "⚙️ <b>تنظیمات ربات</b>", kb.links_menu(en))


async def users_screen(event, ctx):
    await show(event, "👥 <b>کاربران و نمایندگان</b>\nجستجوی کاربر با شناسه‌ی عددی تلگرام.\n(مدیریت نمایندگان هنوز پیاده‌سازی نشده است.)",
               _mk([[B(text="🔎 جستجوی کاربر", callback_data="adm:user_search")], BACK]))


async def to_customer_menu(message: Message, ctx: AppContext) -> None:
    await message.answer("🟢 منوی اصلی مشتری", reply_markup=rk.customer_keyboard())


# ---------- admin reply-keyboard routing ----------
def _admin_button(label, fn):
    @router.message(F.text == label)
    async def _h(message: Message, ctx: AppContext, bot: Bot, state: FSMContext) -> None:
        await state.clear()
        await fn(message, ctx, bot)
    _h.__name__ = f"abtn_{abs(hash(label))}"


async def _sales(m, c, b): await show(m, "🛒 <b>مدیریت فروش و سرویس‌ها</b>", kb.admin_menu())
async def _diag(m, c, b): await admin_h.diag(m, c, b)
async def _conn(m, c, b): await admin_h.panel_test(m, c)
async def _back(m, c, b): await to_customer_menu(m, c)
async def _stats(m, c, b): await stats_screen(m, c)
async def _fin(m, c, b): await finance_screen(m, c)
async def _users(m, c, b): await users_screen(m, c)
async def _sett(m, c, b): await settings_screen(m, c)
async def _ref(m, c, b): await referral_screen(m, c)
async def _trial(m, c, b): await trial_screen(m, c)
async def _mem(m, c, b): await membership_screen(m, c)

for _l, _f in [(rk.A_SALES, _sales), (rk.A_USERS, _users), (rk.A_FINANCE, _fin), (rk.A_STATS, _stats), (rk.A_SETTINGS, _sett),
               (rk.A_REFERRAL, _ref), (rk.A_TRIAL, _trial), (rk.A_MEMBERSHIP, _mem), (rk.A_DIAG, _diag), (rk.A_CONN, _conn), (rk.A_BACK, _back)]:
    _admin_button(_l, _f)


@router.message(F.text == rk.A_BROADCAST)
async def broadcast_start(message: Message, state: FSMContext) -> None:
    await state.set_state(AdminInput.broadcast_text)
    await message.answer("📣 متن پیام همگانی را بفرستید (برای انصراف /cancel). پیام برای همه‌ی مشتریان غیرمسدود ارسال می‌شود.")


@router.message(StateFilter(AdminInput.broadcast_text), F.text)
async def broadcast_preview(message: Message, state: FSMContext) -> None:
    await state.update_data(text=message.text)
    await message.answer("پیش‌نمایش:\n\n" + message.text, reply_markup=_mk([[B(text="✅ ارسال برای همه", callback_data="adm:bc_go"), B(text="❌ انصراف", callback_data="adm:menu")]]))


@router.callback_query(F.data == "adm:bc_go")
async def broadcast_go(cb: CallbackQuery, ctx: AppContext, bot: Bot, state: FSMContext) -> None:
    text = (await state.get_data()).get("text")
    await state.clear()
    if not text:
        return await cb.answer("متنی برای ارسال نیست.", show_alert=True)
    await cb.answer("ارسال شروع شد…")
    async with ctx.session_factory() as s:
        ids = list((await s.execute(select(Customer.telegram_id).where(Customer.is_banned.is_(False)))).scalars())
    ok = fail = 0
    for uid in ids:
        try:
            await bot.send_message(uid, text)
            ok += 1
        except TelegramAPIError:
            fail += 1
        await asyncio.sleep(0.05)   # stay far below Telegram's broadcast rate limits
    async with ctx.session_factory() as s, s.begin():
        await repo.audit(s, cb.from_user.id, "broadcast", f"ok={ok} fail={fail}")
    await cb.message.answer(f"📣 ارسال پایان یافت. موفق: {ok} | ناموفق: {fail}")


# ---------- generic toggles ----------
@router.callback_query(F.data.regexp(r"^adm:toggle:(welcome_enabled|referral_enabled|trial_enabled)$"))
async def toggle(cb: CallbackQuery, ctx: AppContext) -> None:
    key = cb.data.split(":")[2]
    async with ctx.session_factory() as s, s.begin():
        new = "0" if await cfg.get_bool(s, key) else "1"
        await cfg.set_(s, key, new)
        await repo.audit(s, cb.from_user.id, f"toggle:{key}", new)
    await {"welcome_enabled": settings_screen, "referral_enabled": referral_screen, "trial_enabled": trial_screen}[key](cb, ctx)


@router.callback_query(F.data == "adm:welcome_image")
async def welcome_image_ask(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminInput.welcome_image)
    await show(cb, "🖼 عکس خوش‌آمد را بفرستید (برای حذف تصویر: <code>-</code>).", _mk([BACK]))


@router.message(StateFilter(AdminInput.welcome_image))
async def welcome_image_set(message: Message, ctx: AppContext, state: FSMContext) -> None:
    if message.photo:
        val = message.photo[-1].file_id
    elif message.text and message.text.strip() == "-":
        val = ""
    else:
        return await message.answer("یک عکس بفرستید یا «-» برای حذف.")
    async with ctx.session_factory() as s, s.begin():
        await cfg.set_(s, "welcome_image", val)
        await repo.audit(s, message.from_user.id, "welcome_image", "set" if val else "cleared")
    await state.clear()
    await message.answer("✅ ذخیره شد.")


# ---------- membership ----------
@router.callback_query(F.data == "adm:mem_check")
async def mem_check(cb: CallbackQuery, ctx: AppContext) -> None:
    ok, msg = await ctx.membership.check_bot_access()
    await show(cb, ("✅ " if ok else "❌ ") + esc(msg), _mk([[B(text="⬅️ عضویت اجباری", callback_data="adm:mem")]]))


@router.callback_query(F.data == "adm:mem")
async def mem_back(cb: CallbackQuery, ctx: AppContext) -> None:
    await membership_screen(cb, ctx)


@router.callback_query(F.data == "adm:mem_toggle")
async def mem_toggle(cb: CallbackQuery, ctx: AppContext) -> None:
    async with ctx.session_factory() as s:
        on = await cfg.get_bool(s, "required_membership_enabled")
    if not on:
        ok, msg = await ctx.membership.check_bot_access()     # never enable blindly
        if not ok:
            return await cb.answer("فعال‌سازی انجام نشد: " + msg, show_alert=True)
    async with ctx.session_factory() as s, s.begin():
        await cfg.set_(s, "required_membership_enabled", "0" if on else "1")
        await repo.audit(s, cb.from_user.id, "membership_enforcement", "off" if on else "on")
    await membership_screen(cb, ctx)


# ---------- referral admin ----------
def _pager(prefix, page, has_next):
    nav = []
    if page > 0:
        nav.append(B(text="◀️", callback_data=f"{prefix}:{page - 1}"))
    if has_next:
        nav.append(B(text="▶️", callback_data=f"{prefix}:{page + 1}"))
    return nav


@router.callback_query(F.data.regexp(r"^adm:ref_all:\d+$"))
async def ref_all(cb: CallbackQuery, ctx: AppContext) -> None:
    page = int(cb.data.split(":")[2])
    async with ctx.session_factory() as s:
        rows = (await s.execute(select(Customer.referred_by_user_id, func.count(Customer.id)).where(Customer.referred_by_user_id.is_not(None))
                                .group_by(Customer.referred_by_user_id).order_by(func.count(Customer.id).desc()).limit(PAGE + 1).offset(page * PAGE))).all()
    lines = ["📈 <b>معرفی‌ها</b> (معرف ← تعداد)\n"] + [f"<code>{r}</code> ← {n}" for r, n in rows[:PAGE]] + ([] if rows else ["—"])
    await show(cb, "\n".join(lines), _mk([_pager("adm:ref_all", page, len(rows) > PAGE), [B(text="⬅️ معرفی", callback_data="adm:ref_home")]]))


@router.callback_query(F.data == "adm:ref_home")
async def ref_home(cb: CallbackQuery, ctx: AppContext) -> None:
    await referral_screen(cb, ctx)


async def _commission_list(cb, ctx, statuses, title, prefix):
    page = int(cb.data.split(":")[2])
    async with ctx.session_factory() as s:
        rows = (await s.execute(select(ReferralCommission).where(ReferralCommission.status.in_(statuses)).order_by(ReferralCommission.id.desc())
                                .limit(PAGE + 1).offset(page * PAGE))).scalars().all()
    lines = [f"<b>{title}</b>\n"]
    for r in rows[:PAGE]:
        lines.append(f"سفارش #{r.order_id} | معرف <code>{r.referrer_telegram_id}</code> ← <code>{r.referred_telegram_id}</code> | {r.commission_amount_toman:,} ت | {r.status}"
                     + (f" | برگشت {r.reversed_toman:,}" if r.reversed_toman else "") + (f" | {esc(r.reversal_reason)}" if r.reversal_reason else ""))
    if not rows:
        lines.append("—")
    await show(cb, "\n".join(lines), _mk([_pager(prefix, page, len(rows) > PAGE), [B(text="⬅️ معرفی", callback_data="adm:ref_home")]]))


@router.callback_query(F.data.regexp(r"^adm:ref_paid:\d+$"))
async def ref_paid(cb: CallbackQuery, ctx: AppContext): await _commission_list(cb, ctx, ["CREDITED"], "💸 پاداش‌های پرداخت‌شده", "adm:ref_paid")


@router.callback_query(F.data.regexp(r"^adm:ref_pending:\d+$"))
async def ref_pending(cb: CallbackQuery, ctx: AppContext): await _commission_list(cb, ctx, ["PENDING"], "⏳ پاداش‌های در انتظار", "adm:ref_pending")


@router.callback_query(F.data.regexp(r"^adm:ref_rev:\d+$"))
async def ref_rev(cb: CallbackQuery, ctx: AppContext): await _commission_list(cb, ctx, ["REVERSED", "RECOVERY_PENDING", "PARTIALLY_REVERSED"], "🧾 تاریخچه اصلاح پاداش‌ها", "adm:ref_rev")


@router.callback_query(F.data == "adm:ref_settle")
async def ref_settle(cb: CallbackQuery, ctx: AppContext) -> None:
    n = await ctx.referral.settle_pending()
    async with ctx.session_factory() as s, s.begin():
        await repo.audit(s, cb.from_user.id, "referral_settle_pending", str(n))
    await cb.answer(f"{n} پاداش در انتظار تسویه شد.", show_alert=True)


@router.callback_query(F.data == "adm:ref_fin")
async def ref_fin(cb: CallbackQuery, ctx: AppContext) -> None:
    async with ctx.session_factory() as s:
        def total(*st, col=ReferralCommission.commission_amount_toman):
            return select(func.coalesce(func.sum(col), 0), func.count(ReferralCommission.id)).where(ReferralCommission.status.in_(st))
        cred = (await s.execute(total("CREDITED", "RECOVERY_PENDING", "REVERSED"))).one()
        pend = (await s.execute(total("PENDING"))).one()
        rev = (await s.execute(total("REVERSED", "RECOVERY_PENDING", col=ReferralCommission.reversed_toman))).one()
        debt = (await s.execute(select(func.coalesce(func.sum(Customer.referral_recovery_due), 0)))).scalar_one()
        elig = (await s.execute(select(func.coalesce(func.sum(ReferralCommission.eligible_amount_toman), 0)))).scalar_one()
    await show(cb, f"📊 <b>گزارش مالی معرفی‌ها</b>\nخریدهای مشمول: {int(elig):,} تومان\nپاداش ایجادشده: {int(cred[0]):,} تومان ({cred[1]} مورد)\nدر انتظار: {int(pend[0]):,} ({pend[1]})\n"
                "برگشت‌خورده: " f"{int(rev[0]):,}\nبدهی بازیابی از معرف‌ها: {int(debt):,} تومان", _mk([[B(text="⬅️ معرفی", callback_data="adm:ref_home")]]))


@router.callback_query(F.data == "adm:ref_search")
async def ref_search_ask(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminInput.ref_search)
    await show(cb, "شناسه‌ی عددی تلگرام معرف را بفرستید:", _mk([BACK]))


@router.message(StateFilter(AdminInput.ref_search), F.text)
async def ref_search(message: Message, ctx: AppContext, state: FSMContext) -> None:
    raw = to_ascii_digits(message.text)
    if not raw.isdigit():
        return await message.answer("شناسه باید عدد باشد.")
    await state.clear()
    uid = int(raw)
    async with ctx.session_factory() as s:
        c = await repo.get_customer(s, uid)
        if c is None:
            return await message.answer("کاربری با این شناسه پیدا نشد.")
        st = await refs.stats(s, uid)
        elig = (await s.execute(select(func.coalesce(func.sum(ReferralCommission.eligible_amount_toman), 0)).where(ReferralCommission.referrer_telegram_id == uid))).scalar_one()
        rev = (await s.execute(select(func.coalesce(func.sum(ReferralCommission.reversed_toman), 0)).where(ReferralCommission.referrer_telegram_id == uid))).scalar_one()
    await message.answer(f"🔎 معرف <code>{uid}</code> @{esc(c.username or '—')}\nکل دعوت‌شده‌ها: {st['count']}\nتبدیل‌شده به خریدار: {st['buyers']}\n"
                         f"خریدهای مشمول: {int(elig):,} تومان\nپاداش واریزشده (خالص): {st['credited']:,}\nدر انتظار: {st['pending']:,}\nبرگشت‌خورده: {int(rev):,}\n"
                         f"بدهی بازیابی: {c.referral_recovery_due:,}", parse_mode="HTML")


# ---------- top-ups list ----------
@router.callback_query(F.data == "adm:topups")
async def topups(cb: CallbackQuery, ctx: AppContext, bot: Bot) -> None:
    async with ctx.session_factory() as s:
        rows = (await s.execute(select(Topup).where(Topup.status == "awaiting_review").order_by(Topup.id).limit(10))).scalars().all()
    await cb.answer()
    if not rows:
        return await cb.message.answer("رسید در انتظاری نیست.")
    for t in rows:
        kbd = _mk([[B(text="✅ تأیید", callback_data=f"top:ok:{t.id}"), B(text="❌ رد", callback_data=f"top:no:{t.id}")]])
        try:
            await bot.send_photo(cb.from_user.id, t.receipt_file_id, caption=f"کاربر <code>{t.telegram_user_id}</code> | {t.amount_toman:,} تومان | {t.public_id}", parse_mode="HTML", reply_markup=kbd)
        except TelegramAPIError:
            await cb.message.answer(f"رسید {t.public_id} قابل نمایش نیست.", reply_markup=kbd)


# ---------- users ----------
@router.callback_query(F.data == "adm:user_search")
async def user_search_ask(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminInput.user_search)
    await show(cb, "شناسه‌ی عددی تلگرام کاربر را بفرستید:", _mk([BACK]))


def _user_kb(c: Customer) -> M:
    uid = c.telegram_id
    return _mk([[B(text="🟢 رفع محدودیت" if c.is_banned else "⛔ محدود کردن", callback_data=f"adm:ban:{uid}")],
                [B(text="💰 تغییر موجودی", callback_data=f"adm:wadj:{uid}")], BACK])


async def _user_text(s, c: Customer) -> str:
    n = await repo.count_orders(s)
    return (f"👤 <code>{c.telegram_id}</code> @{esc(c.username or '—')} {esc(c.first_name or '')}\nثبت‌نام: {fmt_dt(c.created_at)}\nکیف پول: {c.wallet_balance:,} تومان\n"
            f"وضعیت: {'⛔ محدود' if c.is_banned else '🟢 عادی'}\nعضویت تأییدشده: {'بله' if c.membership_verified else 'خیر'}\nمعرف: {c.referred_by_user_id or '—'}\nتست: {'استفاده شده' if c.trial_used_at else 'استفاده نشده'}")


@router.message(StateFilter(AdminInput.user_search), F.text)
async def user_search(message: Message, ctx: AppContext, state: FSMContext) -> None:
    raw = to_ascii_digits(message.text)
    if not raw.isdigit():
        return await message.answer("شناسه باید عدد باشد.")
    await state.clear()
    async with ctx.session_factory() as s:
        c = await repo.get_customer(s, int(raw))
        if c is None:
            return await message.answer("کاربری با این شناسه پیدا نشد.")
        text = await _user_text(s, c)
    await message.answer(text, reply_markup=_user_kb(c), parse_mode="HTML")


@router.callback_query(F.data.regexp(r"^adm:ban:\d+$"))
async def ban_toggle(cb: CallbackQuery, ctx: AppContext) -> None:
    uid = int(cb.data.split(":")[2])
    if is_admin(uid, ctx.settings.admin_ids):
        return await cb.answer("ادمین را نمی‌توان محدود کرد.", show_alert=True)
    async with ctx.session_factory() as s, s.begin():
        c = await repo.get_customer(s, uid)
        c.is_banned = not c.is_banned
        await repo.audit(s, cb.from_user.id, "ban" if c.is_banned else "unban", str(uid))
        text = await _user_text(s, c)
    await show(cb, text, _user_kb(c))


@router.callback_query(F.data.regexp(r"^adm:wadj:\d+$"))
async def wadj_ask(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminInput.wallet_adjust)
    await state.update_data(uid=int(cb.data.split(":")[2]))
    await show(cb, "مبلغ را به تومان بفرستید (مثبت = افزایش، منفی = کاهش، مثلاً <code>-5000</code>):", _mk([BACK]))


@router.message(StateFilter(AdminInput.wallet_adjust), F.text)
async def wadj(message: Message, ctx: AppContext, state: FSMContext) -> None:
    raw = to_ascii_digits(message.text).replace("−", "-")
    try:
        amount = int(raw)
    except ValueError:
        return await message.answer("عدد صحیح بفرستید.")
    if amount == 0 or abs(amount) > 100_000_000:
        return await message.answer("مبلغ نامعتبر است.")
    uid = (await state.get_data())["uid"]
    await state.clear()
    async with ctx.session_factory() as s, s.begin():
        key = f"adj:{uid}:{message.message_id}:{message.from_user.id}"
        res = await wallet_service.apply(s, uid, amount, "admin_adjust", key, note=f"by {message.from_user.id}")
        await repo.audit(s, message.from_user.id, "wallet_adjust", f"{uid} {amount} -> {res.status}")
    await message.answer("✅ انجام شد. موجودی جدید: " + f"{res.balance:,}" if res.status == "ok" else "❌ موجودی کافی نیست.")


@router.callback_query(F.data.regexp(r"^adm:wrefund:[a-z0-9]+$"))
async def wallet_refund(cb: CallbackQuery, ctx: AppContext, bot: Bot) -> None:
    from sqlalchemy import update
    pid = cb.data.split(":")[2]
    async with ctx.session_factory() as s, s.begin():
        o = await repo.get_order_by_public_id(s, pid)
        if o is None or o.payment_method != "wallet" or await repo.get_subscription_for_order(s, o.id):
            return await cb.answer("بازگشت وجه برای این سفارش مجاز نیست.", show_alert=True)
        res = await s.execute(update(Order).where(Order.id == o.id, Order.status.in_([OrderStatus.PAID, OrderStatus.DELIVERY_FAILED]))
                              .values(status=OrderStatus.REFUNDED))
        if res.rowcount != 1:
            return await cb.answer("وضعیت سفارش اجازه نمی‌دهد.", show_alert=True)
        r = await wallet_service.apply(s, o.telegram_user_id, int(o.amount), "refund", f"orderrefund:{o.id}", reference=o.public_order_id)
        await repo.audit(s, cb.from_user.id, "wallet_refund", f"{pid} {o.amount}")
        uid, amount, oid = o.telegram_user_id, o.amount, o.id
    if ctx.referral:
        await ctx.referral.reverse_for_order(oid, "wallet order refunded")
    await cb.answer("بازگشت وجه انجام شد ✅", show_alert=True)
    try:
        await bot.send_message(uid, f"↩️ {amount:,} تومان به کیف پول شما بازگردانده شد.")
    except TelegramAPIError:
        pass
