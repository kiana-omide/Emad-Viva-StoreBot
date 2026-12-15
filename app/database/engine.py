from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[2]


def make_engine(database_url: str) -> AsyncEngine:
    kwargs: dict = {"pool_pre_ping": True}
    if not database_url.startswith("sqlite"):
        kwargs.update(pool_size=5, max_overflow=5, pool_recycle=1800)
    return create_async_engine(database_url, **kwargs)


def make_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def ping_db(engine: AsyncEngine) -> bool:
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception:
        log.exception("database ping failed")
        return False


def _run_migrations(database_url: str) -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "app" / "database" / "migrations"))
    cfg.attributes["database_url"] = database_url
    command.upgrade(cfg, "head")


async def run_migrations(database_url: str, attempts: int = 5) -> None:
    """Apply Alembic migrations; retries because Postgres may still be starting on Railway."""
    for i in range(1, attempts + 1):
        try:
            await asyncio.to_thread(_run_migrations, database_url)
            log.info("database migrations applied")
            return
        except Exception:
            log.exception("migration attempt %s/%s failed", i, attempts)
            if i == attempts:
                raise
            await asyncio.sleep(min(2 * i, 10))
