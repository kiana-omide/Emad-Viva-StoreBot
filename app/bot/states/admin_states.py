from aiogram.fsm.state import State, StatesGroup


class AdminInput(StatesGroup):
    search_order = State()
    setting_value = State()
