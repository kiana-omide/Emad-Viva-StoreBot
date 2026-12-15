import logging

from aiohttp.test_utils import TestClient, TestServer
from cryptography.fernet import Fernet

from app.config.logging import RedactingFilter, redact
from app.utils.security import SecretBox
from app.web.health import make_app
from tests.conftest import API_KEY, TOKEN


async def test_health_endpoint_exact_response():
    async with TestClient(TestServer(make_app())) as client:
        resp = await client.get("/health")
        assert resp.status == 200
        body = await resp.json()
        assert body == {"ok": True, "service": "emad-viva-storebot"}
        text = await resp.text()
        assert TOKEN not in text and API_KEY not in text


def test_redaction_of_secrets_and_subscription_urls():
    line = f"token {TOKEN} key {API_KEY} X-Api-Key: {API_KEY} link https://panel.test/sub/abcdef123456 end"
    out = redact(line)
    assert TOKEN not in out and API_KEY not in out and "abcdef123456" not in out


def test_logging_filter_redacts_formatted_args():
    rec = logging.LogRecord("x", logging.INFO, "f", 1, "sub %s", ("https://p.test/sub/SECRETTOKEN",), None)
    RedactingFilter().filter(rec)
    assert "SECRETTOKEN" not in rec.getMessage()


def test_secretbox_roundtrip_and_passthrough():
    box = SecretBox(Fernet.generate_key().decode())
    enc = box.encrypt("https://p.test/sub/x")
    assert enc.startswith("enc:") and box.decrypt(enc) == "https://p.test/sub/x"
    plain = SecretBox(None)
    assert plain.encrypt("a") == "a" and plain.decrypt("a") == "a"
