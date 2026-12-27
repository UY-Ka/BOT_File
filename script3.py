import asyncio
import sqlite3
import zipfile
import tempfile
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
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


class FolderCreate(StatesGroup):
    waiting_name = State()


# ---------- База данных ----------
def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS folders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            parent_id INTEGER DEFAULT 0,
            UNIQUE(name, parent_id)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            file_id TEXT NOT NULL,
            file_name TEXT NOT NULL,
            file_size INTEGER,
            folder_id INTEGER DEFAULT 0,
            uploaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    conn.close()


def add_folder(name: str, parent_id: int) -> int:
    conn = sqlite3.connect(DB_PATH)
    try:
        cur = conn.execute(
            "INSERT INTO folders (name, parent_id) VALUES (?, ?)",
            (name, parent_id),
        )
        conn.commit()
        return cur.lastrowid
    except sqlite3.IntegrityError:
        return -1  # уже существует
    finally:
        conn.close()


def get_folder(folder_id: int):
    conn = sqlite3.connect(DB_PATH)
    row = conn.execute(
        "SELECT id, name, parent_id FROM folders WHERE id = ?", (folder_id,)
    ).fetchone()
    conn.close()
    return row


def get_subfolders(parent_id: int):
    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute(
        "SELECT id, name FROM folders WHERE parent_id = ? ORDER BY name",
        (parent_id,),
    ).fetchall()
    conn.close()
    return rows


def get_files_in_folder(folder_id: int):
    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute(
        "SELECT id, file_id, file_name, file_size FROM files WHERE folder_id = ? ORDER BY id",
        (folder_id,),
    ).fetchall()
    conn.close()
    return rows


def add_file(file_id: str, file_name: str, file_size: int, folder_id: int):
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        "INSERT INTO files (file_id, file_name, file_size, folder_id) VALUES (?, ?, ?, ?)",
        (file_id, file_name, file_size, folder_id),
    )
    conn.commit()
    conn.close()


def get_file_by_id(row_id: int):
    conn = sqlite3.connect(DB_PATH)
    row = conn.execute(
        "SELECT id, file_id, file_name, file_size, folder_id FROM files WHERE id = ?",
        (row_id,),
    ).fetchone()
    conn.close()
    return row


def delete_file(row_id: int):
    conn = sqlite3.connect(DB_PATH)
    conn.execute("DELETE FROM files WHERE id = ?", (row_id,))
    conn.commit()
    conn.close()


def delete_folder(folder_id: int):
    """Удалить папку и всё её содержимое рекурсивно"""
    conn = sqlite3.connect(DB_PATH)
    # удалить файлы внутри
    conn.execute("DELETE FROM files WHERE folder_id = ?", (folder_id,))
    # найти подпапки
    subs = conn.execute(
        "SELECT id FROM folders WHERE parent_id = ?", (folder_id,)
    ).fetchall()
    conn.close()
    for (sub_id,) in subs:
        delete_folder(sub_id)
    conn = sqlite3.connect(DB_PATH)
    conn.execute("DELETE FROM folders WHERE id = ?", (folder_id,))
    conn.commit()
    conn.close()


def build_path_names(folder_id: int) -> str:
    """Вернуть человекочитаемый путь вида /A/B/C"""
    if folder_id == 0:
        return "Корень"
    parts = []
    cur = folder_id
    while cur != 0:
        row = get_folder(cur)
        if not row:
            break
        parts.append(row[1])
        cur = row[2]
    return "/" + "/".join(reversed(parts))


# ---------- Клавиатура ----------
def build_folder_keyboard(folder_id: int):
    buttons = []

    # Подпапки
    for sub_id, sub_name in get_subfolders(folder_id):
        buttons.append([
            InlineKeyboardButton(
                text=f"📁 {sub_name}", callback_data=f"open:{sub_id}"
            ),
            InlineKeyboardButton(text="🗑", callback_data=f"delf:{sub_id}"),
        ])

    # Файлы
    for row_id, file_id, file_name, file_size in get_files_in_folder(folder_id):
        size_kb = (file_size or 0) / 1024
        buttons.append([
            InlineKeyboardButton(
                text=f"📄 {file_name} ({size_kb:.0f} КБ)",
                callback_data=f"orig:{row_id}",
            ),
            InlineKeyboardButton(text="📦 ZIP", callback_data=f"zip:{row_id}"),
            InlineKeyboardButton(text="🗑", callback_data=f"del:{row_id}"),
        ])

    # Создать папку
    buttons.append([
        InlineKeyboardButton(
            text="➕ Создать папку", callback_data=f"newf:{folder_id}"
        )
    ])

    # Загрузить файл
    buttons.append([
        InlineKeyboardButton(
            text="📤 Загрузить файл сюда", callback_data=f"upload:{folder_id}"
        )
    ])

    # Назад
    if folder_id != 0:
        parent = get_folder(folder_id)[2]
        buttons.append([
            InlineKeyboardButton(text="⬅️ Назад", callback_data=f"open:{parent}")
        ])

    if len(buttons) == 0:
        buttons.append([
            InlineKeyboardButton(text="📭 Пусто", callback_data="noop")
        ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


# ---------- Обработчики ----------
@dp.message(CommandStart())
async def start_handler(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "📁 **Хранилище файлов**\n\n"
        "Выберите папку или создайте новую:",
        reply_markup=build_folder_keyboard(0),
        parse_mode="Markdown",
    )


@dp.callback_query(F.data.startswith("open:"))
async def open_folder(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    folder_id = int(callback.data.split(":")[1])
    await callback.answer()
    path = build_path_names(folder_id)
    await callback.message.edit_text(
        f"📁 Папка: **{path}**",
        reply_markup=build_folder_keyboard(folder_id),
        parse_mode="Markdown",
    )


@dp.callback_query(F.data.startswith("newf:"))
async def create_folder_start(callback: CallbackQuery, state: FSMContext):
    parent_id = int(callback.data.split(":")[1])
    await state.set_state(FolderCreate.waiting_name)
    await state.update_data(parent_id=parent_id)
    await callback.answer()
    path = build_path_names(parent_id)
    await callback.message.answer(
        f"✏️ Введите имя новой папки внутри **{path}**.\n"
        "Отправьте /cancel для отмены.",
        parse_mode="Markdown",
    )


@dp.message(FolderCreate.waiting_name)
async def create_folder_finish(message: Message, state: FSMContext):
    name = (message.text or "").strip()
    if not name or "/" in name or name in (".", ".."):
        await message.answer("❌ Недопустимое имя. Попробуйте ещё раз:")
        return

    data = await state.get_data()
    parent_id = data.get("parent_id", 0)
    folder_id = add_folder(name, parent_id)

    if folder_id == -1:
        await message.answer("❌ Папка с таким именем уже существует. Введите другое имя:")
        return

    await state.clear()
    await message.answer(
        f"✅ Папка **{name}** создана.",
        parse_mode="Markdown",
        reply_markup=build_folder_keyboard(parent_id),
    )


@dp.message(lambda m: m.text == "/cancel", FSMContext)
@dp.message(lambda m: m.text == "/cancel")
async def cancel_any(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Отменено.")


@dp.callback_query(F.data.startswith("upload:"))
async def request_upload(callback: CallbackQuery):
    folder_id = int(callback.data.split(":")[1])
    await callback.answer()
    await callback.message.answer(
        f"📤 Отправьте документ — он будет сохранён в **{build_path_names(folder_id)}**.",
        parse_mode="Markdown",
    )
    # Сохраняем выбранную папку в data пользователя через FSM не обязательно — можно через словарь:
    pending_upload[callback.from_user.id] = folder_id


pending_upload = {}


@dp.message(F.document)
async def save_document(message: Message):
    doc = message.document
    folder_id = pending_upload.pop(message.from_user.id, 0)
    add_file(doc.file_id, doc.file_name or "file", doc.file_size or 0, folder_id)
    await message.answer(
        f"✅ Сохранено: `{doc.file_name}`\nПапка: **{build_path_names(folder_id)}**",
        parse_mode="Markdown",
    )
    await message.answer(
        "📁 Обновлённый список:",
        reply_markup=build_folder_keyboard(folder_id),
    )


@dp.callback_query(F.data.startswith("orig:"))
async def send_original(callback: CallbackQuery):
    row_id = int(callback.data.split(":")[1])
    row = get_file_by_id(row_id)
    if not row:
        await callback.answer("Файл не найден", show_alert=True)
        return
    await callback.answer()
    _, file_id, file_name, _, _ = row
    await callback.message.answer_document(file_id, caption=f"📄 {file_name}")


@dp.callback_query(F.data.startswith("zip:"))
async def send_zip(callback: CallbackQuery):
    row_id = int(callback.data.split(":")[1])
    row = get_file_by_id(row_id)
    if not row:
        await callback.answer("Файл не найден", show_alert=True)
        return
    await callback.answer("Упаковываю...")
    _, file_id, file_name, _, _ = row

    try:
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
async def delete_file_handler(callback: CallbackQuery):
    row_id = int(callback.data.split(":")[1])
    row = get_file_by_id(row_id)
    if not row:
        await callback.answer("Файл не найден", show_alert=True)
        return
    folder_id = row[4]
    delete_file(row_id)
    await callback.answer("Файл удалён")
    await callback.message.edit_reply_markup(
        reply_markup=build_folder_keyboard(folder_id)
    )


@dp.callback_query(F.data.startswith("delf:"))
async def delete_folder_handler(callback: CallbackQuery):
    folder_id = int(callback.data.split(":")[1])
    row = get_folder(folder_id)
    if not row:
        await callback.answer("Папка не найдена", show_alert=True)
        return
    parent_id = row[2]
    delete_folder(folder_id)
    await callback.answer("Папка удалена")
    await callback.message.edit_reply_markup(
        reply_markup=build_folder_keyboard(parent_id)
    )


@dp.callback_query(F.data == "noop")
async def noop(callback: CallbackQuery):
    await callback.answer()


async def main():
    init_db()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())