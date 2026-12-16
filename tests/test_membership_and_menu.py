import json

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.methods import AnswerCallbackQuery, SendMessage, SendPhoto, SetChatMenuButton, SetMyCommands
from aiogram.types import MenuButtonCommands, ReplyKeyboardMarkup, ReplyKeyboardRemove

from app.bot import commands
from app.bot.handlers.membership import STILL_NOT
from app.bot.keyboards import reply as rk
from app.database import repositories as repo
from app.services import referral_service as refs
from app.services.membership_service import is_active_member
from tests import tgutil as t
from tests.conftest import _DP, ADMINS, TOKEN, enable_membership


def _unthrottle():
    _DP["throttle"]._hits.clear()

U = 910001
WELCOME = ("👋 به Viva VPN خوش اومدی! 💛\n\n🌐 خرید و تمدید سرویس VPN\n⚡ اتصال پایدار و قیمت مناسب\n\n"
           "👇 برای خرید، تمدید یا دریافت راهنمایی، یکی از گزینه‌های زیر رو انتخاب کن.\n\n🛟 پشتیبانی: @Viva_VPN_ir")


def last_text(ctx, kind=SendMessage):
    return ctx.tg.sent(kind)[-1]


# ---------------- reply keyboard ----------------
def test_customer_keyboard_layout_styles_and_flags():
    kb = rk.customer_keyboard()
    assert [[b.text for b in row] for row in kb.keyboard] == [
        [rk.BUY], [rk.TRIAL, rk.ACCOUNT], [rk.TOPUP, rk.SUBS], [rk.REFERRAL, rk.HISTORY], [rk.TUTORIAL, rk.DIAG], [rk.CONNECTION, rk.SUPPORT]]
    styles = {b.text: b.style for row in kb.keyboard for b in row}
    assert styles[rk.BUY] == "success" and styles[rk.SUPPORT] == "danger"
    assert all(v == "primary" for k, v in styles.items() if k not in (rk.BUY, rk.SUPPORT))
    assert (kb.is_persistent, kb.resize_keyboard, kb.one_time_keyboard) == (False, True, False)
    assert kb.input_field_placeholder == "از منوی VIVA یک گزینه انتخاب کنید"


def test_admin_keyboard_layout():
    kb = rk.admin_keyboard()
    assert [[b.text for b in row] for row in kb.keyboard] == [
        [rk.A_SALES], [rk.A_USERS, rk.A_FINANCE], [rk.A_STATS, rk.A_BROADCAST], [rk.A_SETTINGS, rk.A_REFERRAL],
        [rk.A_TRIAL, rk.A_MEMBERSHIP], [rk.A_DIAG, rk.A_CONN], [rk.A_BACK]]
    assert {b.style for row in kb.keyboard for b in row} <= {"primary", "success", "danger"}


def test_button_styles_serialize_on_the_wire():
    payload = json.loads(rk.customer_keyboard().model_dump_json(exclude_none=True))
    flat = [b for row in payload["keyboard"] for b in row]
    assert {b["style"] for b in flat} == {"success", "primary", "danger"}
    assert payload["resize_keyboard"] is True and payload["one_time_keyboard"] is False and payload["is_persistent"] is False


# ---------------- membership states ----------------
@pytest.mark.parametrize("status,allowed", [("member", True), ("administrator", True), ("restricted_in", True),
                                            ("left", False), ("kicked", False), ("restricted_out", False)])
async def test_membership_states(ctx, status, allowed):
    await enable_membership(ctx)
    ctx.tg.member_status[U] = status
    assert (await ctx.membership.check(U, fresh=True)).allowed is allowed


async def test_membership_api_error_fails_closed_and_alerts_admin(ctx):
    await enable_membership(ctx)
    ctx.tg.chat_member_error = True
    ctx.membership.alert_cb = ctx.notifier.notify_admins
    res = await ctx.membership.check(U, fresh=True)
    assert res.status == "error" and not res.allowed
    assert any(c.chat_id in ADMINS for c in ctx.tg.sent(SendMessage))


async def test_fresh_check_ignores_cache(ctx):
    await enable_membership(ctx)
    ctx.tg.member_status[U] = "member"
    assert (await ctx.membership.check(U)).allowed
    ctx.tg.member_status[U] = "left"
    assert (await ctx.membership.check(U)).allowed          # cached positive (<=60s) for ordinary traffic
    assert not (await ctx.membership.check(U, fresh=True)).allowed   # explicit verification never uses the cache


async def test_disabled_enforcement_allows_everyone(ctx):
    assert (await ctx.membership.check(U)).status == "disabled"


async def test_activation_requires_bot_admin_in_channel(ctx):
    ctx.tg.bot_is_admin = False
    ok, msg = await ctx.membership.check_bot_access()
    assert not ok and "ادمین" in msg
    ctx.tg.bot_is_admin = True
    assert (await ctx.membership.check_bot_access())[0]


def test_is_active_member_helper():
    from types import SimpleNamespace as N
    assert is_active_member(N(status="creator")) and not is_active_member(N(status="left"))
    assert is_active_member(N(status="restricted", is_member=True)) and not is_active_member(N(status="restricted", is_member=False))


# ---------------- /start + gate through the real dispatcher ----------------
async def test_non_member_start_shows_membership_screen_not_keyboard(ctx, dp):
    await enable_membership(ctx)
    await dp.feed_update(ctx.bot, t.msg(U, "/start"))
    screens = [c for c in ctx.tg.sent(SendMessage) if "عضویت در کانال رسمی VIVA" in (c.text or "")]
    assert screens and "@Viva_VPN_iran" in screens[-1].text
    buttons = [b for row in screens[-1].reply_markup.inline_keyboard for b in row]
    assert any(b.url == "https://t.me/Viva_VPN_iran" for b in buttons) and any(b.callback_data == "mem:check" for b in buttons)
    assert not any(isinstance(c.reply_markup, ReplyKeyboardMarkup) for c in ctx.tg.sent(SendMessage))   # no customer keyboard
    assert any(isinstance(c.reply_markup, ReplyKeyboardRemove) for c in ctx.tg.sent(SendMessage))


async def test_gate_blocks_every_customer_feature_for_non_members(ctx, dp):
    await enable_membership(ctx)
    for text in ("/buy", "/wallet", "/trial", "/referral", "/account", "/subscriptions", rk.BUY, rk.TOPUP, rk.REFERRAL, rk.ACCOUNT):
        _unthrottle()
        before = len(ctx.tg.calls)
        await dp.feed_update(ctx.bot, t.msg(U, text))
        sent = [c for c in ctx.tg.calls[before:] if isinstance(c, SendMessage)]
        assert any("عضویت در کانال رسمی" in (c.text or "") for c in sent), text
    await dp.feed_update(ctx.bot, t.cb(U, "buy"))
    await dp.feed_update(ctx.bot, t.cb(U, "wpay:1"))
    assert not ctx.tg.sent(__import__("aiogram.methods", fromlist=["SendInvoice"]).SendInvoice)


async def test_verification_button_flow(ctx, dp):
    await enable_membership(ctx)
    await dp.feed_update(ctx.bot, t.msg(U, "/start"))
    await dp.feed_update(ctx.bot, t.cb(U, "mem:check"))                          # still not a member
    alert = ctx.tg.sent(AnswerCallbackQuery)[-1]
    assert alert.text == STILL_NOT and alert.show_alert
    assert not [c for c in ctx.tg.sent(SendMessage) if c.text == WELCOME]
    ctx.tg.member_status[U] = "member"
    await dp.feed_update(ctx.bot, t.cb(U, "mem:check"))                          # now a member (fresh check)
    welcome = [c for c in ctx.tg.sent(SendMessage) if c.text == WELCOME]
    assert welcome and isinstance(welcome[-1].reply_markup, ReplyKeyboardMarkup)   # welcome + keyboard in one message
    async with ctx.session_factory() as s:
        c = await repo.get_customer(s, U)
    assert c.membership_verified and c.membership_verified_at is not None
    await dp.feed_update(ctx.bot, t.msg(U, rk.ACCOUNT))                           # features now open
    assert "حساب کاربری" in last_text(ctx).text


async def test_losing_membership_removes_access_again(ctx, dp):
    await enable_membership(ctx)
    ctx.tg.member_status[U] = "member"
    await dp.feed_update(ctx.bot, t.msg(U, "/start"))
    ctx.tg.member_status[U] = "left"
    ctx.membership.forget(U)
    await dp.feed_update(ctx.bot, t.msg(U, rk.BUY))
    assert "عضویت در کانال رسمی" in last_text(ctx).text


async def test_admin_bypasses_membership_gate(ctx, dp):
    await enable_membership(ctx)                      # admin is not a channel member
    await dp.feed_update(ctx.bot, t.msg(ADMINS[0], "/admin"))
    assert any("پنل مدیریت" in (c.text or "") for c in ctx.tg.sent(SendMessage))


async def test_banned_customer_is_blocked(ctx, dp):
    await dp.feed_update(ctx.bot, t.msg(U, "/start"))
    async with ctx.session_factory() as s, s.begin():
        (await repo.get_customer(s, U)).is_banned = True
    before = len(ctx.tg.calls)
    await dp.feed_update(ctx.bot, t.msg(U, rk.BUY))
    assert "محدود" in last_text(ctx).text
    await dp.feed_update(ctx.bot, t.msg(U, "/start"))
    assert "محدود" in last_text(ctx).text


# ---------------- welcome message ----------------
async def test_default_welcome_text_and_keyboard(ctx, dp):
    await dp.feed_update(ctx.bot, t.msg(U, "/start"))
    m = last_text(ctx)
    assert m.text == WELCOME and isinstance(m.reply_markup, ReplyKeyboardMarkup)


async def test_admin_can_customize_welcome_support_image_and_disable(ctx, dp):
    async with ctx.session_factory() as s, s.begin():
        await repo.set_setting(s, "welcome_message", "سلام {support}")
        await repo.set_setting(s, "support_url", "@MyHelp")
    await dp.feed_update(ctx.bot, t.msg(U, "/start"))
    assert last_text(ctx).text == "سلام @MyHelp"
    async with ctx.session_factory() as s, s.begin():
        await repo.set_setting(s, "welcome_image", "PHOTO_ID")
    await dp.feed_update(ctx.bot, t.msg(U, "/start"))
    photo = last_text(ctx, SendPhoto)
    assert photo.photo == "PHOTO_ID" and "@MyHelp" in photo.caption and isinstance(photo.reply_markup, ReplyKeyboardMarkup)
    async with ctx.session_factory() as s, s.begin():
        await repo.set_setting(s, "welcome_enabled", "0")
    await dp.feed_update(ctx.bot, t.msg(U, "/start"))
    assert isinstance(last_text(ctx).reply_markup, ReplyKeyboardMarkup) and "منوی اصلی" in last_text(ctx).text


async def test_repeated_start_never_duplicates_or_resets(ctx, dp):
    await dp.feed_update(ctx.bot, t.msg(U, "/start"))
    async with ctx.session_factory() as s, s.begin():
        c = await repo.get_customer(s, U)
        c.wallet_balance, c.trial_used_at = 5000, repo.utcnow()
        code, created = c.referral_code, c.created_at
    for _ in range(3):
        await dp.feed_update(ctx.bot, t.msg(U, "/start"))
    async with ctx.session_factory() as s:
        assert await repo.count_customers(s) == 1
        c = await repo.get_customer(s, U)
    assert (c.wallet_balance, c.referral_code, c.created_at) == (5000, code, created) and c.trial_used_at is not None


# ---------------- button routing & FSM priority ----------------
async def test_every_customer_button_has_a_working_handler_and_keyboard_is_never_removed(ctx, dp):
    await dp.feed_update(ctx.bot, t.msg(U, "/start"))
    for label in sorted(rk.CUSTOMER_LABELS):
        _unthrottle()
        before = len(ctx.tg.calls)
        await dp.feed_update(ctx.bot, t.msg(U, label))
        new = ctx.tg.calls[before:]
        assert any(isinstance(c, SendMessage) for c in new), f"no reply for {label}"
    assert not any(isinstance(c.reply_markup, ReplyKeyboardRemove) for c in ctx.tg.sent(SendMessage))


async def test_account_button_content(ctx, dp):
    await dp.feed_update(ctx.bot, t.msg(U, "/start"))
    await dp.feed_update(ctx.bot, t.msg(U, rk.ACCOUNT))
    txt = last_text(ctx).text
    assert str(U) in txt and "کیف پول" in txt and "تاریخ ثبت‌نام" in txt


async def test_fsm_input_is_not_intercepted_by_menu_router(ctx, dp):
    from app.bot.states.customer_states import Topup
    async with ctx.session_factory() as s, s.begin():
        await repo.set_setting(s, "card_number", "6037 9981 0000 0000")
        await repo.set_setting(s, "card_holder", "VIVA")
    await dp.feed_update(ctx.bot, t.msg(U, "/start"))
    await dp.feed_update(ctx.bot, t.msg(U, rk.TOPUP))
    key = StorageKey(bot_id=int(TOKEN.split(":")[0]), chat_id=U, user_id=U)
    assert await FSMContext(dp.storage, key).get_state() == Topup.amount.state
    await dp.feed_update(ctx.bot, t.msg(U, "not-a-number"))              # ordinary input stays inside the flow
    assert "مبلغ باید" in last_text(ctx).text
    assert await FSMContext(dp.storage, key).get_state() == Topup.amount.state
    await dp.feed_update(ctx.bot, t.msg(U, rk.SUPPORT))                  # an exact menu label leaves the flow
    assert await FSMContext(dp.storage, key).get_state() is None


async def test_admin_keyboard_only_for_admins(ctx, dp):
    await dp.feed_update(ctx.bot, t.msg(U, "/start"))
    await dp.feed_update(ctx.bot, t.msg(U, "/admin"))
    assert not any(isinstance(c.reply_markup, ReplyKeyboardMarkup) and rk.A_SALES in [b.text for row in c.reply_markup.keyboard for b in row]
                   for c in ctx.tg.sent(SendMessage))
    await dp.feed_update(ctx.bot, t.msg(U, rk.A_STATS))                  # even pressing a forged admin label does nothing
    assert not any("آمار ربات" in (c.text or "") for c in ctx.tg.sent(SendMessage))
    await dp.feed_update(ctx.bot, t.msg(ADMINS[0], "/admin"))
    kbs = [c.reply_markup for c in ctx.tg.sent(SendMessage) if isinstance(c.reply_markup, ReplyKeyboardMarkup)]
    assert kbs and rk.A_SALES in [b.text for row in kbs[-1].keyboard for b in row]


async def test_admin_buttons_route(ctx, dp):
    await dp.feed_update(ctx.bot, t.msg(ADMINS[0], "/start"))
    for label in sorted(rk.ADMIN_LABELS - {rk.A_CONN}):
        _unthrottle()
        before = len(ctx.tg.calls)
        await dp.feed_update(ctx.bot, t.msg(ADMINS[0], label))
        assert any(isinstance(c, SendMessage) for c in ctx.tg.calls[before:]), label


# ---------------- native command menu ----------------
async def test_command_menu_setup(ctx):
    await commands.setup_all(ctx.bot, ADMINS)
    sets = ctx.tg.sent(SetMyCommands)
    default = [c for c in sets if c.scope.type == "default"][0]
    assert [c.command for c in default.commands] == ["start", "menu", "buy", "renew", "account", "wallet", "topup", "subscriptions", "trial",
                                                     "referral", "tutorial", "diagnostics", "connection", "support"]
    assert "admin" not in [c.command for c in default.commands]
    admin_scope = [c for c in sets if c.scope.type == "chat"]
    assert len(admin_scope) == len(ADMINS) and all("admin" in [x.command for x in c.commands] for c in admin_scope)
    assert isinstance(ctx.tg.sent(SetChatMenuButton)[-1].menu_button, MenuButtonCommands)


async def test_every_registered_command_has_a_handler(ctx, dp):
    for name, _ in commands.CUSTOMER_COMMANDS:
        _unthrottle()
        before = len(ctx.tg.calls)
        await dp.feed_update(ctx.bot, t.msg(U, "/" + name))
        assert any(isinstance(c, SendMessage) for c in ctx.tg.calls[before:]), name


async def test_outdated_callback_is_handled(ctx, dp):
    await dp.feed_update(ctx.bot, t.cb(U, "plan:999999"))     # plan no longer exists
    assert ctx.tg.sent(AnswerCallbackQuery)[-1].show_alert
