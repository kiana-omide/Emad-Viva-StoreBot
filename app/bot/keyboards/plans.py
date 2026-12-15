from __future__ import annotations

from aiogram.types import InlineKeyboardButton as B, InlineKeyboardMarkup as M

from app.database.models import Plan, Subscription
from app.utils.formatters import fmt_price
from app.utils.validators import is_http_url


def plans_for_customer(plans: list[Plan]) -> M:
    rows = [[B(text=f"{p.name} — {fmt_price(p.price_stars)}", callback_data=f"plan:{p.id}")] for p in plans]
    rows.append([B(text="🏠 منوی اصلی", callback_data="menu")])
    return M(inline_keyboard=rows)


def plan_detail(plan_id: int) -> M:
    return M(inline_keyboard=[
        [B(text="✅ خرید این اشتراک", callback_data=f"buy:{plan_id}")],
        [B(text="⬅️ بازگشت به پلن‌ها", callback_data="buy")],
    ])


def subs_list(subs: list[Subscription]) -> M:
    rows = [[B(text=f"📦 {s.panel_username}", callback_data=f"sub:{s.id}")] for s in subs]
    rows.append([B(text="🏠 منوی اصلی", callback_data="menu")])
    return M(inline_keyboard=rows)


def sub_detail(url: str) -> M:
    rows = []
    if is_http_url(url):
        rows.append([B(text="🔗 باز کردن لینک اشتراک", url=url)])
    rows.append([B(text="⬅️ اشتراک‌های من", callback_data="subs")])
    return M(inline_keyboard=rows)
