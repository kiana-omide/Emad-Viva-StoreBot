"""Logging with redaction of secrets and subscription links."""
from __future__ import annotations

import logging
import re
import sys

_PATTERNS = [
    (re.compile(r"\d{5,}:[A-Za-z0-9_-]{25,}"), "<bot-token>"),
    (re.compile(r"pg_key_[0-9a-fA-F-]{8,}"), "<panel-api-key>"),
    (re.compile(r"(?i)(x-api-key|authorization)\s*[:=]\s*\S+"), r"\1=<redacted>"),
    (re.compile(r"https?://[^\s'\"<>]+/(?:sub|subscription)/[^\s'\"<>]+"), "<subscription-url>"),
]


def redact(text: str) -> str:
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = redact(record.getMessage())
            record.args = ()
        except Exception:  # never break logging
            pass
        return True


def setup_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(RedactingFilter())
    handler.setFormatter(
        logging.Formatter("%(asctime)s level=%(levelname)s logger=%(name)s msg=%(message)s")
    )
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx logs full URLs at INFO
    logging.getLogger("httpcore").setLevel(logging.WARNING)
