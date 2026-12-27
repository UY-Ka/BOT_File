import asyncio
import os
import sqlite3
import zipfile
import tempfile
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    FSInputFile,
)

TOKEN = "9126985286:AAEjjcU42CvPSIQphZNzITQ1kzVjKNCF7to"
DB_PATH = Path("files.db")

bot = Bot(token=TOKEN)
dp = Dispatcher()


# ---------- База данных ----------
def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            file_id TEXT NOT NULL,
            file_name TEXT NOT NULL,
            file_size INTEGER,
            uploaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    conn.close()


def add_file(file_id: str, file_name: str, file_size: int):
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        "INSERT INTO files (file_id, file_name, file_size) VALUES (?, ?, ?)",
        (file_id, file_name, file_size),
    )
    conn.commit()
    conn.close()


def get_files():
    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute("SELECT id, file_id, file_name, file_size FROM files ORDER BY id").fetchall()
    conn.close()
    return rows


def get_file_by_id(row_id: int):
    conn = sqlite3.connect(DB_PATH)
    row = conn.execute("SELECT id, file_id, file_name, file_size FROM files WHERE id = ?", (row_id,)).fetchone()
    conn.close()
    return row


def delete_file(row_id: int):
    conn = sqlite3.connect(DB_PATH)
    conn.execute("DELETE FROM files WHERE id = ?", (row_id,))
    conn.commit()
    conn.close()


# ---------- Клавиатура ----------
def build_keyboard():
    files = get_files()
    if not files:
        return InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="📭 Нет файлов. Отправьте документ боту.", callback_data="noop")]]
        )
    buttons = []
    for row_id, file_id, file_name, file_size in files:
        size_kb = (file_size or 0) / 1024
        buttons.append([
            InlineKeyboardButton(text=f"📄 {file_name} ({size_kb:.0f} КБ)", callback_data=f"orig:{row_id}"),
            InlineKeyboardButton(text="📦 ZIP", callback_data=f"zip:{row_id}"),
            InlineKeyboardButton(text="🗑", callback_data=f"del:{row_id}"),
        ])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


# ---------- Обработчики ----------
@dp.message(CommandStart())
async def start_handler(message: Message):
    await message.answer(
        "📁 **Хранилище файлов**\n\n"
        "Отправьте мне документ — я сохраню его.\n"
        "Нажмите на кнопку, чтобы получить файл:",
        reply_markup=build_keyboard(),
        parse_mode="Markdown",
    )


@dp.message(F.document)
async def save_document(message: Message):
    doc = message.document
    add_file(doc.file_id, doc.file_name or "file", doc.file_size or 0)
    await message.answer(
        f"✅ Сохранено: `{doc.file_name}`\nВсего файлов: {len(get_files())}",
        parse_mode="Markdown",
    )
    # Обновим список
    await message.answer("📁 Обновлённый список:", reply_markup=build_keyboard())


@dp.callback_query(F.data.startswith("orig:"))
async def send_original(callback: CallbackQuery):
    row_id = int(callback.data.split(":")[1])
    row = get_file_by_id(row_id)
    if not row:
        await callback.answer("Файл не найден", show_alert=True)
        return
    await callback.answer()
    _, file_id, file_name, _ = row
    await callback.message.answer_document(file_id, caption=f"📄 {file_name}")


@dp.callback_query(F.data.startswith("zip:"))
async def send_zip(callback: CallbackQuery):
    row_id = int(callback.data.split(":")[1])
    row = get_file_by_id(row_id)
    if not row:
        await callback.answer("Файл не найден", show_alert=True)
        return
    await callback.answer("Упаковываю...")
    _, file_id, file_name, _ = row

    try:
        # Скачиваем файл из Telegram во временную папку
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            local_file = tmp_dir / file_name
            await bot.download(file_id, destination=local_file)

            zip_path = tmp_dir / f"{Path(file_name).stem}.zip"
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.write(local_file, arcname=file_name)

            size_mb = zip_path.stat().st_size / (1024 * 1024)
            if size_mb > 50:
                await callback.message.answer(
                    f"❌ Архив слишком большой ({size_mb:.1f} МБ). Лимит Telegram — 50 МБ."
                )
                return

            await callback.message.answer_document(
                FSInputFile(zip_path),
                caption=f"📦 `{file_name}` → ZIP",
                parse_mode="Markdown",
            )
    except Exception as e:
        await callback.message.answer(f"❌ Ошибка: {e}")


@dp.callback_query(F.data.startswith("del:"))
async def delete_handler(callback: CallbackQuery):
    row_id = int(callback.data.split(":")[1])
    row = get_file_by_id(row_id)
    if not row:
        await callback.answer("Файл не найден", show_alert=True)
        return
    delete_file(row_id)
    await callback.answer("Удалено")
    await callback.message.edit_reply_markup(reply_markup=build_keyboard())


async def main():
    init_db()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())