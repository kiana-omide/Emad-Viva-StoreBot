import pathlib
import re

import pytest

from app.config.settings import ConfigError, Settings, normalize_database_url, parse_admin_ids
from tests.conftest import API_KEY, TOKEN, make_env

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_minimal_env_without_api_id_or_hash():
    s = Settings.from_env(make_env("postgres://u:p@h:5432/db"))
    assert s.admin_ids == (1001, 1002)
    assert s.database_url == "postgresql+asyncpg://u:p@h:5432/db"
    assert s.api_key_format_ok
    assert s.panel_url == "https://panel.test"
    assert s.port == 8080


def test_default_panel_url_and_optional_values():
    env = make_env("postgresql://x/y")
    del env["EMAD_PANEL_URL"]
    s = Settings.from_env(env)
    assert s.panel_url == "https://emad-omid5-production.up.railway.app"
    assert s.public_channel_url == "https://t.me/Viva_VPN_iran"
    assert s.public_bot_username == "viva_vpn_Ibot"


def test_missing_required_variables():
    with pytest.raises(ConfigError) as e:
        Settings.from_env({})
    for name in ("BOT_TOKEN", "ADMIN_ID", "EMAD_API_KEY"):
        assert name in str(e.value)


@pytest.mark.parametrize("bad", ["abc", "12", "1,x"])
def test_bad_admin_ids(bad):
    with pytest.raises(ConfigError):
        parse_admin_ids(bad)


def test_admin_ids_multiple_and_dedup():
    assert parse_admin_ids("111, 222;333 111") == (111, 222, 333)


def test_http_panel_rejected_but_localhost_allowed():
    with pytest.raises(ConfigError):
        Settings.from_env(make_env("sqlite:///x", EMAD_PANEL_URL="http://example.com"))
    assert Settings.from_env(make_env("sqlite:///x", EMAD_PANEL_URL="http://localhost:8000/")).panel_url == "http://localhost:8000"


def test_bad_token_rejected():
    with pytest.raises(ConfigError):
        Settings.from_env(make_env("sqlite:///x", BOT_TOKEN="not-a-token"))


def test_repr_never_leaks_secrets():
    r = repr(Settings.from_env(make_env("postgresql://u:secretpw@h/db")))
    assert TOKEN not in r and API_KEY not in r and "secretpw" not in r


def test_normalize_database_url():
    assert normalize_database_url("postgres://a/b").startswith("postgresql+asyncpg://")
    assert normalize_database_url("sqlite+aiosqlite:///x.db") == "sqlite+aiosqlite:///x.db"


def test_no_forbidden_telegram_libraries():
    """Bot API only: no Telethon / Pyrogram / MTProto sessions, no API_ID / API_HASH usage."""
    for f in (ROOT / "app").rglob("*.py"):
        text = f.read_text()
        assert not re.search(r"^\s*(import|from)\s+(telethon|pyrogram)", text, re.M), f
        assert not re.search(r"environ.*API_(ID|HASH)|getenv\(.API_(ID|HASH)", text), f
    reqs = (ROOT / "requirements.txt").read_text().lower()
    assert "telethon" not in reqs and "pyrogram" not in reqs
