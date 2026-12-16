"""Wallet in integer Toman. Every movement is a ledger row with a unique idempotency key,
written in the same transaction as the balance change, so retries can never double-apply."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Customer, WalletTransaction


@dataclass
class WalletResult:
    status: str  # ok | duplicate | insufficient
    balance: int = 0
    tx_id: int | None = None


async def get_balance(session: AsyncSession, telegram_id: int) -> int:
    return (await session.execute(select(Customer.wallet_balance).where(Customer.telegram_id == telegram_id))).scalar_one_or_none() or 0


async def apply(
    session: AsyncSession, telegram_id: int, amount: int, kind: str, key: str,
    reference: str | None = None, note: str | None = None, allow_negative: bool = False,
) -> WalletResult:
    """Add (amount>0) or subtract (amount<0) Toman. Must run inside a transaction."""
    if not isinstance(amount, int) or amount == 0:
        raise ValueError("wallet amount must be a non-zero integer (Toman)")
    tx = WalletTransaction(telegram_id=telegram_id, amount=amount, balance_after=0, kind=kind,
                           reference=reference, idempotency_key=key, note=note)
    try:
        async with session.begin_nested():
            session.add(tx)
            await session.flush()
    except IntegrityError:
        bal = await get_balance(session, telegram_id)
        return WalletResult("duplicate", bal)
    stmt = update(Customer).where(Customer.telegram_id == telegram_id).values(wallet_balance=Customer.wallet_balance + amount)
    if amount < 0 and not allow_negative:
        stmt = stmt.where(Customer.wallet_balance + amount >= 0)  # atomic: never below zero
    result = await session.execute(stmt)
    if result.rowcount != 1:
        await session.delete(tx)
        await session.flush()
        return WalletResult("insufficient", await get_balance(session, telegram_id))
    bal = await get_balance(session, telegram_id)
    tx.balance_after = bal
    await session.flush()
    return WalletResult("ok", bal, tx.id)


async def history(session: AsyncSession, telegram_id: int, limit: int = 10, offset: int = 0) -> list[WalletTransaction]:
    stmt = select(WalletTransaction).where(WalletTransaction.telegram_id == telegram_id).order_by(WalletTransaction.id.desc()).limit(limit).offset(offset)
    return list((await session.execute(stmt)).scalars())
