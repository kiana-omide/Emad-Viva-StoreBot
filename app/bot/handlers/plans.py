"""Admin plan management (add / edit / toggle / delete) through interactive Persian menus."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.bot.helpers import show
from app.bot.keyboards.admin import confirm, group_picker, plan_admin_detail, plans_admin, to_admin
from app.bot.middlewares.admin_guard import AdminGuard
from app.bot.states.plan_states import AddPlan, EditPlan
from app.context import AppContext
from app.database import repositories as repo
from app.services.panel_client import PanelError
from app.utils.formatters import esc, fmt_duration, fmt_price, fmt_traffic
from app.utils.validators import parse_positive_float, parse_positive_int

log = logging.getLogger(__name__)
router = Router(name="plans")
router.message.middleware(AdminGuard())
router.callback_query.middleware(AdminGuard())


async def _plan_text(ctx: AppContext, plan) -> str:
    names = await ctx.groups.names()
    groups = "، ".join(f"{names.get(g, '؟')} (#{g})" for g in plan.panel_group_ids or []) or "—"
    return (
        f"📦 <b>{esc(plan.name)}</b> (#{plan.id})\n"
        f"وضعیت: {'🟢 فعال' if plan.is_active else '🔴 غیرفعال'}\n"
        f"حجم: {fmt_traffic(plan.traffic_gb)}\nمدت: {fmt_duration(plan.duration_days)}\n"
        f"قیمت: {fmt_price(plan.price_stars)}\nگروه‌ها: {esc(groups)}\n"
        f"توضیحات: {esc(plan.description or '—')}"
    )


@router.callback_query(F.data == "adm:plans")
async def plans_list(cb: CallbackQuery, ctx: AppContext, state: FSMContext) -> None:
    await state.clear()
    async with ctx.session_factory() as session:
        plans = await repo.list_plans(session)
    await show(cb, "📦 <b>مدیریت پلن‌ها</b>" + ("" if plans else "\nهنوز پلنی ساخته نشده است."), plans_admin(plans))


@router.callback_query(F.data.regexp(r"^adm:plan:\d+$"))
async def plan_view(cb: CallbackQuery, ctx: AppContext) -> None:
    async with ctx.session_factory() as session:
        plan = await repo.get_plan(session, int(cb.data.split(":")[2]))
    if plan is None:
        return await cb.answer("پلن پیدا نشد.", show_alert=True)
    await show(cb, await _plan_text(ctx, plan), plan_admin_detail(plan))


@router.callback_query(F.data.regexp(r"^adm:plan_toggle:\d+$"))
async def plan_toggle(cb: CallbackQuery, ctx: AppContext) -> None:
    async with ctx.session_factory() as session, session.begin():
        plan = await repo.get_plan(session, int(cb.data.split(":")[2]))
        if plan is None:
            return await cb.answer("پلن پیدا نشد.", show_alert=True)
        plan.is_active = not plan.is_active
    await show(cb, await _plan_text(ctx, plan), plan_admin_detail(plan))


@router.callback_query(F.data.regexp(r"^adm:plan_del:\d+$"))
async def plan_delete_ask(cb: CallbackQuery) -> None:
    pid = cb.data.split(":")[2]
    await show(cb, "⚠️ این پلن حذف شود؟ (سفارش‌های قبلی دست‌نخورده می‌مانند)", confirm(f"adm:plan_del_ok:{pid}", f"adm:plan:{pid}"))


@router.callback_query(F.data.regexp(r"^adm:plan_del_ok:\d+$"))
async def plan_delete(cb: CallbackQuery, ctx: AppContext) -> None:
    async with ctx.session_factory() as session, session.begin():
        await repo.delete_plan(session, int(cb.data.split(":")[2]))
    await cb.answer("حذف شد ✅")
    async with ctx.session_factory() as session:
        plans = await repo.list_plans(session)
    await show(cb, "📦 <b>مدیریت پلن‌ها</b>", plans_admin(plans))


# ---------------- add plan wizard ----------------
@router.callback_query(F.data == "adm:plan_add")
async def add_start(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AddPlan.name)
    await show(cb, "➕ <b>افزودن پلن</b>\n۱/۶ — نام پلن را بفرستید (مثلاً <code>VIVA PRIME</code>):", to_admin())


@router.message(StateFilter(AddPlan.name), F.text)
async def add_name(message: Message, state: FSMContext) -> None:
    name = message.text.strip()
    if not 2 <= len(name) <= 64:
        return await message.answer("نام باید بین ۲ تا ۶۴ نویسه باشد. دوباره بفرستید:")
    await state.update_data(name=name)
    await state.set_state(AddPlan.traffic)
    await message.answer("۲/۶ — حجم به <b>گیگابایت</b> (عدد؛ برای نامحدود <code>0</code>):", parse_mode="HTML")


@router.message(StateFilter(AddPlan.traffic), F.text)
async def add_traffic(message: Message, state: FSMContext) -> None:
    v = parse_positive_float(message.text, allow_zero=True)
    if v is None:
        return await message.answer("عدد معتبر نیست. دوباره بفرستید:")
    await state.update_data(traffic=v)
    await state.set_state(AddPlan.days)
    await message.answer("۳/۶ — مدت اشتراک به <b>روز</b> (برای نامحدود <code>0</code>):", parse_mode="HTML")


@router.message(StateFilter(AddPlan.days), F.text)
async def add_days(message: Message, state: FSMContext) -> None:
    v = parse_positive_int(message.text, allow_zero=True)
    if v is None:
        return await message.answer("عدد صحیح معتبر نیست. دوباره بفرستید:")
    await state.update_data(days=v)
    await state.set_state(AddPlan.price)
    await message.answer("۴/۶ — قیمت به <b>Stars</b> (عدد صحیح ≥ ۱):", parse_mode="HTML")


@router.message(StateFilter(AddPlan.price), F.text)
async def add_price(message: Message, state: FSMContext, ctx: AppContext) -> None:
    v = parse_positive_int(message.text)
    if v is None:
        return await message.answer("قیمت باید عدد صحیح مثبت باشد. دوباره بفرستید:")
    try:
        groups = await ctx.groups.list_groups(refresh=True)
    except PanelError as exc:
        await state.clear()
        return await message.answer(f"❌ دریافت گروه‌ها از EMAD ممکن نشد ({esc(exc.user_safe_code)}). از «🔌 اتصال به EMAD» تست کنید.", parse_mode="HTML")
    if not groups:
        await state.clear()
        return await message.answer("در پنل EMAD هیچ گروهی وجود ندارد. ابتدا یک گروه بسازید.")
    await state.update_data(price=v, sel=[])
    await state.set_state(AddPlan.groups)
    await message.answer("۵/۶ — گروه(های) EMAD این پلن را انتخاب و «تأیید» کنید:", reply_markup=group_picker(groups, set()))


async def _toggle_group(cb: CallbackQuery, state: FSMContext, ctx: AppContext) -> None:
    gid = int(cb.data.split(":")[2])
    data = await state.get_data()
    sel = set(data.get("sel", []))
    sel.symmetric_difference_update({gid})
    await state.update_data(sel=sorted(sel))
    groups = await ctx.groups.list_groups()
    await cb.message.edit_reply_markup(reply_markup=group_picker(groups, sel))
    await cb.answer()


@router.callback_query(StateFilter(AddPlan.groups), F.data.regexp(r"^adm:g:\d+$"))
async def add_toggle(cb: CallbackQuery, state: FSMContext, ctx: AppContext) -> None:
    await _toggle_group(cb, state, ctx)


@router.callback_query(StateFilter(AddPlan.groups), F.data == "adm:g_done")
async def add_groups_done(cb: CallbackQuery, state: FSMContext, ctx: AppContext) -> None:
    sel = (await state.get_data()).get("sel", [])
    if not sel:
        return await cb.answer("حداقل یک گروه انتخاب کنید.", show_alert=True)
    await state.set_state(AddPlan.description)
    await show(cb, "۶/۶ — توضیح کوتاه پلن را بفرستید (یا <code>-</code> برای رد کردن):", None)


@router.callback_query(StateFilter(AddPlan.groups, EditPlan.groups), F.data == "adm:g_cancel")
async def groups_cancel(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await show(cb, "انصراف داده شد.", to_admin())


@router.message(StateFilter(AddPlan.description), F.text)
async def add_description(message: Message, state: FSMContext, ctx: AppContext) -> None:
    data = await state.get_data()
    desc = None if message.text.strip() == "-" else message.text.strip()[:500]
    async with ctx.session_factory() as session, session.begin():
        plan = await repo.create_plan(
            session, name=data["name"], description=desc, traffic_gb=data["traffic"], duration_days=data["days"],
            price_stars=data["price"], panel_group_ids=data["sel"], is_active=True,
        )
    await state.clear()
    await message.answer("✅ پلن ساخته شد.\n\n" + await _plan_text(ctx, plan), reply_markup=plan_admin_detail(plan), parse_mode="HTML")


# ---------------- edit plan ----------------
_FIELD_PROMPTS = {
    "name": "نام جدید پلن را بفرستید:",
    "price": "قیمت جدید (Stars، عدد صحیح):",
    "toman": "قیمت به تومان برای پرداخت با کیف پول (۰ = غیرفعال):",
    "traffic": "حجم جدید به گیگابایت (۰ = نامحدود):",
    "days": "مدت جدید به روز (۰ = نامحدود):",
    "desc": "توضیحات جدید (یا <code>-</code> برای پاک کردن):",
}


@router.callback_query(F.data.regexp(r"^adm:edit:\d+:(name|price|toman|traffic|days|desc|groups)$"))
async def edit_start(cb: CallbackQuery, state: FSMContext, ctx: AppContext) -> None:
    _, _, pid, field = cb.data.split(":")
    async with ctx.session_factory() as session:
        plan = await repo.get_plan(session, int(pid))
    if plan is None:
        return await cb.answer("پلن پیدا نشد.", show_alert=True)
    await state.clear()
    if field == "groups":
        try:
            groups = await ctx.groups.list_groups(refresh=True)
        except PanelError as exc:
            return await cb.answer(f"دریافت گروه‌ها ناموفق بود ({exc.user_safe_code})", show_alert=True)
        await state.set_state(EditPlan.groups)
        await state.update_data(pid=int(pid), sel=list(plan.panel_group_ids or []))
        return await show(cb, "👥 گروه‌ها را انتخاب و «تأیید» کنید:", group_picker(groups, set(plan.panel_group_ids or [])))
    await state.set_state(EditPlan.value)
    await state.update_data(pid=int(pid), field=field)
    await show(cb, _FIELD_PROMPTS[field], to_admin())


@router.callback_query(StateFilter(EditPlan.groups), F.data.regexp(r"^adm:g:\d+$"))
async def edit_toggle(cb: CallbackQuery, state: FSMContext, ctx: AppContext) -> None:
    await _toggle_group(cb, state, ctx)


@router.callback_query(StateFilter(EditPlan.groups), F.data == "adm:g_done")
async def edit_groups_done(cb: CallbackQuery, state: FSMContext, ctx: AppContext) -> None:
    data = await state.get_data()
    if not data.get("sel"):
        return await cb.answer("حداقل یک گروه انتخاب کنید.", show_alert=True)
    async with ctx.session_factory() as session, session.begin():
        plan = await repo.get_plan(session, data["pid"])
        if plan is None:
            return await cb.answer("پلن پیدا نشد.", show_alert=True)
        plan.panel_group_ids = list(data["sel"])
    await state.clear()
    await show(cb, await _plan_text(ctx, plan), plan_admin_detail(plan))


@router.message(StateFilter(EditPlan.value), F.text)
async def edit_value(message: Message, state: FSMContext, ctx: AppContext) -> None:
    data = await state.get_data()
    field, text = data["field"], message.text.strip()
    update: dict = {}
    if field == "name":
        if not 2 <= len(text) <= 64:
            return await message.answer("نام باید بین ۲ تا ۶۴ نویسه باشد:")
        update["name"] = text
    elif field == "price":
        v = parse_positive_int(text)
        if v is None:
            return await message.answer("عدد صحیح مثبت بفرستید:")
        update["price_stars"] = v
    elif field == "toman":
        v = parse_positive_int(text, allow_zero=True)
        if v is None:
            return await message.answer("عدد صحیح معتبر بفرستید:")
        update["price_toman"] = v or None
    elif field == "traffic":
        v = parse_positive_float(text, allow_zero=True)
        if v is None:
            return await message.answer("عدد معتبر بفرستید:")
        update["traffic_gb"] = v
    elif field == "days":
        v = parse_positive_int(text, allow_zero=True)
        if v is None:
            return await message.answer("عدد صحیح معتبر بفرستید:")
        update["duration_days"] = v
    elif field == "desc":
        update["description"] = None if text == "-" else text[:500]
    async with ctx.session_factory() as session, session.begin():
        plan = await repo.get_plan(session, data["pid"])
        if plan is None:
            await state.clear()
            return await message.answer("پلن پیدا نشد.")
        for k, v in update.items():
            setattr(plan, k, v)
    await state.clear()
    await message.answer("✅ ذخیره شد.\n\n" + await _plan_text(ctx, plan), reply_markup=plan_admin_detail(plan), parse_mode="HTML")
