"""Environment configuration. Only BOT_TOKEN, ADMIN_ID, EMAD_PANEL_URL and
EMAD_API_KEY (plus DATABASE_URL on Railway) are needed; everything else has a
safe default. Telegram API_ID / API_HASH are never used."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

DEFAULT_PANEL_URL = "https://emad-omid5-production.up.railway.app"
DEFAULT_CHANNEL_URL = "https://t.me/Viva_VPN_iran"
DEFAULT_BOT_USERNAME = "viva_vpn_Ibot"

_API_KEY_RE = re.compile(r"^pg_key_[0-9a-fA-F-]{36}$")
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class ConfigError(Exception):
    """Raised when required configuration is missing or invalid."""


def normalize_database_url(url: str) -> str:
    """Railway provides postgres:// or postgresql://; SQLAlchemy async needs asyncpg."""
    url = url.strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://"):]
    return url


def parse_admin_ids(raw: str) -> tuple[int, ...]:
    ids: list[int] = []
    for part in re.split(r"[,\s;]+", raw.strip()):
        if not part:
            continue
        if not re.fullmatch(r"\d{3,15}", part):
            raise ConfigError("ADMIN_ID must contain numeric Telegram IDs separated by commas")
        ids.append(int(part))
    if not ids:
        raise ConfigError("ADMIN_ID is required")
    return tuple(dict.fromkeys(ids))


def normalize_panel_url(raw: str) -> str:
    raw = raw.strip().rstrip("/")
    parsed = urlparse(raw)
    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        raise ConfigError("EMAD_PANEL_URL must be a full URL such as https://panel.example.com")
    if parsed.scheme != "https" and parsed.hostname not in _LOCAL_HOSTS:
        raise ConfigError("EMAD_PANEL_URL must use HTTPS")
    return raw


@dataclass(frozen=True)
class Settings:
    bot_token: str = field(repr=False)
    admin_ids: tuple[int, ...]
    panel_url: str
    panel_api_key: str = field(repr=False)
    database_url: str = field(repr=False)
    port: int = 8080
    log_level: str = "INFO"
    public_channel_url: str = DEFAULT_CHANNEL_URL
    public_bot_username: str = DEFAULT_BOT_USERNAME
    support_url: str = ""
    fernet_key: str | None = field(default=None, repr=False)
    timezone: str = "Asia/Tehran"
    project_name: str = "EMAD-Viva-StoreBot"
    max_delivery_attempts: int = 12

    @property
    def api_key_format_ok(self) -> bool:
        return bool(_API_KEY_RE.match(self.panel_api_key))

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Settings":
        e = os.environ if env is None else env
        missing = [k for k in ("BOT_TOKEN", "ADMIN_ID", "EMAD_API_KEY", "DATABASE_URL") if not e.get(k, "").strip()]
        if missing:
            raise ConfigError("Missing required environment variables: " + ", ".join(missing))
        token = e["BOT_TOKEN"].strip()
        if not re.fullmatch(r"\d{5,}:[A-Za-z0-9_-]{20,}", token):
            raise ConfigError("BOT_TOKEN has an invalid format")
        try:
            port = int(e.get("PORT", "8080"))
        except ValueError as exc:
            raise ConfigError("PORT must be an integer") from exc
        level = (e.get("LOG_LEVEL") or "INFO").strip().upper() or "INFO"
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ConfigError("LOG_LEVEL is invalid")
        return cls(
            bot_token=token,
            admin_ids=parse_admin_ids(e["ADMIN_ID"]),
            panel_url=normalize_panel_url(e.get("EMAD_PANEL_URL") or DEFAULT_PANEL_URL),
            panel_api_key=e["EMAD_API_KEY"].strip(),
            database_url=normalize_database_url(e["DATABASE_URL"]),
            port=port,
            log_level=level,
            public_channel_url=(e.get("PUBLIC_CHANNEL_URL") or DEFAULT_CHANNEL_URL).strip(),
            public_bot_username=(e.get("PUBLIC_BOT_USERNAME") or DEFAULT_BOT_USERNAME).strip().lstrip("@"),
            support_url=(e.get("SUPPORT_URL") or "").strip(),
            fernet_key=(e.get("FERNET_KEY") or "").strip() or None,
        )
