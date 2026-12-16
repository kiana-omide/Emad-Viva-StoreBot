from __future__ import annotations

from urllib.parse import quote

from aiogram import F, Router
from aiogram.types import CallbackQuery, CopyTextButton, InlineKeyboardButton as B, InlineKeyboardMarkup as M, Message
from sqlalchemy import select

from app.bot.helpers import show
from app.context import AppContext
from app.database import repositories as repo
from app.database.models import Customer, ReferralCommission
from app.services import referral_service as refs
from app.services import settings_service as cfg
from app.utils.formatters import esc, fmt_dt

router = Router(name="referral")
PAGE = 5


async def _link(ctx: AppContext, code: str) -> str:
    return refs.referral_link(ctx.bot_username or ctx.settings.public_bot_username, code)   # username from getMe


def _name(c: Customer) -> str:
    return esc(c.first_name or (f"@{c.username}" if c.username else f"کاربر {str(c.telegram_id)[-4:]}"))   # no private data


async def referral_home(event: Message | CallbackQuery, ctx: AppContext) -> None:
    uid = event.from_user.id
    async with ctx.session_factory() as s:
        if not await cfg.get_bool(s, "referral_enabled"):
            return await show(event, "🤝 سیستم دعوت دوستان در حال حاضر غیرفعال است.", None)
        c = await repo.get_customer(s, uid)
        st = await refs.stats(s, uid)
        percent = await cfg.get_int(s, "referral_commission_percent", 10)
        terms = await cfg.get(s, "referral_terms")
    if c is None or not c.referral_code:
        async with ctx.session_factory() as s, s.begin():
            c, _ = await refs.get_or_create_customer(s, uid, event.from_user.username, event.from_user.first_name)
    link = await _link(ctx, c.referral_code)
    text = (
        "🤝 <b>لینک معرفی اختصاصی شما</b>\n\n"
        f"با این لینک دوستانتان وارد ربات شوند؛ بعد از خرید یا تمدید سرویس، {percent}٪ مبلغ پرداخت‌شده به کیف پول شما اضافه می‌شود.\n\n"
        f"👥 تعداد زیرمجموعه‌ها: {st['count']}\n🛒 زیرمجموعه‌های دارای خرید: {st['buyers']}\n"
        f"💰 مجموع پاداش دریافت‌شده: {st['credited']:,} تومان\n⏳ پاداش‌های در انتظار: {st['pending']:,} تومان\n\n"
        f"🔗 لینک شما:\n<code>{esc(link)}</code>" + (f"\n\n{esc(terms)}" if terms else ""))
    kb = M(inline_keyboard=[
        [B(text="📤 اشتراک‌گذاری لینک", url=f"https://t.me/share/url?url={quote(link, safe='')}&text={quote('با VIVA VPN وصل شو 💛', safe='')}")],
        [B(text="📋 کپی لینک معرفی", copy_text=CopyTextButton(text=link))],
        [B(text="📊 گزارش زیرمجموعه‌ها", callback_data="ref:list:0"), B(text="💰 تاریخچه پاداش‌ها", callback_data="ref:rewards:0")],
        [B(text="⬅️ بازگشت", callback_data="menu")],
    ])
    await show(event, text, kb)


@router.callback_query(F.data == "ref:home")
async def home_cb(cb: CallbackQuery, ctx: AppContext) -> None:
    await referral_home(cb, ctx)


def _pager(prefix: str, page: int, has_next: bool) -> list[B]:
    nav = []
    if page > 0:
        nav.append(B(text="◀️ قبلی", callback_data=f"{prefix}:{page - 1}"))
    if has_next:
        nav.append(B(text="بعدی ▶️", callback_data=f"{prefix}:{page + 1}"))
    return nav


@router.callback_query(F.data.regexp(r"^ref:list:\d+$"))
async def referral_list(cb: CallbackQuery, ctx: AppContext) -> None:
    page = int(cb.data.split(":")[2])
    async with ctx.session_factory() as s:
        rows = (await s.execute(select(Customer).where(Customer.referred_by_user_id == cb.from_user.id)
                                .order_by(Customer.referred_at.desc()).limit(PAGE + 1).offset(page * PAGE))).scalars().all()
        lines = ["📊 <b>گزارش زیرمجموعه‌ها</b>\n"]
        for c in rows[:PAGE]:
            comm = (await s.execute(select(ReferralCommission).where(ReferralCommission.referred_telegram_id == c.telegram_id,
                                                                     ReferralCommission.referrer_telegram_id == cb.from_user.id))).scalars().all()
            total = sum(x.commission_amount_toman - x.recovered_toman - x.reversed_toman for x in comm if x.status != "PENDING")
            status = "✅ خرید دارد" if any(x.status != "PENDING" for x in comm) else ("⏳ در انتظار" if comm else "❌ بدون خرید")
            lines.append(f"👤 عضو جدید: {_name(c)}\n🗓 تاریخ عضویت: {fmt_dt(c.referred_at)}\n🛒 وضعیت خرید: {status}\n🎁 پاداش ایجادشده: {total:,} تومان\n")
    if not rows:
        lines.append("هنوز کسی با لینک شما عضو نشده است.")
    kb = M(inline_keyboard=[_pager("ref:list", page, len(rows) > PAGE), [B(text="⬅️ بازگشت", callback_data="ref:home")]])
    await show(cb, "\n".join(lines), kb)


@router.callback_query(F.data.regexp(r"^ref:rewards:\d+$"))
async def rewards(cb: CallbackQuery, ctx: AppContext) -> None:
    page = int(cb.data.split(":")[2])
    async with ctx.session_factory() as s:
        rows = (await s.execute(select(ReferralCommission).where(ReferralCommission.referrer_telegram_id == cb.from_user.id)
                                .order_by(ReferralCommission.id.desc()).limit(PAGE + 1).offset(page * PAGE))).scalars().all()
    lab = {"PENDING": "⏳ در انتظار", "CREDITED": "✅ واریز شد", "REVERSED": "↩️ برگشت خورد", "RECOVERY_PENDING": "↩️ برگشت (در حال تسویه)", "PARTIALLY_REVERSED": "↩️ نیمه‌برگشت"}
    lines = ["💰 <b>تاریخچه پاداش‌ها</b>\n"]
    for r in rows[:PAGE]:
        lines.append(f"🎁 {r.commission_amount_toman:,} تومان — {lab.get(r.status, r.status)} — {fmt_dt(r.created_at)}")
    if not rows:
        lines.append("هنوز پاداشی ثبت نشده است.")
    await show(cb, "\n".join(lines), M(inline_keyboard=[_pager("ref:rewards", page, len(rows) > PAGE), [B(text="⬅️ بازگشت", callback_data="ref:home")]]))
