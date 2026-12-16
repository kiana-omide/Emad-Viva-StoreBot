"""Admin-editable settings: key -> (Persian prompt, validation kind)."""
from __future__ import annotations

import re

from app.utils.validators import is_http_url, parse_positive_float, parse_positive_int, to_ascii_digits

SPECS: dict[str, tuple[str, str]] = {
    "support_url": ("نام کاربری یا لینک پشتیبانی (مثلاً @Viva_VPN_ir)", "contact"),
    "channel_url": ("لینک کانال اصلی", "url"),
    "store_description": ("توضیحات فروشگاه", "text"),
    "welcome_message": ("متن پیام خوش‌آمد (می‌توانید {support} را برای نام پشتیبانی بگذارید؛ HTML ساده مجاز)", "text"),
    "rules_text": ("متن قوانین", "text"),
    "tutorial_text": ("متن آموزش اتصال", "text"),
    "required_channel_id": ("شناسه عددی (-100…) یا @username کانال اجباری", "chatid"),
    "required_channel_url": ("لینک عضویت/دعوت کانال (برای کانال خصوصی لینک دعوت)", "url"),
    "referral_commission_percent": ("درصد پاداش معرفی (۰ تا ۱۰۰)", "percent"),
    "stars_to_toman_rate": ("نرخ تبدیل: هر ۱ Star چند تومان؟ (عدد صحیح)", "rate"),
    "referral_terms": ("متن شرایط سیستم معرفی", "text"),
    "trial_traffic_gb": ("حجم سرویس تست به گیگابایت (مثلاً 0.5)", "float"),
    "trial_days": ("مدت سرویس تست به روز", "int"),
    "trial_group_ids": ("شناسه‌ی گروه‌های EMAD سرویس تست، با کاما (مثلاً 1,2)", "groups"),
    "card_number": ("شماره کارت برای کارت‌به‌کارت", "card"),
    "card_holder": ("نام صاحب کارت", "text"),
    "topup_min_toman": ("حداقل مبلغ افزایش موجودی (تومان)", "int"),
    "topup_max_toman": ("حداکثر مبلغ افزایش موجودی (تومان)", "int"),
}
KEY_RE = "|".join(SPECS)


def validate(key: str, raw: str) -> tuple[bool, str]:
    """Returns (ok, normalized_value). '-' clears optional values (handled by the caller)."""
    kind, v = SPECS[key][1], raw.strip()
    if kind == "url":
        return is_http_url(v), v
    if kind == "contact":
        return (bool(re.fullmatch(r"@?[A-Za-z0-9_]{4,32}", v)) or is_http_url(v) or v.startswith("t.me/")), v
    if kind == "text":
        return 1 <= len(v) <= 3500, v
    if kind == "chatid":
        v = to_ascii_digits(v)
        return bool(re.fullmatch(r"-?\d{5,20}|@?[A-Za-z0-9_]{4,32}", v)), v
    if kind == "percent":
        n = parse_positive_int(v, allow_zero=True)
        return (n is not None and n <= 100), str(n)
    if kind == "rate":
        n = parse_positive_int(v)
        return n is not None, str(n)
    if kind == "int":
        n = parse_positive_int(v, allow_zero=True)
        return n is not None, str(n)
    if kind == "float":
        f = parse_positive_float(v)
        return f is not None, f"{f:g}" if f is not None else ""
    if kind == "card":
        d = re.sub(r"[\s-]", "", to_ascii_digits(v))
        return bool(re.fullmatch(r"\d{12,19}", d)), " ".join(d[i:i + 4] for i in range(0, len(d), 4))
    if kind == "groups":
        parts = [p for p in re.split(r"[,\s،]+", to_ascii_digits(v)) if p]
        return bool(parts) and all(p.isdigit() for p in parts), ",".join(parts)
    return False, v
