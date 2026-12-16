"""Native Telegram custom REPLY keyboards (the four-square icon), with button styles.

Styles supported by the Bot API: primary (blue), success (green), danger (red)."""
from __future__ import annotations

from aiogram.types import KeyboardButton as K, ReplyKeyboardMarkup

PLACEHOLDER = "از منوی VIVA یک گزینه انتخاب کنید"

# customer labels (exact texts Telegram sends back when a button is pressed)
BUY = "🛒 سفارش سرویس جدید"
TRIAL = "🎁 سرویس تست"
ACCOUNT = "👤 حساب کاربری"
TOPUP = "💳 افزایش موجودی"
SUBS = "📦 سرویس‌های شما"
REFERRAL = "🤝 دعوت دوستان"
HISTORY = "📜 سوابق خرید"
TUTORIAL = "📘 آموزش اتصال"
DIAG = "🧰 ابزار عیب‌یابی"
CONNECTION = "🔌 تست اتصال"
SUPPORT = "🆘 پشتیبانی"
CUSTOMER_LABELS = {BUY, TRIAL, ACCOUNT, TOPUP, SUBS, REFERRAL, HISTORY, TUTORIAL, DIAG, CONNECTION, SUPPORT}

# admin labels
A_SALES = "🛒 مدیریت فروش و سرویس‌ها"
A_USERS = "👥 کاربران و نمایندگان"
A_FINANCE = "💰 مالی و حسابداری"
A_STATS = "📊 آمار ربات"
A_BROADCAST = "📣 پیام‌رسانی همگانی"
A_SETTINGS = "⚙️ تنظیمات ربات"
A_REFERRAL = "🤝 مدیریت معرفی"
A_TRIAL = "🧪 مدیریت سرویس تست"
A_MEMBERSHIP = "🔒 عضویت اجباری"
A_DIAG = "🧰 ابزارهای عیب‌یابی"
A_CONN = "🔌 تست اتصال"
A_BACK = "🟢 برگشت به منوی اصلی"
ADMIN_LABELS = {A_SALES, A_USERS, A_FINANCE, A_STATS, A_BROADCAST, A_SETTINGS, A_REFERRAL, A_TRIAL, A_MEMBERSHIP, A_DIAG, A_CONN, A_BACK}


def _b(text: str, style: str) -> K:
    return K(text=text, style=style)


def customer_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [_b(BUY, "success")],                                  # full-width green row
            [_b(TRIAL, "primary"), _b(ACCOUNT, "primary")],
            [_b(TOPUP, "primary"), _b(SUBS, "primary")],
            [_b(REFERRAL, "primary"), _b(HISTORY, "primary")],
            [_b(TUTORIAL, "primary"), _b(DIAG, "primary")],
            [_b(CONNECTION, "primary"), _b(SUPPORT, "danger")],
        ],
        is_persistent=False, resize_keyboard=True, one_time_keyboard=False, input_field_placeholder=PLACEHOLDER,
    )


def admin_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [_b(A_SALES, "primary")],
            [_b(A_USERS, "primary"), _b(A_FINANCE, "danger")],
            [_b(A_STATS, "danger"), _b(A_BROADCAST, "danger")],
            [_b(A_SETTINGS, "primary"), _b(A_REFERRAL, "primary")],
            [_b(A_TRIAL, "primary"), _b(A_MEMBERSHIP, "primary")],
            [_b(A_DIAG, "primary"), _b(A_CONN, "primary")],
            [_b(A_BACK, "success")],
        ],
        is_persistent=False, resize_keyboard=True, one_time_keyboard=False, input_field_placeholder=PLACEHOLDER,
    )
