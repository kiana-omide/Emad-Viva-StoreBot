from __future__ import annotations

import itertools
import uuid
from datetime import datetime, timezone

import httpx
import pytest
import pytest_asyncio
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import AnswerPreCheckoutQuery, GetChat, GetChatMember, GetMe, RefundStarPayment, SendInvoice, SendMessage, SendPhoto, TelegramMethod
from aiogram.types import Chat, ChatMemberAdministrator, ChatMemberLeft, ChatMemberMember, ChatMemberRestricted, Message, User

from app.config.settings import Settings
from app.context import AppContext
from app.database import repositories as repo
from app.database.engine import make_engine, make_session_factory, run_migrations
from app.services.group_service import GroupService
from app.services.membership_service import MembershipService
from app.services.referral_service import ReferralService
from app.services.notification_service import Notifier
from app.services.order_service import OrderService
from app.services.panel_auth import ApiKeyAuth
from app.services.panel_client import PanelClient
from app.services.payment_service import PaymentService
from app.services.retry_worker import RetryWorker
from app.services.subscription_service import SubscriptionService
from app.services.user_service import UserService
from app.utils.security import SecretBox

API_KEY = f"pg_key_{uuid.uuid4()}"
TOKEN = "123456789:AAAbbbCCCdddEEEfffGGGhhhIIIjjjKKK00"
ADMINS = (1001, 1002)
CUSTOMER = 555000111


def make_env(db_url: str, **extra) -> dict:
    env = {"BOT_TOKEN": TOKEN, "ADMIN_ID": "1001,1002", "EMAD_API_KEY": API_KEY,
           "EMAD_PANEL_URL": "https://panel.test", "DATABASE_URL": db_url}
    env.update(extra)
    return env


def _fill(cls, **given):
    """Instantiate an aiogram type, defaulting every other required bool/int field (API grows over time)."""
    for name, f in cls.model_fields.items():
        if name in given or not f.is_required():
            continue
        ann = f.annotation
        if ann is bool:
            given[name] = False
        elif ann is int:
            given[name] = 0
        elif getattr(ann, "__name__", "") == "AcceptedGiftTypes":
            given[name] = _fill(ann)
        elif getattr(ann, "__name__", "") == "datetime":
            given[name] = datetime.now(timezone.utc)
    return cls(**given)


class MockSession(BaseSession):
    """Records Telegram Bot API calls instead of hitting the network."""

    def __init__(self):
        super().__init__()
        self.calls: list[TelegramMethod] = []
        self.fail_send_message = False
        self.member_status: dict[int, str] = {}      # user_id -> creator|administrator|member|restricted_in|restricted_out|left|kicked
        self.default_member_status = "left"
        self.chat_member_error = False
        self.bot_is_admin = True
        self._ids = itertools.count(1)

    async def close(self): ...
    async def stream_content(self, *a, **k):
        yield b""

    async def make_request(self, bot, method, timeout=None):
        from aiogram.exceptions import TelegramNetworkError
        self.calls.append(method)
        if isinstance(method, SendMessage) and self.fail_send_message:
            raise TelegramNetworkError(method=method, message="simulated network failure")
        if isinstance(method, GetMe):
            return User(id=42, is_bot=True, first_name="Viva", username="viva_vpn_Ibot")
        if isinstance(method, GetChatMember):
            from aiogram.exceptions import TelegramBadRequest
            if self.chat_member_error:
                raise TelegramBadRequest(method=method, message="Bad Request: chat not found")
            u = User(id=method.user_id, is_bot=False, first_name="x")
            if method.user_id == 42:
                return _fill(ChatMemberAdministrator, user=u) if self.bot_is_admin else ChatMemberMember(user=u)
            st = self.member_status.get(method.user_id, self.default_member_status)
            if st == "member":
                return ChatMemberMember(user=u)
            if st == "administrator":
                return _fill(ChatMemberAdministrator, user=u)
            if st in ("restricted_in", "restricted_out"):
                return _fill(ChatMemberRestricted, user=u, is_member=(st == "restricted_in"))
            from aiogram.types import ChatMemberBanned
            if st == "kicked":
                return ChatMemberBanned(user=u, until_date=datetime.now(timezone.utc))
            return ChatMemberLeft(user=u)
        if isinstance(method, GetChat):
            from aiogram.types import ChatFullInfo
            return _fill(ChatFullInfo, id=-1001, type="channel", title="VIVA", username="Viva_VPN_iran")
        if isinstance(method, (SendMessage, SendInvoice, SendPhoto)):
            return Message(message_id=next(self._ids), date=datetime.now(timezone.utc), chat=Chat(id=1, type="private"))
        return True

    def sent(self, kind):
        return [c for c in self.calls if isinstance(c, kind)]


class FakePanel:
    """In-memory EMAD panel speaking the verified PasarGuard REST shapes."""

    def __init__(self):
        self.users: dict[str, dict] = {}
        self.groups = [{"id": 1, "name": "viva-std", "inbound_tags": ["a"], "is_disabled": False, "total_users": 0},
                       {"id": 2, "name": "viva-pro", "inbound_tags": ["b"], "is_disabled": False, "total_users": 0}]
        self.down = False
        self.create_calls = 0
        self.seen_headers: list[dict] = []
        self.relative_url = False
        self.empty_url = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.seen_headers.append(dict(request.headers))
        if request.headers.get("x-api-key") != API_KEY:
            return httpx.Response(401, json={"detail": "Could not validate credentials"})
        if self.down:
            return httpx.Response(503, json={"detail": "down"})
        path, method = request.url.path, request.method
        if path == "/api/groups" and method == "GET":
            return httpx.Response(200, json={"groups": self.groups, "total": len(self.groups)})
        if path == "/api/user" and method == "POST":
            self.create_calls += 1
            import json as _json
            body = _json.loads(request.content)
            if body["username"] in self.users:
                return httpx.Response(409, json={"detail": "User already exists"})
            valid = {g["id"] for g in self.groups}
            if not set(body["group_ids"]) <= valid:
                return httpx.Response(400, json={"detail": "Group not found"})
            token = uuid.uuid4().hex
            url = f"/sub/{token}" if self.relative_url else f"https://panel.test/sub/{token}"
            user = {**body, "id": len(self.users) + 1, "used_traffic": 0,
                    "subscription_url": "" if self.empty_url else url}
            self.users[body["username"]] = user
            return httpx.Response(201, json=user)
        if path.startswith("/api/user/"):
            name = path.rsplit("/", 1)[1]
            if name not in self.users:
                return httpx.Response(404, json={"detail": "User not found"})
            if method == "DELETE":
                del self.users[name]
                return httpx.Response(204)
            u = dict(self.users[name])
            if u.get("subscription_url") == "" and self.empty_url:
                u["subscription_url"] = f"https://panel.test/sub/{uuid.uuid4().hex}"
            return httpx.Response(200, json=u)
        return httpx.Response(404, json={"detail": "nope"})


@pytest.fixture
def panel_fake() -> FakePanel:
    return FakePanel()


@pytest_asyncio.fixture
async def ctx(tmp_path, panel_fake):
    import os
    from sqlalchemy import text
    db_url = os.environ.get("TEST_DATABASE_URL") or f"sqlite+aiosqlite:///{tmp_path}/test.db"
    if db_url.startswith("postgres"):  # optional: run the whole suite against real PostgreSQL
        from app.config.settings import normalize_database_url
        db_url = normalize_database_url(db_url)
        reset = make_engine(db_url)
        async with reset.begin() as conn:
            await conn.execute(text("DROP SCHEMA public CASCADE"))
            await conn.execute(text("CREATE SCHEMA public"))
        await reset.dispose()
    await run_migrations(db_url, attempts=1)  # real Alembic migration
    settings = Settings.from_env(make_env(db_url))
    session = MockSession()
    bot = Bot(TOKEN, session=session)
    engine = make_engine(db_url)
    sf = make_session_factory(engine)
    panel = PanelClient("https://panel.test", ApiKeyAuth(API_KEY), transport=httpx.MockTransport(panel_fake.handler), get_retries=2)
    notifier = Notifier(bot, settings.admin_ids)
    users = UserService(panel)
    orders = OrderService(sf)
    referral = ReferralService(sf, notifier)
    subs = SubscriptionService(sf, users, "https://panel.test", SecretBox(None), notifier, settings.max_delivery_attempts, referral=referral)
    c = AppContext(settings=settings, engine=engine, session_factory=sf, panel=panel, groups=GroupService(panel), users=users,
                   orders=orders, payments=PaymentService(sf), subscriptions=subs, notifier=notifier,
                   membership=MembershipService(bot, sf, "https://t.me/Viva_VPN_iran"), referral=referral, bot_username="viva_vpn_Ibot")
    c.worker = RetryWorker(sf, subs, orders, settings.max_delivery_attempts, referral=referral)
    c.bot, c.tg = bot, session  # type: ignore[attr-defined]
    yield c
    await panel.close()
    await engine.dispose()


async def enable_membership(ctx: AppContext, on: bool = True):
    async with ctx.session_factory() as s, s.begin():
        await repo.set_setting(s, "required_membership_enabled", "1" if on else "0")


async def open_store(ctx: AppContext):
    async with ctx.session_factory() as s, s.begin():
        await repo.set_setting(s, "sales_enabled", "1")


async def make_plan(ctx: AppContext, **over):
    fields = dict(name="TEST PLAN", description=None, traffic_gb=30, duration_days=30, price_stars=100,
                  panel_group_ids=[1], is_active=True)
    fields.update(over)
    async with ctx.session_factory() as s, s.begin():
        return await repo.create_plan(s, **fields)


async def make_paid_order(ctx: AppContext, plan=None, user_id: int = CUSTOMER, charge: str = "chg_1"):
    """Order that went through the real payment path (status=paid)."""
    await open_store(ctx)
    plan = plan or await make_plan(ctx)
    order = await ctx.orders.create_order(user_id, plan.id)
    res = await ctx.payments.handle_successful_payment(user_id=user_id, payload=order.invoice_payload,
                                                       currency="XTR", total_amount=order.amount, charge_id=charge)
    assert res.status == "new"
    return order


_DP: dict = {}


@pytest.fixture
def dp(ctx):
    """One real dispatcher per process (routers attach once); the per-test ctx is rebound."""
    from app.bot.dispatcher import build_dispatcher
    if "dp" not in _DP:
        _DP["dp"] = build_dispatcher(ctx)
        throttle = next(m for m in _DP["dp"].message.outer_middleware._middlewares if m.__class__.__name__ == "ThrottleMiddleware")
        _DP["throttle"] = throttle
    d = _DP["dp"]
    d.workflow_data["ctx"] = ctx
    _DP["throttle"]._hits.clear()
    _DP["throttle"]._warned.clear()
    return d
