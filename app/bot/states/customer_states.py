from aiogram.fsm.state import State, StatesGroup


class Topup(StatesGroup):
    amount = State()
    receipt = State()
