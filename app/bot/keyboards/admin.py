from __future__ import annotations

from aiogram.types import InlineKeyboardButton as B, InlineKeyboardMarkup as M

from app.database.models import Order, Plan
from app.services.group_service import PanelGroup
from app.utils.formatters import fmt_price, status_label


def admin_menu() -> M:
    return M(inline_keyboard=[
        [B(text="📦 مدیریت پلن‌ها", callback_data="adm:plans"), B(text="👥 مدیریت گروه‌ها", callback_data="adm:groups")],
        [B(text="🧾 مدیریت سفارش‌ها", callback_data="adm:orders:0"), B(text="📊 گزارش فروش", callback_data="adm:report")],
        [B(text="🔗 تنظیمات کانال و پشتیبانی", callback_data="adm:links")],
        [B(text="🔌 اتصال به EMAD", callback_data="adm:panel"), B(text="🛍️ وضعیت فروش", callback_data="adm:sales")],
        [B(text="🛠️ ابزارهای عیب‌یابی", callback_data="adm:diag")],
        [B(text="🏠 منوی اصلی", callback_data="menu")],
    ])


def to_admin() -> M:
    return M(inline_keyboard=[[B(text="⬅️ پنل مدیریت", callback_data="adm:menu")]])


def plans_admin(plans: list[Plan]) -> M:
    rows = [[B(text=f"{'🟢' if p.is_active else '🔴'} {p.name} — {fmt_price(p.price_stars)}", callback_data=f"adm:plan:{p.id}")] for p in plans]
    rows.append([B(text="➕ افزودن پلن", callback_data="adm:plan_add")])
    rows.append([B(text="⬅️ پنل مدیریت", callback_data="adm:menu")])
    return M(inline_keyboard=rows)


def plan_admin_detail(plan: Plan) -> M:
    pid = plan.id
    return M(inline_keyboard=[
        [B(text="🔴 غیرفعال کردن" if plan.is_active else "🟢 فعال کردن", callback_data=f"adm:plan_toggle:{pid}")],
        [B(text="✏️ نام", callback_data=f"adm:edit:{pid}:name"), B(text="💰 قیمت Stars", callback_data=f"adm:edit:{pid}:price"), B(text="💵 قیمت تومان", callback_data=f"adm:edit:{pid}:toman")],
        [B(text="📊 حجم", callback_data=f"adm:edit:{pid}:traffic"), B(text="⏰ مدت", callback_data=f"adm:edit:{pid}:days")],
        [B(text="📝 توضیحات", callback_data=f"adm:edit:{pid}:desc"), B(text="👥 گروه‌ها", callback_data=f"adm:edit:{pid}:groups")],
        [B(text="🗑️ حذف پلن", callback_data=f"adm:plan_del:{pid}")],
        [B(text="⬅️ لیست پلن‌ها", callback_data="adm:plans")],
    ])


def confirm(yes_cb: str, no_cb: str) -> M:
    return M(inline_keyboard=[[B(text="✅ بله", callback_data=yes_cb), B(text="❌ خیر", callback_data=no_cb)]])


def group_picker(groups: list[PanelGroup], selected: set[int]) -> M:
    rows = [
        [B(text=f"{'✅' if g.id in selected else '⬜'} {g.name} (#{g.id}){' ⛔' if g.is_disabled else ''}", callback_data=f"adm:g:{g.id}")]
        for g in groups
    ]
    rows.append([B(text="💾 تأیید انتخاب", callback_data="adm:g_done")])
    rows.append([B(text="❌ انصراف", callback_data="adm:g_cancel")])
    return M(inline_keyboard=rows)


def groups_screen() -> M:
    return M(inline_keyboard=[
        [B(text="🔄 به‌روزرسانی از EMAD", callback_data="adm:groups_refresh")],
        [B(text="⬅️ پنل مدیریت", callback_data="adm:menu")],
    ])


def orders_list(orders: list[Order], page: int, has_next: bool) -> M:
    rows = [[B(text=f"{o.public_order_id} | {status_label(o.status)}", callback_data=f"adm:order:{o.public_order_id}")] for o in orders]
    nav = []
    if page > 0:
        nav.append(B(text="◀️ قبلی", callback_data=f"adm:orders:{page - 1}"))
    if has_next:
        nav.append(B(text="بعدی ▶️", callback_data=f"adm:orders:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([B(text="🔎 جستجوی سفارش", callback_data="adm:order_search")])
    rows.append([B(text="⬅️ پنل مدیریت", callback_data="adm:menu")])
    return M(inline_keyboard=rows)


def order_detail(order: Order, has_sub: bool) -> M:
    pid = order.public_order_id
    rows = []
    if order.status in ("delivery_failed", "paid", "processing"):
        rows.append([B(text="🔁 تلاش مجدد تحویل", callback_data=f"adm:retry:{pid}")])
    if has_sub:
        rows.append([B(text="🔗 نمایش لینک اشتراک", callback_data=f"adm:suburl:{pid}")])
    if order.status in ("delivery_failed", "paid") and not has_sub and order.telegram_payment_charge_id:
        rows.append([B(text="↩️ بازپرداخت Stars", callback_data=f"adm:refund:{pid}")])
    if order.payment_method == "wallet" and not has_sub and order.status in ("delivery_failed", "paid"):
        rows.append([B(text="↩️ بازگشت وجه به کیف پول", callback_data=f"adm:wrefund:{pid}")])
    rows.append([B(text="⬅️ سفارش‌ها", callback_data="adm:orders:0")])
    return M(inline_keyboard=rows)


def links_menu(welcome_enabled: bool = True) -> M:
    return M(inline_keyboard=[
        [B(text="👋 پیام خوش‌آمد", callback_data="adm:set:welcome_message"), B(text="🖼 تصویر خوش‌آمد", callback_data="adm:welcome_image")],
        [B(text="🔴 غیرفعال‌کردن خوش‌آمد" if welcome_enabled else "🟢 فعال‌کردن خوش‌آمد", callback_data="adm:toggle:welcome_enabled")],
        [B(text="🆘 پشتیبانی", callback_data="adm:set:support_url"), B(text="📢 لینک کانال", callback_data="adm:set:channel_url")],
        [B(text="📘 متن آموزش", callback_data="adm:set:tutorial_text"), B(text="📜 متن قوانین", callback_data="adm:set:rules_text")],
        [B(text="📝 توضیحات فروشگاه", callback_data="adm:set:store_description")],
        [B(text="⬅️ پنل مدیریت", callback_data="adm:menu")],
    ])


def sales_menu(enabled: bool, maintenance: bool) -> M:
    return M(inline_keyboard=[
        [B(text="⛔ توقف فروش" if enabled else "✅ فعال‌سازی فروش", callback_data="adm:sales_toggle")],
        [B(text="🟢 خروج از تعمیرات" if maintenance else "🛠️ حالت تعمیرات", callback_data="adm:maint_toggle")],
        [B(text="⬅️ پنل مدیریت", callback_data="adm:menu")],
    ])


def panel_menu() -> M:
    return M(inline_keyboard=[
        [B(text="🔌 تست اتصال و دسترسی", callback_data="adm:panel_test")],
        [B(text="🧪 ساخت کاربر آزمایشی", callback_data="adm:panel_testuser")],
        [B(text="⬅️ پنل مدیریت", callback_data="adm:menu")],
    ])


def diag_menu() -> M:
    return M(inline_keyboard=[
        [B(text="🔄 اجرای فوری صف تحویل", callback_data="adm:retry_all")],
        [B(text="⬅️ پنل مدیریت", callback_data="adm:menu")],
    ])
