import json
from datetime import datetime, timezone

import httpx
import pytest

from app.services.group_service import GroupService
from app.services.panel_auth import ApiKeyAuth
from app.services.panel_client import (
    PanelAuthError, PanelBadRequest, PanelClient, PanelConflict, PanelError, PanelNotFound, PanelUnavailable,
)
from app.services.subscription_service import normalize_subscription_url
from app.services.user_service import GB, UserService, build_create_payload, traffic_bytes
from tests.conftest import API_KEY


def test_auth_uses_x_api_key_header_not_bearer():
    h = ApiKeyAuth(API_KEY).headers()
    assert h == {"X-Api-Key": API_KEY}
    assert "Authorization" not in h
    assert API_KEY not in repr(ApiKeyAuth(API_KEY))


def test_traffic_converted_to_exact_bytes():
    assert traffic_bytes(30) == 30 * GB == 32212254720
    assert traffic_bytes(0.5) == 536870912
    assert traffic_bytes(0) == 0


def test_create_payload_shape_matches_panel_schema():
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    p = build_create_payload("viva_abc", [1, 2], 30, 30, "VIVA order:abc", now)
    assert p["username"] == "viva_abc" and p["status"] == "active"
    assert p["group_ids"] == [1, 2] and p["data_limit"] == 32212254720
    assert p["expire"] == "2026-01-31T12:00:00Z"
    assert p["data_limit_reset_strategy"] == "no_reset"
    unlimited = build_create_payload("viva_abc", [1], 0, 0, "n", now)
    assert unlimited["expire"] == 0 and unlimited["data_limit"] == 0


async def test_requests_carry_api_key(ctx, panel_fake):
    groups = await ctx.groups.list_groups(refresh=True)
    assert [g.name for g in groups] == ["viva-std", "viva-pro"]
    assert panel_fake.seen_headers[-1]["x-api-key"] == API_KEY
    assert "authorization" not in panel_fake.seen_headers[-1]


async def test_group_pagination():
    calls = []

    def handler(req: httpx.Request):
        off = int(req.url.params["offset"])
        calls.append(off)
        items = [{"id": i, "name": f"g{i}"} for i in range(off, min(off + 100, 150))]
        return httpx.Response(200, json={"groups": items, "total": 150})

    c = PanelClient("https://p.test", ApiKeyAuth(API_KEY), transport=httpx.MockTransport(handler))
    assert len(await GroupService(c).list_groups()) == 150 and calls == [0, 100]
    await c.close()


async def test_error_mapping():
    codes = {401: PanelAuthError, 404: PanelNotFound, 409: PanelConflict, 400: PanelBadRequest, 422: PanelBadRequest}
    for code, exc in codes.items():
        c = PanelClient("https://p.test", ApiKeyAuth(API_KEY), transport=httpx.MockTransport(lambda r, code=code: httpx.Response(code, json={"detail": "x"})))
        with pytest.raises(exc):
            await c.request("POST", "/api/user", json={})
        await c.close()


async def test_get_is_retried_but_post_is_not():
    counts = {"GET": 0, "POST": 0}

    def handler(req):
        counts[req.method] += 1
        return httpx.Response(503)

    c = PanelClient("https://p.test", ApiKeyAuth(API_KEY), transport=httpx.MockTransport(handler), get_retries=3)
    with pytest.raises(PanelUnavailable):
        await c.request("GET", "/api/groups")
    with pytest.raises(PanelUnavailable):
        await c.request("POST", "/api/user", json={})
    assert counts == {"GET": 3, "POST": 1}
    await c.close()


async def test_network_error_is_unavailable():
    def handler(req):
        raise httpx.ConnectError("boom")

    c = PanelClient("https://p.test", ApiKeyAuth(API_KEY), transport=httpx.MockTransport(handler), get_retries=1)
    with pytest.raises(PanelUnavailable):
        await c.request("GET", "/api/groups")
    await c.close()


async def test_create_or_adopt(ctx, panel_fake):
    users = UserService(ctx.panel)
    payload = build_create_payload("viva_x1", [1], 1, 1, "VIVA order:x1 tg:1")
    first = await users.create_or_adopt(payload, "order:x1")
    again = await users.create_or_adopt(payload, "order:x1")  # retry after a crash
    assert again.subscription_url == first.subscription_url and len(panel_fake.users) == 1
    # an unrelated account with the same username must never be hijacked
    panel_fake.users["viva_x2"] = {"username": "viva_x2", "note": "someone else", "subscription_url": "https://panel.test/sub/z", "id": 9}
    with pytest.raises(PanelError):
        await users.create_or_adopt(build_create_payload("viva_x2", [1], 1, 1, "VIVA order:x2"), "order:x2")


def test_relative_subscription_url_is_joined_with_panel_base():
    assert normalize_subscription_url("/sub/abc", "https://panel.test/") == "https://panel.test/sub/abc"
    assert normalize_subscription_url("https://other.test/sub/abc", "https://panel.test") == "https://other.test/sub/abc"
    assert normalize_subscription_url("", "https://panel.test") == ""
