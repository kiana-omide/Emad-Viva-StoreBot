"""Group listing from the live panel (never hardcoded)."""
from __future__ import annotations

import time
from dataclasses import dataclass

from app.services.panel_client import PanelClient


@dataclass(frozen=True)
class PanelGroup:
    id: int
    name: str
    is_disabled: bool = False
    total_users: int = 0


class GroupService:
    def __init__(self, client: PanelClient, ttl: float = 300.0):
        self._client = client
        self._ttl = ttl
        self._cache: tuple[float, list[PanelGroup]] | None = None

    async def list_groups(self, *, refresh: bool = False) -> list[PanelGroup]:
        if not refresh and self._cache and time.monotonic() - self._cache[0] < self._ttl:
            return self._cache[1]
        groups: list[PanelGroup] = []
        offset, page = 0, 100
        while True:
            data = await self._client.request("GET", "/api/groups", params={"offset": offset, "limit": page})
            items = (data or {}).get("groups", [])
            for g in items:
                groups.append(
                    PanelGroup(
                        id=int(g["id"]),
                        name=str(g["name"]),
                        is_disabled=bool(g.get("is_disabled", False)),
                        total_users=int(g.get("total_users", 0) or 0),
                    )
                )
            total = int((data or {}).get("total", len(groups)))
            offset += page
            if not items or offset >= total:
                break
        self._cache = (time.monotonic(), groups)
        return groups

    async def names(self) -> dict[int, str]:
        """Best-effort id->name map for display; never raises."""
        try:
            return {g.id: g.name for g in await self.list_groups()}
        except Exception:
            if self._cache:
                return {g.id: g.name for g in self._cache[1]}
            return {}

    async def missing_ids(self, ids: list[int]) -> list[int]:
        existing = {g.id for g in await self.list_groups(refresh=True) if not g.is_disabled}
        return [i for i in ids if i not in existing]
