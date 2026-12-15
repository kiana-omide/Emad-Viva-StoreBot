"""Telegram Stars (XTR) payment logic: invoices, pre-checkout validation, successful payment."""
from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database import repositories as repo
from app.database.models import Order, OrderStatus
from app.utils.formatters import fmt_duration, fmt_traffic
from app.utils.validators import parse_invoice_payload

log = logging.getLogger(__name__)
CURRENCY = "XTR"


def invoice_kwargs(order: Order) -> dict:
    """Arguments for Bot.send_invoice. Stars: currency XTR, empty provider_token, one price item."""
    snap = order.plan_snapshot
    title = f"VIVA | {snap['name']}"[:32]
    description = f"حجم: {fmt_traffic(snap['traffic_gb'])} | مدت: {fmt_duration(snap['duration_days'])}"[:255]
    return {
        "title": title,
        "description": description,
        "payload": order.invoice_payload,
        "currency": CURRENCY,
        "prices": [{"label": snap["name"][:32], "amount": order.amount}],
        "provider_token": "",
    }


@dataclass
class PreCheckoutResult:
    ok: bool
    error: str = ""


@dataclass
class PaymentResult:
    status: str  # new | duplicate | rejected | overpay_duplicate
    order_id: int | None = None
    reason: str = ""


class PaymentService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._sf = session_factory

    async def validate_pre_checkout(self, *, user_id: int, payload: str, currency: str, total_amount: int, bypass_sales_gate: bool = False) -> PreCheckoutResult:
        """Fast DB-only check (Telegram requires an answer within 10 seconds)."""
        public_id = parse_invoice_payload(payload)
        if public_id is None:
            return PreCheckoutResult(False, "فاکتور نامعتبر است.")
        async with self._sf() as session:
            order = await repo.get_order_by_public_id(session, public_id)
            if order is None:
                return PreCheckoutResult(False, "سفارش پیدا نشد.")
            if order.telegram_user_id != user_id:
                return PreCheckoutResult(False, "این فاکتور برای حساب دیگری صادر شده است.")
            if currency != CURRENCY or order.currency != CURRENCY:
                return PreCheckoutResult(False, "ارز پرداخت نامعتبر است.")
            if total_amount != order.amount:
                return PreCheckoutResult(False, "مبلغ فاکتور با سفارش مطابقت ندارد.")
            if order.status != OrderStatus.PENDING:
                return PreCheckoutResult(False, "این سفارش قبلاً پردازش شده یا لغو شده است.")
            enabled, maintenance = (
                (await repo.get_setting(session, "sales_enabled", "0")) == "1",
                (await repo.get_setting(session, "maintenance", "0")) == "1",
            )
            if (maintenance or not enabled) and not bypass_sales_gate:
                return PreCheckoutResult(False, "فروش موقتاً متوقف است.")
            plan = order.plan
            if plan is not None and not plan.is_active:
                return PreCheckoutResult(False, "این پلن دیگر موجود نیست.")
        return PreCheckoutResult(True)

    async def handle_successful_payment(
        self, *, user_id: int, payload: str, currency: str, total_amount: int, charge_id: str
    ) -> PaymentResult:
        """Mark the order paid exactly once. Delivery is triggered by the caller afterwards."""
        public_id = parse_invoice_payload(payload)
        if public_id is None or not charge_id:
            log.error("successful_payment with invalid payload/charge id user=%s", user_id)
            return PaymentResult("rejected", reason="invalid payload")
        async with self._sf() as session, session.begin():
            order = await repo.get_order_by_public_id(session, public_id)
            if order is None:
                await repo.record_payment_event(session, charge_id, None, "orphan_payment")
                return PaymentResult("rejected", reason="unknown order")
            if order.telegram_user_id != user_id or currency != CURRENCY or total_amount != order.amount:
                await repo.record_payment_event(session, charge_id, order.id, "mismatched_payment")
                log.error("payment mismatch order=%s", order.public_order_id)
                return PaymentResult("rejected", order.id, "mismatch")
            fresh = await repo.record_payment_event(session, charge_id, order.id, "successful_payment")
            if not fresh:
                return PaymentResult("duplicate", order.id)
            if order.telegram_payment_charge_id and order.telegram_payment_charge_id != charge_id:
                # a second, different payment for an already paid order -> needs manual refund
                await repo.record_payment_event(session, charge_id, order.id, "extra_payment")
                return PaymentResult("overpay_duplicate", order.id, "second payment for same order")
            result = await session.execute(
                update(Order)
                .where(Order.id == order.id, Order.status.in_([OrderStatus.PENDING, OrderStatus.CANCELLED]))
                .values(status=OrderStatus.PAID, telegram_payment_charge_id=charge_id, paid_at=repo.utcnow())
            )
            if result.rowcount != 1:
                return PaymentResult("duplicate", order.id)
            return PaymentResult("new", order.id)
