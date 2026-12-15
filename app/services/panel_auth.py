"""Authentication for the EMAD (PasarGuard) panel API.

Verified against PasarGuard panel source (app/routers/authentication.py):
API keys that start with "pg_key_" are accepted through the `X-Api-Key` header
(or `Authorization: ApiKey <key>`). They are NOT JWT bearer tokens, so
`Authorization: Bearer pg_key_...` does not work. Keys must be sent on every request;
no login call is needed.

NOTE: every authenticated request increments the key's usage counter on the panel. Do not
set a `max_requests` limit on this key in the panel or it will eventually stop working.
"""
from __future__ import annotations


class ApiKeyAuth:
    header_name = "X-Api-Key"

    def __init__(self, api_key: str):
        if not api_key:
            raise ValueError("API key is empty")
        self._api_key = api_key

    def headers(self) -> dict[str, str]:
        return {self.header_name: self._api_key}

    def __repr__(self) -> str:  # never leak the key
        return "ApiKeyAuth(<redacted>)"
