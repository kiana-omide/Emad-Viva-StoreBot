from datetime import datetime, timezone

from aiogram.types import CallbackQuery, Chat, Message, PhotoSize, PreCheckoutQuery, Update, User

_n = iter(range(10_000, 10_000_000))


def user(uid, name="T"):
    return User(id=uid, is_bot=False, first_name=name, username=f"u{uid}")


def msg(uid, text=None, sp=None, photo=False):
    mid = next(_n)
    ph = [PhotoSize(file_id="FILE1", file_unique_id="u1", width=10, height=10)] if photo else None
    return Update(update_id=mid, message=Message(message_id=mid, date=datetime.now(timezone.utc), chat=Chat(id=uid, type="private"),
                                                 from_user=user(uid), text=text, successful_payment=sp, photo=ph))


def cb(uid, data):
    mid = next(_n)
    m = Message(message_id=5, date=datetime.now(timezone.utc), chat=Chat(id=uid, type="private"), from_user=User(id=42, is_bot=True, first_name="b"), text="x")
    return Update(update_id=mid, callback_query=CallbackQuery(id=f"cb{mid}", from_user=user(uid), chat_instance="ci", data=data, message=m))


def pre(uid, payload, amount, cur="XTR"):
    mid = next(_n)
    return Update(update_id=mid, pre_checkout_query=PreCheckoutQuery(id=f"pq{mid}", from_user=user(uid), currency=cur, total_amount=amount, invoice_payload=payload))
