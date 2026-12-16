"""Panel user operations (create / read / delete) with exact units and formats.

Verified against the PasarGuard panel models (app/models/user.py, app/routers/user.py):
  POST /api/user   body: username, status, group_ids[int], data_limit (BYTES, 0=unlimited),
                         expire (UTC datetime / unix seconds, 0 or null = unlimited),
                         data_limit_reset_strategy, note (<=500)
  GET  /api/user/{username}   -> includes `subscription_url`
  DELETE /api/user/{username}
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.services.panel_client import PanelClient, PanelConflict, PanelError

log = logging.getLogger(__name__)
GB = 1024 ** 3


@dataclass
class PanelUser:
    username: str
    panel_id: int | None
    subscription_url: str
    status: str
    data_limit: int
    expire: str | None
    note: str
    used_traffic: int = 0


def traffic_bytes(traffic_gb: float) -> int:
    return int(round(traffic_gb * GB)) if traffic_gb else 0


def expire_at(duration_days: int, now: datetime | None = None) -> datetime | None:
    if not duration_days:
        return None
    return (now or datetime.now(timezone.utc)) + timedelta(days=duration_days)


def build_create_payload(
    username: str, group_ids: list[int], traffic_gb: float, duration_days: int, note: str, now: datetime | None = None
) -> dict:
    exp = expire_at(duration_days, now)
    return {
        "username": username,
        "status": "active",
        "group_ids": [int(g) for g in group_ids],
        "data_limit": traffic_bytes(traffic_gb),
        "data_limit_reset_strategy": "no_reset",
        "expire": exp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if exp else 0,
        "note": note[:500],
    }


def parse_user(data: dict) -> PanelUser:
    return PanelUser(
        username=str(data.get("username", "")),
        panel_id=data.get("id"),
        subscription_url=str(data.get("subscription_url") or ""),
        status=str(data.get("status") or ""),
        data_limit=int(data.get("data_limit") or 0),
        expire=(str(data["expire"]) if data.get("expire") else None),
        note=str(data.get("note") or ""),
        used_traffic=int(data.get("used_traffic") or 0),
    )


class UserService:
    def __init__(self, client: PanelClient):
        self._client = client

    async def get_user(self, username: str) -> PanelUser:
        return parse_user(await self._client.request("GET", f"/api/user/{username}"))

    async def delete_user(self, username: str) -> None:
        await self._client.request("DELETE", f"/api/user/{username}")

    async def create_user(self, payload: dict) -> PanelUser:
        return parse_user(await self._client.request("POST", "/api/user", json=payload))

    async def create_or_adopt(self, payload: dict, order_marker: str) -> PanelUser:
        """Create the user; if a previous attempt already created it (409), adopt it.

        Adoption only happens when the existing user's note carries this order's marker,
        so we never hijack an unrelated account."""
        try:
            return await self.create_user(payload)
        except PanelConflict:
            existing = await self.get_user(payload["username"])
            if order_marker in existing.note:
                log.info("adopting panel user created by an earlier attempt username=%s", existing.username)
                return existing
            raise PanelError("username collision with an unrelated panel user")
