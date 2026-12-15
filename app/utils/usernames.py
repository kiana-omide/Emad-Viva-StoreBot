"""Deterministic panel usernames derived from the public order id.

Deterministic naming makes provisioning retries idempotent: a retry after a crash
looks for the same username instead of creating a second account."""
from __future__ import annotations

import re
import secrets

_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no ambiguous characters


def new_public_order_id() -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(10))


def panel_username_for_order(public_order_id: str) -> str:
    clean = re.sub(r"[^a-z0-9]", "", public_order_id.lower())
    return f"viva_{clean}"
