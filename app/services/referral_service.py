"""Referral codes, one-time attribution, 10% commission (integer Toman) and reversal.

Rounding rule (documented): commission = eligible_toman * percent // 100  (floor, integers only)."""
from __future__ import annotations

import logging
import re
import secrets

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database import repositories as repo
from app.database.models import Customer, Order, OrderStatus, ReferralCommission
from app.services import settings_service as cfg
from app.services import wallet_service

log = logging.getLogger(__name__)
REF_PREFIX = "ref_"
_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{6,40}$")
EXCLUDED_METHODS = {"trial", "admin_free"}


def parse_start_param(param: str | None) -> str | None:
    if not param or not param.startswith(REF_PREFIX):
        return None
    code = param[len(REF_PREFIX):]
    return code if _CODE_RE.match(code) else None


def commission_for(eligible_toman: int, percent: int) -> int:
    return eligible_toman * percent // 100


def referral_link(bot_username: str, code: str) -> str:
    return f"https://t.me/{bot_username}?start={REF_PREFIX}{code}"   # <= 64 chars, allowed charset


async def new_unique_code(session: AsyncSession) -> str:
    for _ in range(10):
        code = secrets.token_urlsafe(9)  # 12 chars, cryptographically random, A-Za-z0-9_-
        if not (await session.execute(select(Customer.id).where(Customer.referral_code == code))).first():
            return code
    raise RuntimeError("could not allocate referral code")


async def get_or_create_customer(session: AsyncSession, tg_id: int, username: str | None, first_name: str | None) -> tuple[Customer, bool]:
    """Idempotent /start registration: never duplicates, never resets existing data."""
    c = await repo.get_customer(session, tg_id)
    if c is not None:
        c.username, c.first_name = username, first_name
        if not c.referral_code:
            c.referral_code = await new_unique_code(session)
        await session.flush()
        return c, False
    try:
        async with session.begin_nested():
            c = Customer(telegram_id=tg_id, username=username, first_name=first_name, referral_code=await new_unique_code(session))
            session.add(c)
            await session.flush()
        return c, True
    except IntegrityError:  # concurrent /start created it first
        return await repo.get_customer(session, tg_id), False


async def note_referral_param(session: AsyncSession, customer: Customer, is_new: bool, code: str | None) -> None:
    """Only a brand-new customer can carry a pending inviter; existing users never get re-attributed."""
    if code and is_new and customer.referred_by_user_id is None and customer.pending_referral_code is None:
        customer.pending_referral_code = code


async def attribute_pending(session: AsyncSession, customer: Customer) -> bool:
    """Convert pending code to permanent attribution (after membership is verified)."""
    code = customer.pending_referral_code
    if not code or customer.referred_by_user_id is not None:
        customer.pending_referral_code = None
        return False
    referrer = (await session.execute(select(Customer).where(Customer.referral_code == code))).scalar_one_or_none()
    customer.pending_referral_code = None
    if referrer is None or referrer.telegram_id == customer.telegram_id:
        return False  # invalid code or self-referral
    customer.referred_by_user_id = referrer.telegram_id
    customer.referred_at = repo.utcnow()
    await session.flush()
    return True


async def stats(session: AsyncSession, referrer_id: int) -> dict:
    total = (await session.execute(select(func.count(Customer.id)).where(Customer.referred_by_user_id == referrer_id))).scalar_one()
    buyers = (await session.execute(select(func.count(func.distinct(ReferralCommission.referred_telegram_id))).where(
        ReferralCommission.referrer_telegram_id == referrer_id, ReferralCommission.status != "PENDING"))).scalar_one()
    credited = (await session.execute(select(func.coalesce(func.sum(ReferralCommission.commission_amount_toman - ReferralCommission.recovered_toman - ReferralCommission.reversed_toman), 0)).where(
        ReferralCommission.referrer_telegram_id == referrer_id, ReferralCommission.status.in_(["CREDITED", "PARTIALLY_REVERSED", "RECOVERY_PENDING", "REVERSED"])))).scalar_one()
    pending = (await session.execute(select(func.coalesce(func.sum(ReferralCommission.commission_amount_toman), 0)).where(
        ReferralCommission.referrer_telegram_id == referrer_id, ReferralCommission.status == "PENDING"))).scalar_one()
    return {"count": total, "buyers": buyers, "credited": int(credited), "pending": int(pending)}


class ReferralService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], notifier=None):
        self._sf, self._notifier = session_factory, notifier

    async def eligible_amount(self, session: AsyncSession, order: Order) -> int | None:
        if order.payment_method == "wallet":
            return int(order.amount)
        if order.payment_method == "stars":
            if order.eligible_amount_toman:
                return int(order.eligible_amount_toman)
            rate = (await cfg.get(session, "stars_to_toman_rate")).strip()
            if rate.isdigit() and int(rate) > 0:
                return int(order.amount) * int(rate)   # explicit admin-configured rate only
        return None

    async def award_for_order(self, order_id: int) -> str:
        """Idempotent. Returns: credited | pending_no_rate | skipped | duplicate."""
        notice = None
        async with self._sf() as session, session.begin():
            order = await repo.get_order(session, order_id)
            if order is None or order.status != OrderStatus.DELIVERED or order.payment_method in EXCLUDED_METHODS:
                return "skipped"
            buyer = await repo.get_customer(session, order.telegram_user_id)
            if buyer is None or buyer.referred_by_user_id is None or buyer.referred_by_user_id == buyer.telegram_id:
                return "skipped"
            if not await cfg.get_bool(session, "referral_enabled"):
                return "skipped"
            referrer = await repo.get_customer(session, buyer.referred_by_user_id)
            if referrer is None:
                return "skipped"
            if (await session.execute(select(ReferralCommission.id).where(ReferralCommission.order_id == order.id))).first():
                return "duplicate"
            percent = await cfg.get_int(session, "referral_commission_percent", 10)
            eligible = await self.eligible_amount(session, order)
            row = ReferralCommission(referrer_telegram_id=referrer.telegram_id, referred_telegram_id=buyer.telegram_id,
                                     order_id=order.id, purchase_type="purchase", eligible_amount_toman=eligible,
                                     commission_percent=percent, commission_amount_toman=0, status="PENDING")
            try:
                async with session.begin_nested():
                    session.add(row)
                    await session.flush()
            except IntegrityError:
                return "duplicate"
            if eligible is None:
                row.note = "no valid Toman equivalent (configure stars_to_toman_rate)"
                notice = ("admin", f"⚠️ پاداش معرفی سفارش {order.public_order_id} قابل محاسبه نیست: نرخ تبدیل Stars به تومان تنظیم نشده. "
                                   "از «🤝 مدیریت معرفی» نرخ را بگذارید و «پردازش پاداش‌های در انتظار» را بزنید.")
                result = "pending_no_rate"
            else:
                notice = await self._credit(session, row, referrer, buyer, order, eligible, percent)
                result = "credited" if notice else "skipped"
        await self._send(notice)
        return result

    async def _credit(self, session, row, referrer, buyer, order, eligible, percent):
        amount = commission_for(eligible, percent)
        row.eligible_amount_toman, row.commission_percent, row.commission_amount_toman = eligible, percent, amount
        if amount <= 0:
            row.status, row.note = "CREDITED", "zero commission"
            row.credited_at = repo.utcnow()
            return None
        withheld = min(referrer.referral_recovery_due or 0, amount)   # repay earlier reversals first
        if withheld:
            referrer.referral_recovery_due -= withheld
            row.recovered_toman = withheld
        net = amount - withheld
        res = None
        if net > 0:
            res = await wallet_service.apply(session, referrer.telegram_id, net, "referral_commission", f"refcomm:{order.id}",
                                             reference=order.public_order_id, note=f"{percent}% of {eligible}")
            if res.status == "duplicate":
                return None
        row.status, row.credited_at = "CREDITED", repo.utcnow()
        row.wallet_transaction_id = res.tx_id if res else None
        balance = res.balance if res else await wallet_service.get_balance(session, referrer.telegram_id)
        return ("user", referrer.telegram_id, eligible, net, balance)

    async def settle_pending(self) -> int:
        """After the admin configures stars_to_toman_rate: compute and credit PENDING rows."""
        done, notices = 0, []
        async with self._sf() as session, session.begin():
            rows = (await session.execute(select(ReferralCommission).where(ReferralCommission.status == "PENDING").limit(200))).scalars().all()
            for row in rows:
                order = await repo.get_order(session, row.order_id)
                eligible = await self.eligible_amount(session, order)
                if eligible is None:
                    continue
                referrer = await repo.get_customer(session, row.referrer_telegram_id)
                buyer = await repo.get_customer(session, row.referred_telegram_id)
                percent = await cfg.get_int(session, "referral_commission_percent", 10)
                n = await self._credit(session, row, referrer, buyer, order, eligible, percent)
                row.note = "settled after rate configured"
                done += 1
                notices.append(n)
        for n in notices:
            await self._send(n)
        return done

    async def reverse_for_order(self, order_id: int, reason: str) -> str:
        """Refund/reversal: negative adjustment, history preserved, wallet never driven below zero."""
        async with self._sf() as session, session.begin():
            row = (await session.execute(select(ReferralCommission).where(ReferralCommission.order_id == order_id))).scalar_one_or_none()
            if row is None or row.status in ("REVERSED", "RECOVERY_PENDING", "PENDING"):
                if row is not None and row.status == "PENDING":
                    row.status, row.reversed_at, row.reversal_reason = "REVERSED", repo.utcnow(), reason[:200]
                    return "cancelled_pending"
                return "skipped"
            to_take = row.commission_amount_toman - row.recovered_toman   # what was really credited
            referrer = await repo.get_customer(session, row.referrer_telegram_id)
            available = min(referrer.wallet_balance, to_take)
            taken = 0
            if available > 0:
                r = await wallet_service.apply(session, referrer.telegram_id, -available, "referral_reversal", f"refrev:{order_id}",
                                               reference=str(order_id), note=reason[:200])
                taken = available if r.status == "ok" else 0
            shortfall = to_take - taken
            if shortfall > 0:
                referrer.referral_recovery_due += shortfall   # deducted from future rewards
            row.reversed_toman, row.reversed_at, row.reversal_reason = taken, repo.utcnow(), reason[:200]
            row.status = "RECOVERY_PENDING" if shortfall > 0 else "REVERSED"
            return row.status

    async def _send(self, notice) -> None:
        if not notice or self._notifier is None:
            return
        if notice[0] == "admin":
            await self._notifier.notify_admins(notice[1])
        else:
            _, uid, eligible, net, balance = notice
            await self._notifier.send_referral_reward(uid, eligible, net, balance)

    async def reconcile(self, limit: int = 50) -> int:
        """Safety net after crashes: delivered, referred, referral on, but no commission row yet."""
        async with self._sf() as session:
            ids = (await session.execute(
                select(Order.id).join(Customer, Customer.telegram_id == Order.telegram_user_id)
                .outerjoin(ReferralCommission, ReferralCommission.order_id == Order.id)
                .where(Order.status == OrderStatus.DELIVERED, Customer.referred_by_user_id.is_not(None),
                       ReferralCommission.id.is_(None), Order.payment_method.not_in(list(EXCLUDED_METHODS)))
                .limit(limit))).scalars().all()
        n = 0
        for oid in ids:
            if await self.award_for_order(oid) == "credited":
                n += 1
        return n
