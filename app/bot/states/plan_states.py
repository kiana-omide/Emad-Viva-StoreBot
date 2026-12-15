from aiogram.fsm.state import State, StatesGroup


class AddPlan(StatesGroup):
    name = State()
    traffic = State()
    days = State()
    price = State()
    groups = State()
    description = State()


class EditPlan(StatesGroup):
    value = State()
    groups = State()
