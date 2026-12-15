from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.types import Message, PreCheckoutQuery

from app.bot.keyboards.main import main_menu
from app.context import AppContext
from app.utils.formatters import esc
from app.utils.security import is_admin

log = logging.getLogger(__name__)
router = Router(name="payments")


@router.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery, ctx: AppContext) -> None:
    """Validation only. Approving here is NOT a payment; delivery waits for successful_payment."""
    try:
        result = await ctx.payments.validate_pre_checkout(
            user_id=query.from_user.id,
            payload=query.invoice_payload,
            currency=query.currency,
            total_amount=query.total_amount,
            bypass_sales_gate=is_admin(query.from_user.id, ctx.settings.admin_ids),
        )
    except Exception:
        log.exception("pre-checkout validation crashed")
        await query.answer(ok=False, error_message="خطای موقت. لطفاً دوباره تلاش کنید.")
        return
    if result.ok:
        await query.answer(ok=True)
    else:
        await query.answer(ok=False, error_message=result.error)


@router.message(F.successful_payment)
async def successful_payment(message: Message, ctx: AppContext) -> None:
    sp = message.successful_payment
    res = await ctx.payments.handle_successful_payment(
        user_id=message.from_user.id,
        payload=sp.invoice_payload,
        currency=sp.currency,
        total_amount=sp.total_amount,
        charge_id=sp.telegram_payment_charge_id,
    )
    log.info("successful_payment processed status=%s order_id=%s", res.status, res.order_id)
    if res.status == "new":
        await message.answer("✅ پرداخت شما با موفقیت تأیید شد.\n⚙️ در حال ساخت اشتراک… لطفاً چند ثانیه صبر کنید.")
        await ctx.subscriptions.provision_order(res.order_id)
    elif res.status == "duplicate":
        return  # Telegram redelivered the same event: nothing to do, no second account
    else:
        await ctx.notifier.notify_admins(
            "🚨 <b>پرداخت نیازمند بررسی دستی</b>\n"
            f"وضعیت: {esc(res.status)} ({esc(res.reason)})\n"
            f"کاربر: <code>{message.from_user.id}</code>\n"
            f"Charge ID: <code>{esc(sp.telegram_payment_charge_id)}</code>\n"
            f"مبلغ: {sp.total_amount} {esc(sp.currency)}"
        )
        await message.answer("پرداخت شما ثبت شد و برای بررسی به پشتیبانی ارجاع شد. لطفاً با پشتیبانی در تماس باشید.")
