import asyncio
import logging
import os
import sqlite3
from contextlib import closing

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.utils.deep_linking import create_start_link
from aiogram.exceptions import TelegramBadRequest

TOKEN = os.getenv("BOT_TOKEN")
DB_PATH = os.getenv("DB_PATH", "bot.db")
if not TOKEN:
    raise RuntimeError("Set BOT_TOKEN in your hosting environment.")

logging.basicConfig(level=logging.INFO)
bot = Bot(TOKEN)
dp = Dispatcher()

def db():
    return sqlite3.connect(DB_PATH)

def init_db():
    with closing(db()) as con:
        con.execute("""CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            first_name TEXT,
            accepting INTEGER DEFAULT 1
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recipient_id INTEGER NOT NULL,
            sender_id INTEGER,
            anonymous INTEGER NOT NULL,
            body TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")
        con.commit()

def save_user(user):
    with closing(db()) as con:
        con.execute("""INSERT INTO users(user_id, username, first_name)
            VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET
            username=excluded.username, first_name=excluded.first_name""",
            (user.id, user.username, user.first_name))
        con.commit()

def get_user(uid):
    with closing(db()) as con:
        return con.execute("SELECT user_id, accepting FROM users WHERE user_id=?", (uid,)).fetchone()

def set_accepting(uid, value):
    with closing(db()) as con:
        con.execute("UPDATE users SET accepting=? WHERE user_id=?", (value, uid))
        con.commit()

def save_message(recipient, sender, anonymous, body):
    with closing(db()) as con:
        cur = con.execute(
            "INSERT INTO messages(recipient_id,sender_id,anonymous,body) VALUES(?,?,?,?)",
            (recipient, sender, int(anonymous), body))
        mid = cur.lastrowid
        con.commit()
        return mid

def get_message(mid, recipient):
    with closing(db()) as con:
        return con.execute(
            "SELECT sender_id, anonymous, body FROM messages WHERE id=? AND recipient_id=?",
            (mid, recipient)).fetchone()

def inbox(uid, limit=10):
    with closing(db()) as con:
        return con.execute(
            "SELECT id, anonymous, body, created_at FROM messages WHERE recipient_id=? ORDER BY id DESC LIMIT ?",
            (uid, limit)).fetchall()

def main_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔗 Моя ссылка", callback_data="my_link")],
        [InlineKeyboardButton(text="📨 Мои сообщения", callback_data="inbox")],
        [InlineKeyboardButton(text="⚙️ Настройки", callback_data="settings")]
    ])

def settings_kb(accepting):
    label = "🔕 Выключить приём" if accepting else "🔔 Включить приём"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=label, callback_data="toggle")],
        [InlineKeyboardButton(text="⬅️ В меню", callback_data="menu")]
    ])

def choice_kb(recipient):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🕶 Анонимно", callback_data=f"send:{recipient}:1")],
        [InlineKeyboardButton(text="👤 С профилем", callback_data=f"send:{recipient}:0")]
    ])

@dp.message(CommandStart())
async def start(message: Message):
    save_user(message.from_user)
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) == 2 and parts[1].startswith("u"):
        try:
            recipient = int(parts[1][1:])
        except ValueError:
            recipient = None
        if recipient and recipient != message.from_user.id:
            target = get_user(recipient)
            if not target or not target[1]:
                await message.answer("Этот пользователь пока не принимает сообщения.")
                return
            await message.answer(
                "✉️ Ты можешь отправить послание. Выбери режим отправки:",
                reply_markup=choice_kb(recipient))
            return
    await message.answer(
        "✦ ANON MESSAGE ✦\n\nЗдесь можно создавать личную ссылку и получать послания.\n\nВыбери действие:",
        reply_markup=main_kb())

@dp.callback_query(F.data == "menu")
async def menu(call: CallbackQuery):
    await call.message.edit_text("✦ ANON MESSAGE ✦\n\nГлавное меню:", reply_markup=main_kb())
    await call.answer()

@dp.callback_query(F.data == "my_link")
async def my_link(call: CallbackQuery):
    link = await create_start_link(bot, f"u{call.from_user.id}", encode=False)
    await call.message.edit_text(
        f"🔗 Твоя персональная ссылка:\n\n{link}\n\nОтправь её друзьям. Они смогут написать тебе анонимно или открыто.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ В меню", callback_data="menu")]
        ]))
    await call.answer()

@dp.callback_query(F.data == "settings")
async def settings(call: CallbackQuery):
    row = get_user(call.from_user.id)
    accepting = bool(row and row[1])
    await call.message.edit_text("⚙️ Настройки получения сообщений:", reply_markup=settings_kb(accepting))
    await call.answer()

@dp.callback_query(F.data == "toggle")
async def toggle(call: CallbackQuery):
    row = get_user(call.from_user.id)
    new_value = 0 if row and row[1] else 1
    set_accepting(call.from_user.id, new_value)
    await call.message.edit_reply_markup(reply_markup=settings_kb(new_value))
    await call.answer("Приём сообщений выключен." if not new_value else "Приём сообщений включён.")

@dp.callback_query(F.data == "inbox")
async def show_inbox(call: CallbackQuery):
    rows = inbox(call.from_user.id)
    if not rows:
        text = "📭 Пока сообщений нет."
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ В меню", callback_data="menu")]
        ])
    else:
        lines = ["📨 Последние сообщения:"]
        buttons = []
        for mid, anonymous, body, created in rows:
            preview = body.replace("\n", " ")[:32]
            lines.append(f"\n#{mid} · {'Анонимно' if anonymous else 'С профилем'} · {created}\n{preview}")
            buttons.append([InlineKeyboardButton(text=f"Ответить на #{mid}", callback_data=f"reply:{mid}")])
        buttons.append([InlineKeyboardButton(text="⬅️ В меню", callback_data="menu")])
        text = "\n".join(lines)
        kb = InlineKeyboardMarkup(inline_keyboard=buttons)
    await call.message.edit_text(text, reply_markup=kb)
    await call.answer()

@dp.callback_query(F.data.startswith("send:"))
async def choose_send(call: CallbackQuery):
    _, recipient_s, anonymous_s = call.data.split(":")
    recipient, anonymous = int(recipient_s), bool(int(anonymous_s))
    await call.message.edit_text(
        "Напиши текст послания следующим сообщением.\n\n"
        + ("Режим: 🕶 анонимно." if anonymous else "Режим: 👤 с указанием твоего профиля.")
    )
    dp.workflow_data.setdefault("pending", {})[call.from_user.id] = (recipient, anonymous)
    await call.answer()

@dp.callback_query(F.data.startswith("reply:"))
async def reply_start(call: CallbackQuery):
    mid = int(call.data.split(":")[1])
    row = get_message(mid, call.from_user.id)
    if not row:
        await call.answer("Сообщение не найдено.", show_alert=True)
        return
    sender_id, anonymous, body = row
    if anonymous or not sender_id:
        await call.answer("На анонимное сообщение нельзя ответить через профиль отправителя.", show_alert=True)
        return
    dp.workflow_data.setdefault("reply_pending", {})[call.from_user.id] = sender_id
    await call.message.answer("Напиши ответ следующим сообщением. Он будет отправлен отправителю.")
    await call.answer()

@dp.message(F.text)
async def receive_text(message: Message):
    save_user(message.from_user)
    pending = dp.workflow_data.setdefault("pending", {})
    if message.from_user.id in pending:
        recipient, anonymous = pending.pop(message.from_user.id)
        target = get_user(recipient)
        if not target or not target[1]:
            await message.answer("Получатель больше не принимает сообщения.")
            return
        mid = save_message(recipient, message.from_user.id, anonymous, message.text)
        sender_line = "" if anonymous else f"\nОтправитель: {message.from_user.full_name} (@{message.from_user.username or 'нет username'})"
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"Ответить на #{mid}", callback_data=f"reply:{mid}")]
        ])
        try:
            await bot.send_message(
                recipient,
                f"✉️ Новое послание #{mid}\n\n{message.text}\n\n"
                f"{'🕶 Отправитель скрыт.' if anonymous else '👤 Отправитель указал свой профиль.'}",
                reply_markup=kb)
            await message.answer("✅ Послание отправлено.")
        except TelegramBadRequest:
            await message.answer("Не удалось доставить сообщение. Получатель должен сначала запустить бота.")
        return

    replies = dp.workflow_data.setdefault("reply_pending", {})
    if message.from_user.id in replies:
        recipient = replies.pop(message.from_user.id)
        try:
            await bot.send_message(recipient, f"💬 Ответ на твоё послание:\n\n{message.text}")
            await message.answer("✅ Ответ отправлен.")
        except TelegramBadRequest:
            await message.answer("Не удалось отправить ответ.")
        return

    await message.answer("Используй меню ниже, чтобы получить свою ссылку или посмотреть сообщения.", reply_markup=main_kb())

async def main():
    init_db()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
