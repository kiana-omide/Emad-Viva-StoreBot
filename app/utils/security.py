"""Admin check and optional at-rest encryption for subscription URLs."""
from __future__ import annotations

from collections.abc import Iterable

_PREFIX = "enc:"


def is_admin(user_id: int | None, admin_ids: Iterable[int]) -> bool:
    return user_id is not None and user_id in set(admin_ids)


class SecretBox:
    """Encrypts subscription URLs at rest when FERNET_KEY is configured."""

    def __init__(self, key: str | None):
        self._fernet = None
        if key:
            from cryptography.fernet import Fernet

            self._fernet = Fernet(key.encode())

    @property
    def enabled(self) -> bool:
        return self._fernet is not None

    def encrypt(self, value: str) -> str:
        if not self._fernet or not value:
            return value
        return _PREFIX + self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, value: str) -> str:
        if not value or not value.startswith(_PREFIX):
            return value
        if not self._fernet:
            raise RuntimeError("Stored data is encrypted but FERNET_KEY is not set")
        return self._fernet.decrypt(value[len(_PREFIX):].encode()).decode()
