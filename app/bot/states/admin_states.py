from aiogram.fsm.state import State, StatesGroup


class AdminInput(StatesGroup):
    search_order = State()
    setting_value = State()
    user_search = State()
    wallet_adjust = State()
    ref_search = State()
    broadcast_text = State()
    welcome_image = State()
