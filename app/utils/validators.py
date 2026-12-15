from __future__ import annotations

import re
from urllib.parse import urlparse

_ORDER_RE = re.compile(r"^[a-z0-9]{6,20}$")
PAYLOAD_PREFIX = "ord:"


def parse_invoice_payload(payload: str) -> str | None:
    if not payload or not payload.startswith(PAYLOAD_PREFIX):
        return None
    public_id = payload[len(PAYLOAD_PREFIX):]
    return public_id if _ORDER_RE.match(public_id) else None


def make_invoice_payload(public_order_id: str) -> str:
    return PAYLOAD_PREFIX + public_order_id


def is_http_url(value: str | None) -> bool:
    if not value:
        return False
    p = urlparse(value.strip())
    return p.scheme in ("http", "https") and bool(p.netloc) and " " not in value.strip()


def to_ascii_digits(text: str) -> str:
    """Persian/Arabic-Indic digits -> ASCII so admins can type numbers naturally."""
    table = {ord(c): str(i) for i, c in enumerate("۰۱۲۳۴۵۶۷۸۹")}
    table.update({ord(c): str(i) for i, c in enumerate("٠١٢٣٤٥٦٧٨٩")})
    return text.translate(table).replace("٫", ".").strip()


def parse_positive_float(text: str, *, allow_zero: bool = False) -> float | None:
    try:
        v = float(to_ascii_digits(text))
    except ValueError:
        return None
    if v < 0 or (v == 0 and not allow_zero) or v > 10_000_000:
        return None
    return v


def parse_positive_int(text: str, *, allow_zero: bool = False) -> int | None:
    try:
        v = int(to_ascii_digits(text))
    except ValueError:
        return None
    if v < 0 or (v == 0 and not allow_zero) or v > 10_000_000:
        return None
    return v
