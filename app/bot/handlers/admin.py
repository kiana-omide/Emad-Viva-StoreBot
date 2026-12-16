"""Administrator control panel. Every handler here is behind AdminGuard."""
from __future__ import annotations

import logging
import secrets

from aiogram import Bot, F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.bot.helpers import show
from app.bot.keyboards import admin as kb
from app.bot.middlewares.admin_guard import AdminGuard
from app.bot.states.admin_states import AdminInput
from app.context import AppContext
from app.database import repositories as repo
from app.database.engine import ping_db
from app.database.models import OrderStatus
from app.services.panel_client import PanelError
from app.services.user_service import build_create_payload
from app.utils.formatters import esc, fmt_dt, fmt_price, status_label
from app.utils.validators import is_http_url

log = logging.getLogger(__name__)
router = Router(name="admin")
router.message.middleware(AdminGuard())
router.callback_query.middleware(AdminGuard())

from app.bot.setting_specs import KEY_RE, SPECS, validate  # noqa: E402

_PANEL_HINTS = {
    "auth": "کلید API توسط پنل رد شد. کلید جدید در بخش «API Keys» پنل بسازید و EMAD_API_KEY را در Railway عوض کنید.",
    "permission": "کلید دسترسی کافی ندارد. مجوزهای users: create/read و groups: read لازم است.",
    "unavailable": "پنل در دسترس نیست یا پاسخ نمی‌دهد (آدرس EMAD_PANEL_URL و وضعیت سرویس را بررسی کنید).",
    "bad_request": "درخواست توسط پنل پذیرفته نشد.",
}


def _hint(exc: PanelError) -> str:
    return _PANEL_HINTS.get(exc.user_safe_code, "خطای نامشخص از پنل.")


@router.message(Command("admin"))
async def admin_cmd(message: Message, state: FSMContext, ctx: AppContext) -> None:
    await state.clear()
    from app.bot.keyboards.reply import admin_keyboard
    from app.bot.commands import setup_admin_commands
    await setup_admin_commands(message.bot, message.from_user.id)
    await message.answer("⚙️ <b>پنل مدیریت VIVA</b>\nاز کیبورد مدیریت یک بخش را انتخاب کنید 👇", reply_markup=admin_keyboard(), parse_mode="HTML")
    await message.answer(await _admin_header(ctx), reply_markup=kb.admin_menu(), parse_mode="HTML")


@router.callback_query(F.data == "adm:menu")
async def admin_menu(cb: CallbackQuery, state: FSMContext, ctx: AppContext) -> None:
    await state.clear()
    await show(cb, await _admin_header(ctx), kb.admin_menu())


async def _admin_header(ctx: AppContext) -> str:
    async with ctx.session_factory() as session:
        enabled, maintenance = await ctx.orders.sales_state(session)
        failed = await repo.count_orders(session, OrderStatus.DELIVERY_FAILED)
    sales = "🛠️ تعمیرات" if maintenance else ("🟢 باز" if enabled else "🔴 بسته (فقط ادمین می‌تواند تست خرید کند)")
    extra = f"\n⚠️ سفارش‌های دارای خطای تحویل: {failed}" if failed else ""
    return f"⚙️ <b>پنل مدیریت VIVA</b>\nوضعیت فروش: {sales}{extra}"


# ---------------- groups ----------------
async def _groups_text(ctx: AppContext, refresh: bool) -> str:
    try:
        groups = await ctx.groups.list_groups(refresh=refresh)
    except PanelError as exc:
        return f"❌ دریافت گروه‌ها ممکن نشد.\n{_hint(exc)}"
    if not groups:
        return "در پنل EMAD هیچ گروهی وجود ندارد."
    lines = ["👥 <b>گروه‌های EMAD</b>\n"]
    lines += [f"• <b>{esc(g.name)}</b> — شناسه <code>{g.id}</code> — کاربران: {g.total_users}{' ⛔ غیرفعال' if g.is_disabled else ''}" for g in groups]
    lines.append("\nگروه هر پلن هنگام «افزودن/ویرایش پلن» انتخاب می‌شود.")
    return "\n".join(lines)


@router.callback_query(F.data == "adm:groups")
async def groups(cb: CallbackQuery, ctx: AppContext) -> None:
    await show(cb, await _groups_text(ctx, False), kb.groups_screen())


@router.callback_query(F.data == "adm:groups_refresh")
async def groups_refresh(cb: CallbackQuery, ctx: AppContext) -> None:
    await show(cb, await _groups_text(ctx, True), kb.groups_screen())


# ---------------- orders ----------------
PAGE = 8


@router.callback_query(F.data.regexp(r"^adm:orders:\d+$"))
async def orders(cb: CallbackQuery, ctx: AppContext) -> None:
    page = int(cb.data.split(":")[2])
    async with ctx.session_factory() as session:
        rows = await repo.list_orders(session, limit=PAGE + 1, offset=page * PAGE)
    await show(cb, "🧾 <b>سفارش‌های اخیر</b>" + ("" if rows else "\nسفارشی نیست."), kb.orders_list(rows[:PAGE], page, len(rows) > PAGE))


async def _order_text(ctx: AppContext, order) -> tuple[str, bool]:
    async with ctx.session_factory() as session:
        sub = await repo.get_subscription_for_order(session, order.id)
        customer_name = ""
        from sqlalchemy import select
        from app.database.models import Customer
        c = (await session.execute(select(Customer).where(Customer.telegram_id == order.telegram_user_id))).scalar_one_or_none()
        if c:
            customer_name = f"{c.first_name or ''} @{c.username}" if c.username else (c.first_name or "")
    snap = order.plan_snapshot
    text = (
        f"🧾 <b>سفارش</b> <code>{esc(order.public_order_id)}</code>\n"
        f"وضعیت: {status_label(order.status)}\n"
        f"پلن: {esc(snap.get('name'))} — {fmt_price(order.amount)}\n"
        f"مشتری: <code>{order.telegram_user_id}</code> {esc(customer_name)}\n"
        f"ایجاد: {fmt_dt(order.created_at)} | پرداخت: {fmt_dt(order.paid_at)} | تحویل: {fmt_dt(order.delivered_at)}\n"
        f"Charge ID: <code>{esc(order.telegram_payment_charge_id or '—')}</code>\n"
        f"کاربر EMAD: <code>{esc(sub.panel_username) if sub else '—'}</code>\n"
        f"تلاش تحویل: {order.attempts}"
    )
    if order.last_error:
        text += f"\nآخرین خطا: <code>{esc(order.last_error[:200])}</code>"
    return text, sub is not None


@router.callback_query(F.data.regexp(r"^adm:order:[a-z0-9]+$"))
async def order_view(cb: CallbackQuery, ctx: AppContext) -> None:
    async with ctx.session_factory() as session:
        order = await repo.get_order_by_public_id(session, cb.data.split(":")[2])
    if order is None:
        return await cb.answer("سفارش پیدا نشد.", show_alert=True)
    text, has_sub = await _order_text(ctx, order)
    await show(cb, text, kb.order_detail(order, has_sub))


@router.callback_query(F.data == "adm:order_search")
async def order_search(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminInput.search_order)
    await show(cb, "🔎 شناسه‌ی سفارش را بفرستید:", kb.to_admin())


@router.message(StateFilter(AdminInput.search_order), F.text)
async def order_search_result(message: Message, state: FSMContext, ctx: AppContext) -> None:
    await state.clear()
    async with ctx.session_factory() as session:
        order = await repo.get_order_by_public_id(session, message.text.strip())
    if order is None:
        return await message.answer("سفارشی با این شناسه پیدا نشد.", reply_markup=kb.to_admin())
    text, has_sub = await _order_text(ctx, order)
    await message.answer(text, reply_markup=kb.order_detail(order, has_sub), parse_mode="HTML")


@router.callback_query(F.data.regexp(r"^adm:retry:[a-z0-9]+$"))
async def order_retry(cb: CallbackQuery, ctx: AppContext) -> None:
    async with ctx.session_factory() as session:
        order = await repo.get_order_by_public_id(session, cb.data.split(":")[2])
    if order is None:
        return await cb.answer("سفارش پیدا نشد.", show_alert=True)
    await cb.answer("در حال تلاش مجدد…")
    async with ctx.session_factory() as session, session.begin():
        o = await repo.get_order(session, order.id)
        if o.status == OrderStatus.PROCESSING:
            o.locked_at = None  # admin override of a stuck lock
        o.attempts = 0 if o.attempts >= ctx.settings.max_delivery_attempts else o.attempts
        if o.status == OrderStatus.PROCESSING:
            o.status = OrderStatus.DELIVERY_FAILED
    result = await ctx.subscriptions.provision_order(order.id, refresh_groups_from_plan=True)
    async with ctx.session_factory() as session:
        order = await repo.get_order(session, order.id)
    text, has_sub = await _order_text(ctx, order)
    await show(cb, f"نتیجه: <b>{esc(result)}</b>\n\n{text}", kb.order_detail(order, has_sub))


@router.callback_query(F.data.regexp(r"^adm:suburl:[a-z0-9]+$"))
async def order_suburl(cb: CallbackQuery, ctx: AppContext) -> None:
    async with ctx.session_factory() as session:
        order = await repo.get_order_by_public_id(session, cb.data.split(":")[2])
        sub = await repo.get_subscription_for_order(session, order.id) if order else None
    if sub is None:
        return await cb.answer("اشتراکی برای این سفارش وجود ندارد.", show_alert=True)
    await cb.message.answer(f"🔗 لینک اشتراک سفارش <code>{esc(order.public_order_id)}</code>:\n<code>{esc(ctx.subscriptions.decrypt_url(sub))}</code>", parse_mode="HTML")
    await cb.answer()


@router.callback_query(F.data.regexp(r"^adm:refund:[a-z0-9]+$"))
async def refund_ask(cb: CallbackQuery) -> None:
    pid = cb.data.split(":")[2]
    await show(cb, "↩️ Stars این سفارش به مشتری بازگردانده شود؟ این کار برگشت‌پذیر نیست.", kb.confirm(f"adm:refund_ok:{pid}", f"adm:order:{pid}"))


@router.callback_query(F.data.regexp(r"^adm:refund_ok:[a-z0-9]+$"))
async def refund_do(cb: CallbackQuery, ctx: AppContext, bot: Bot) -> None:
    from sqlalchemy import update
    from app.database.models import Order

    pid = cb.data.split(":")[2]
    async with ctx.session_factory() as session, session.begin():
        order = await repo.get_order_by_public_id(session, pid)
        if order is None or await repo.get_subscription_for_order(session, order.id) or not order.telegram_payment_charge_id:
            return await cb.answer("بازپرداخت برای این سفارش مجاز نیست.", show_alert=True)
        res = await session.execute(
            update(Order).where(Order.id == order.id, Order.status.in_([OrderStatus.PAID, OrderStatus.DELIVERY_FAILED]))
            .values(status=OrderStatus.REFUNDED)
        )
        if res.rowcount != 1:
            return await cb.answer("وضعیت سفارش اجازه‌ی بازپرداخت نمی‌دهد.", show_alert=True)
        uid, charge = order.telegram_user_id, order.telegram_payment_charge_id
    try:
        await bot.refund_star_payment(user_id=uid, telegram_payment_charge_id=charge)
    except Exception as exc:
        async with ctx.session_factory() as session, session.begin():
            o = await repo.get_order_by_public_id(session, pid)
            o.status = OrderStatus.DELIVERY_FAILED
        log.warning("refund failed order=%s error=%s", pid, type(exc).__name__)
        return await cb.answer("بازپرداخت توسط تلگرام انجام نشد.", show_alert=True)
    if ctx.referral:
        await ctx.referral.reverse_for_order(order.id, "stars refund")
    await cb.answer("بازپرداخت انجام شد ✅", show_alert=True)
    try:
        await bot.send_message(uid, f"↩️ Stars سفارش <code>{esc(pid)}</code> به شما بازگردانده شد.", parse_mode="HTML")
    except Exception:
        pass


# ---------------- report ----------------
@router.callback_query(F.data == "adm:report")
async def report(cb: CallbackQuery, ctx: AppContext) -> None:
    async with ctx.session_factory() as session:
        r = await repo.sales_report(session)
    labels = {"today": "۲۴ ساعت اخیر", "7d": "۷ روز اخیر", "30d": "۳۰ روز اخیر", "all": "کل"}
    lines = ["📊 <b>گزارش فروش</b> (سفارش‌های پرداخت‌شده)\n"]
    for k, (total, cnt) in r["revenue"].items():
        lines.append(f"• {labels[k]}: {cnt} سفارش — {fmt_price(total)}")
    lines.append("\n<b>تفکیک وضعیت:</b>")
    lines += [f"• {status_label(s)}: {c}" for s, c in sorted(r["by_status"].items())] or ["—"]
    await show(cb, "\n".join(lines), kb.to_admin())


# ---------------- links & texts ----------------
async def _welcome_on(ctx: AppContext) -> bool:
    from app.services import settings_service as cfg
    async with ctx.session_factory() as session:
        return await cfg.get_bool(session, "welcome_enabled")


@router.callback_query(F.data == "adm:links")
async def links(cb: CallbackQuery, ctx: AppContext, state: FSMContext) -> None:
    await state.clear()
    async with ctx.session_factory() as session:
        s = await repo.get_settings(session)
    text = (
        "🔗 <b>تنظیمات کانال و پشتیبانی</b>\n\n"
        f"کانال: {esc(s.get('channel_url') or ctx.settings.public_channel_url)}\n"
        f"پشتیبانی: {esc(s.get('support_url') or ctx.settings.support_url or '—')}\n"
        f"ربات: @{esc(ctx.settings.public_bot_username)}"
    )
    await show(cb, text, kb.links_menu(await _welcome_on(ctx)))


@router.callback_query(F.data.regexp(rf"^adm:set:({KEY_RE})$"))
async def set_ask(cb: CallbackQuery, state: FSMContext) -> None:
    key = cb.data.split(":")[2]
    await state.set_state(AdminInput.setting_value)
    await state.update_data(key=key)
    await show(cb, f"✏️ {SPECS[key][0]}\nمقدار جدید را بفرستید (برای پاک کردن/بازگشت به پیش‌فرض: <code>-</code>)", kb.to_admin())


@router.message(StateFilter(AdminInput.setting_value), F.text)
async def set_value(message: Message, state: FSMContext, ctx: AppContext) -> None:
    key = (await state.get_data())["key"]
    value = message.text.strip()
    if value == "-":
        value = ""
    else:
        ok, value = validate(key, value)
        if ok and SPECS[key][1] == "groups":
            try:
                missing = await ctx.groups.missing_ids([int(x) for x in value.split(",")])
            except PanelError:
                return await message.answer("❌ دریافت گروه‌ها از EMAD ممکن نشد؛ بعداً تلاش کنید.")
            if missing:
                return await message.answer(f"این گروه‌ها در EMAD نیستند یا غیرفعال‌اند: {missing}")
        if not ok:
            return await message.answer("مقدار نامعتبر است. دوباره بفرستید (یا /cancel):")
    async with ctx.session_factory() as session, session.begin():
        await repo.set_setting(session, key, value)
        await repo.audit(session, message.from_user.id, f"setting:{key}", "cleared" if not value else value[:80])
    await state.clear()
    await message.answer("✅ ذخیره شد.", reply_markup=kb.to_admin())


# ---------------- sales state ----------------
async def _sales_screen(cb: CallbackQuery, ctx: AppContext) -> None:
    async with ctx.session_factory() as session:
        enabled, maintenance = await ctx.orders.sales_state(session)
    await show(cb, f"🛍️ <b>وضعیت فروش</b>\nفروش: {'🟢 فعال' if enabled else '🔴 متوقف'}\nحالت تعمیرات: {'🛠️ روشن' if maintenance else 'خاموش'}", kb.sales_menu(enabled, maintenance))


@router.callback_query(F.data == "adm:sales")
async def sales(cb: CallbackQuery, ctx: AppContext) -> None:
    await _sales_screen(cb, ctx)


@router.callback_query(F.data.in_({"adm:sales_toggle", "adm:maint_toggle"}))
async def sales_toggle(cb: CallbackQuery, ctx: AppContext) -> None:
    key = "sales_enabled" if cb.data == "adm:sales_toggle" else "maintenance"
    default = "0"
    async with ctx.session_factory() as session, session.begin():
        cur = await repo.get_setting(session, key, default)
        await repo.set_setting(session, key, "0" if cur == "1" else "1")
    await _sales_screen(cb, ctx)


# ---------------- EMAD connection ----------------
@router.callback_query(F.data == "adm:panel")
async def panel(cb: CallbackQuery, ctx: AppContext) -> None:
    fmt = "✅ فرمت کلید pg_key_ درست است" if ctx.settings.api_key_format_ok else "⚠️ فرمت کلید شبیه pg_key_<uuid> نیست"
    await show(cb, f"🔌 <b>اتصال به EMAD</b>\nآدرس: {esc(ctx.settings.panel_url)}\nروش احراز هویت: هدر <code>X-Api-Key</code>\n{fmt}", kb.panel_menu())


@router.callback_query(F.data == "adm:panel_test")
async def panel_test(cb: CallbackQuery, ctx: AppContext) -> None:
    await cb.answer("در حال تست…")
    try:
        groups = await ctx.groups.list_groups(refresh=True)
    except PanelError as exc:
        return await show(cb, f"❌ <b>اتصال ناموفق</b>\n{_hint(exc)}", kb.panel_menu())
    names = "، ".join(esc(g.name) for g in groups[:10]) or "—"
    await show(cb, f"✅ <b>اتصال و احراز هویت موفق</b>\nدسترسی خواندن گروه‌ها: برقرار\nتعداد گروه‌ها: {len(groups)}\n{names}\n\nبرای تست دسترسی ساخت کاربر از «🧪 ساخت کاربر آزمایشی» استفاده کنید.", kb.panel_menu())


@router.callback_query(F.data == "adm:panel_testuser")
async def panel_testuser_ask(cb: CallbackQuery) -> None:
    await show(cb, "🧪 یک کاربر آزمایشی (۱ مگابایت، ۱ روز) در EMAD ساخته و بلافاصله حذف می‌شود. ادامه؟", kb.confirm("adm:panel_testuser_ok", "adm:panel"))


@router.callback_query(F.data == "adm:panel_testuser_ok")
async def panel_testuser(cb: CallbackQuery, ctx: AppContext) -> None:
    await cb.answer("در حال تست…")
    steps: list[str] = []
    username = f"viva_test_{secrets.token_hex(4)}"
    try:
        groups = [g for g in await ctx.groups.list_groups(refresh=True) if not g.is_disabled]
        if not groups:
            return await show(cb, "❌ گروه فعالی در EMAD نیست.", kb.panel_menu())
        steps.append("✅ دریافت گروه‌ها")
        payload = build_create_payload(username, [groups[0].id], 1 / 1024, 1, note="VIVA connectivity test")
        user = await ctx.users.create_user(payload)
        steps.append("✅ ساخت کاربر")
        steps.append("✅ دریافت لینک اشتراک" if user.subscription_url else "⚠️ لینک اشتراک در پاسخ ساخت نبود")
    except PanelError as exc:
        steps.append(f"❌ خطا: {_hint(exc)}")
    finally:
        try:
            await ctx.users.delete_user(username)
            steps.append("✅ حذف کاربر آزمایشی")
        except PanelError as exc:
            if exc.user_safe_code != "not_found":
                steps.append(f"⚠️ حذف کاربر آزمایشی انجام نشد — دستی حذف کنید: {username}")
    await show(cb, "🧪 <b>نتیجه‌ی تست</b>\n" + "\n".join(steps), kb.panel_menu())


# ---------------- diagnostics ----------------
@router.callback_query(F.data == "adm:diag")
async def diag(cb: CallbackQuery, ctx: AppContext, bot: Bot) -> None:
    db_ok = await ping_db(ctx.engine)
    try:
        me = await bot.get_me()
        bot_line = f"✅ @{esc(me.username)}"
    except Exception:
        bot_line = "❌ ناموفق"
    try:
        await ctx.groups.list_groups(refresh=True)
        panel_line = "✅"
    except PanelError as exc:
        panel_line = f"❌ ({esc(exc.user_safe_code)})"
    async with ctx.session_factory() as session:
        counts = {s: await repo.count_orders(session, s) for s in (OrderStatus.PENDING, OrderStatus.PAID, OrderStatus.PROCESSING, OrderStatus.DELIVERY_FAILED)}
    text = (
        "🛠️ <b>عیب‌یابی</b>\n"
        f"پایگاه‌داده: {'✅' if db_ok else '❌'}\nربات تلگرام: {bot_line}\nEMAD: {panel_line}\n\n"
        f"در انتظار پرداخت: {counts['pending']}\nپرداخت‌شده/منتظر تحویل: {counts['paid']}\nدر حال تحویل: {counts['processing']}\nخطای تحویل: {counts['delivery_failed']}"
    )
    await show(cb, text, kb.diag_menu())


@router.callback_query(F.data == "adm:retry_all")
async def retry_all(cb: CallbackQuery, ctx: AppContext) -> None:
    await cb.answer("در حال اجرا…")
    stats = await ctx.worker.run_once() if ctx.worker else {}
    await show(cb, f"🔄 اجرای صف تحویل انجام شد: <code>{esc(stats)}</code>", kb.diag_menu())
