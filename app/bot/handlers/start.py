from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.bot.helpers import get_links, show
from app.bot.keyboards.main import main_menu
from app.context import AppContext
from app.database import repositories as repo
from app.utils.security import is_admin

router = Router(name="start")


async def _menu_text(ctx: AppContext) -> str:
    links = await get_links(ctx)
    text = links["welcome"]
    if links["description"]:
        text += f"\n\n{links['description']}"
    return text


@router.message(CommandStart())
@router.message(Command("menu"))
async def start(message: Message, ctx: AppContext, state: FSMContext) -> None:
    await state.clear()
    u = message.from_user
    async with ctx.session_factory() as session, session.begin():
        await repo.upsert_customer(session, u.id, u.username, u.first_name)
    await message.answer(
        await _menu_text(ctx), reply_markup=main_menu(is_admin(u.id, ctx.settings.admin_ids)), parse_mode="HTML"
    )


@router.callback_query(F.data == "menu")
async def menu(cb: CallbackQuery, ctx: AppContext, state: FSMContext) -> None:
    await state.clear()
    await show(cb, await _menu_text(ctx), main_menu(is_admin(cb.from_user.id, ctx.settings.admin_ids)))
