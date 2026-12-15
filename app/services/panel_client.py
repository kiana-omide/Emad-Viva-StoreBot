"""Thin async HTTP adapter for the EMAD panel. The rest of the bot never builds URLs itself."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from app.services.panel_auth import ApiKeyAuth

log = logging.getLogger(__name__)


class PanelError(Exception):
    """Base error. `retryable` tells the delivery worker whether trying again can help."""

    retryable = True
    user_safe_code = "panel_error"

    def __init__(self, message: str = "", status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class PanelUnavailable(PanelError):
    user_safe_code = "unavailable"


class PanelAuthError(PanelError):
    retryable = True  # admin can fix the key, then the retry succeeds
    user_safe_code = "auth"


class PanelPermissionError(PanelError):
    retryable = True
    user_safe_code = "permission"


class PanelNotFound(PanelError):
    retryable = False
    user_safe_code = "not_found"


class PanelConflict(PanelError):
    retryable = False
    user_safe_code = "conflict"


class PanelBadRequest(PanelError):
    retryable = True  # e.g. deleted group: admin edits the plan and retries
    user_safe_code = "bad_request"


def _detail(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        d = data.get("detail") if isinstance(data, dict) else data
        return str(d)[:300]
    except Exception:
        return resp.text[:200]


class PanelClient:
    def __init__(
        self,
        base_url: str,
        auth: ApiKeyAuth,
        *,
        timeout: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
        get_retries: int = 3,
    ):
        self._base_url = base_url.rstrip("/")
        self._auth = auth
        self._get_retries = get_retries
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            timeout=httpx.Timeout(timeout, connect=10.0),
            transport=transport,
            headers={"Accept": "application/json"},
            follow_redirects=False,
        )

    @property
    def base_url(self) -> str:
        return self._base_url

    async def close(self) -> None:
        await self._client.aclose()

    async def request(self, method: str, path: str, *, json: Any = None, params: dict | None = None) -> Any:
        attempts = self._get_retries if method.upper() == "GET" else 1
        last: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                resp = await self._client.request(method, path, json=json, params=params, headers=self._auth.headers())
            except httpx.HTTPError as exc:
                last = PanelUnavailable(f"network error: {type(exc).__name__}")
            else:
                if resp.status_code >= 500 or resp.status_code == 429:
                    last = PanelUnavailable(f"panel returned {resp.status_code}", resp.status_code)
                else:
                    return self._handle(resp)
            if attempt < attempts:
                await asyncio.sleep(0.5 * 2 ** (attempt - 1))
        assert last is not None
        log.warning("panel request failed method=%s path=%s error=%s", method, path.split("?")[0], last)
        raise last

    @staticmethod
    def _handle(resp: httpx.Response) -> Any:
        code = resp.status_code
        if 200 <= code < 300:
            if code == 204 or not resp.content:
                return None
            try:
                return resp.json()
            except ValueError as exc:
                raise PanelError("panel returned a non-JSON response", code) from exc
        detail = _detail(resp)
        if code == 401:
            raise PanelAuthError("credentials rejected by panel", code)
        if code == 403:
            raise PanelPermissionError(f"permission denied: {detail}", code)
        if code == 404:
            raise PanelNotFound(detail, code)
        if code == 409:
            raise PanelConflict(detail, code)
        if code in (400, 422):
            raise PanelBadRequest(detail, code)
        raise PanelError(f"unexpected status {code}: {detail}", code)
