from __future__ import annotations

from aiogram.types import InlineKeyboardButton as B, InlineKeyboardMarkup as M

from app.utils.validators import is_http_url


def main_menu(is_admin: bool = False) -> M:
    rows = [
        [B(text="🛒 خرید اشتراک", callback_data="buy")],
        [B(text="📦 اشتراک‌های من", callback_data="subs"), B(text="🧾 سوابق خرید", callback_data="hist")],
        [B(text="📢 کانال رسمی Viva", callback_data="channel"), B(text="🆘 پشتیبانی", callback_data="support")],
        [B(text="📜 قوانین", callback_data="rules")],
    ]
    if is_admin:
        rows.append([B(text="⚙️ پنل مدیریت", callback_data="adm:menu")])
    return M(inline_keyboard=rows)


def back_to_menu() -> M:
    return M(inline_keyboard=[[B(text="🏠 منوی اصلی", callback_data="menu")]])


def url_or_back(url: str | None, label: str) -> M:
    rows = []
    if is_http_url(url):
        rows.append([B(text=label, url=url)])
    rows.append([B(text="🏠 منوی اصلی", callback_data="menu")])
    return M(inline_keyboard=rows)
