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

pending_upload = {}


class FolderCreate(StatesGroup):
    waiting_name = State()


class RenameState(StatesGroup):
    waiting_name = State()


class MoveState(StatesGroup):
    waiting_target = State()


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
            "INSERT INTO folders (name, parent_id) VALUES (?, ?)", (name, parent_id)
        )
        conn.commit()
        return cur.lastrowid
    except sqlite3.IntegrityError:
        return -1
    finally:
        conn.close()


def get_folder(folder_id: int):
    conn = sqlite3.connect(DB_PATH)
    row = conn.execute(
        "SELECT id, name, parent_id FROM folders WHERE id = ?", (folder_id,)
    ).fetchone()
    conn.close()
    return row


def get_all_folders():
    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute("SELECT id, name, parent_id FROM folders ORDER BY name").fetchall()
    conn.close()
    return rows


def get_subfolders(parent_id: int):
    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute(
        "SELECT id, name FROM folders WHERE parent_id = ? ORDER BY name", (parent_id,)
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


def rename_folder(folder_id: int, new_name: str) -> bool:
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute("UPDATE folders SET name = ? WHERE id = ?", (new_name, folder_id))
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False
    finally:
        conn.close()


def rename_file(row_id: int, new_name: str) -> bool:
    conn = sqlite3.connect(DB_PATH)
    conn.execute("UPDATE files SET file_name = ? WHERE id = ?", (new_name, row_id))
    conn.commit()
    conn.close()
    return True


def move_file(row_id: int, new_folder_id: int):
    conn = sqlite3.connect(DB_PATH)
    conn.execute("UPDATE files SET folder_id = ? WHERE id = ?", (new_folder_id, row_id))
    conn.commit()
    conn.close()


def is_descendant(folder_id: int, possible_parent_id: int) -> bool:
    """Проверка: является ли folder_id потомком possible_parent_id"""
    cur = folder_id
    while cur != 0:
        if cur == possible_parent_id:
            return True
        row = get_folder(cur)
        if not row:
            break
        cur = row[2]
    return False


def move_folder(folder_id: int, new_parent_id: int) -> bool:
    if folder_id == new_parent_id:
        return False
    if is_descendant(folder_id, new_parent_id):
        return False
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute(
            "UPDATE folders SET parent_id = ? WHERE id = ?", (new_parent_id, folder_id)
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False
    finally:
        conn.close()


def delete_file(row_id: int):
    conn = sqlite3.connect(DB_PATH)
    conn.execute("DELETE FROM files WHERE id = ?", (row_id,))
    conn.commit()
    conn.close()


def delete_folder(folder_id: int):
    conn = sqlite3.connect(DB_PATH)
    conn.execute("DELETE FROM files WHERE folder_id = ?", (folder_id,))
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


# ---------- Клавиатуры ----------
def build_folder_keyboard(folder_id: int):
    buttons = []

    for sub_id, sub_name in get_subfolders(folder_id):
        buttons.append([
            InlineKeyboardButton(text=f"📁 {sub_name}", callback_data=f"open:{sub_id}"),
            InlineKeyboardButton(text="✏️", callback_data=f"renf:{sub_id}"),
            InlineKeyboardButton(text="📂", callback_data=f"movf:{sub_id}"),
            InlineKeyboardButton(text="🗑", callback_data=f"delf:{sub_id}"),
        ])

    for row_id, file_id, file_name, file_size in get_files_in_folder(folder_id):
        size_kb = (file_size or 0) / 1024
        buttons.append([
            InlineKeyboardButton(
                text=f"📄 {file_name} ({size_kb:.0f} КБ)",
                callback_data=f"orig:{row_id}",
            ),
            InlineKeyboardButton(text="📦 ZIP", callback_data=f"zip:{row_id}"),
            InlineKeyboardButton(text="✏️", callback_data=f"renfl:{row_id}"),
            InlineKeyboardButton(text="📂", callback_data=f"movfl:{row_id}"),
            InlineKeyboardButton(text="🗑", callback_data=f"del:{row_id}"),
        ])

    buttons.append([
        InlineKeyboardButton(text="➕ Создать папку", callback_data=f"newf:{folder_id}")
    ])
    buttons.append([
        InlineKeyboardButton(
            text="📤 Загрузить файл сюда", callback_data=f"upload:{folder_id}"
        )
    ])

    if folder_id != 0:
        parent = get_folder(folder_id)[2]
        buttons.append([
            InlineKeyboardButton(text="⬅️ Назад", callback_data=f"open:{parent}")
        ])

    if not buttons:
        buttons.append([InlineKeyboardButton(text="📭 Пусто", callback_data="noop")])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def build_move_keyboard(kind: str, target_id: int, exclude_id: int = 0):
    """Клавиатура выбора целевой папки для перемещения"""
    rows = get_all_folders()
    buttons = [
        [InlineKeyboardButton(text="🏠 Корень", callback_data=f"moveto:{kind}:{target_id}:0")]
    ]

    for fid, fname, parent in rows:
        if kind == "f" and fid == exclude_id:
            continue
        if kind == "d" and (fid == exclude_id or is_descendant(fid, exclude_id)):
            continue
        path = build_path_names(fid)
        buttons.append([
            InlineKeyboardButton(
                text=f"📁 {path}",
                callback_data=f"moveto:{kind}:{target_id}:{fid}",
            )
        ])

    buttons.append([
        InlineKeyboardButton(text="❌ Отмена", callback_data="noop")
    ])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


# ---------- Обработчики ----------
@dp.message(CommandStart())
async def start_handler(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "📁 **Хранилище файлов**\n\nВыберите папку или создайте новую:",
        reply_markup=build_folder_keyboard(0),
        parse_mode="Markdown",
    )


@dp.callback_query(F.data.startswith("open:"))
async def open_folder(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    folder_id = int(callback.data.split(":")[1])
    await callback.answer()
    await callback.message.edit_text(
        f"📁 Папка: **{build_path_names(folder_id)}**",
        reply_markup=build_folder_keyboard(folder_id),
        parse_mode="Markdown",
    )


@dp.callback_query(F.data.startswith("newf:"))
async def create_folder_start(callback: CallbackQuery, state: FSMContext):
    parent_id = int(callback.data.split(":")[1])
    await state.set_state(FolderCreate.waiting_name)
    await state.update_data(parent_id=parent_id)
    await callback.answer()
    await callback.message.answer(
        f"✏️ Введите имя новой папки внутри **{build_path_names(parent_id)}**.\n"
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


@dp.callback_query(F.data.startswith("renf:"))
async def rename_folder_start(callback: CallbackQuery, state: FSMContext):
    folder_id = int(callback.data.split(":")[1])
    row = get_folder(folder_id)
    if not row:
        await callback.answer("Папка не найдена", show_alert=True)
        return
    await state.set_state(RenameState.waiting_name)
    await state.update_data(kind="folder", target_id=folder_id)
    await callback.answer()
    await callback.message.answer(
        f"✏️ Введите новое имя для папки **{row[1]}**:\n/cancel — отмена",
        parse_mode="Markdown",
    )


@dp.callback_query(F.data.startswith("renfl:"))
async def rename_file_start(callback: CallbackQuery, state: FSMContext):
    row_id = int(callback.data.split(":")[1])
    row = get_file_by_id(row_id)
    if not row:
        await callback.answer("Файл не найден", show_alert=True)
        return
    await state.set_state(RenameState.waiting_name)
    await state.update_data(kind="file", target_id=row_id)
    await callback.answer()
    await callback.message.answer(
        f"✏️ Введите новое имя для файла **{row[2]}**:\n/cancel — отмена",
        parse_mode="Markdown",
    )


@dp.message(RenameState.waiting_name)
async def rename_finish(message: Message, state: FSMContext):
    new_name = (message.text or "").strip()
    if not new_name or "/" in new_name or new_name in (".", ".."):
        await message.answer("❌ Недопустимое имя. Попробуйте ещё раз:")
        return
    data = await state.get_data()
    kind = data.get("kind")
    target_id = data.get("target_id")
    await state.clear()

    if kind == "folder":
        ok = rename_folder(target_id, new_name)
        if not ok:
            await message.answer("❌ Такое имя уже занято в этой папке.")
            return
        parent_id = get_folder(target_id)[2]
        await message.answer(
            f"✅ Папка переименована в **{new_name}**.",
            parse_mode="Markdown",
            reply_markup=build_folder_keyboard(parent_id),
        )
    else:
        row = get_file_by_id(target_id)
        rename_file(target_id, new_name)
        await message.answer(
            f"✅ Файл переименован в **{new_name}**.",
            parse_mode="Markdown",
            reply_markup=build_folder_keyboard(row[4]),
        )


@dp.callback_query(F.data.startswith("movf:"))
async def move_folder_start(callback: CallbackQuery):
    folder_id = int(callback.data.split(":")[1])
    await callback.answer()
    await callback.message.edit_text(
        f"📂 Куда переместить папку **{get_folder(folder_id)[1]}**?",
        reply_markup=build_move_keyboard("d", folder_id, exclude_id=folder_id),
        parse_mode="Markdown",
    )


@dp.callback_query(F.data.startswith("movfl:"))
async def move_file_start(callback: CallbackQuery):
    row_id = int(callback.data.split(":")[1])
    await callback.answer()
    await callback.message.edit_text(
        f"📂 Куда переместить файл **{get_file_by_id(row_id)[2]}**?",
        reply_markup=build_move_keyboard("f", row_id),
        parse_mode="Markdown",
    )


@dp.callback_query(F.data.startswith("moveto:"))
async def move_finish(callback: CallbackQuery):
    _, kind, target_str, dest_str = callback.data.split(":")
    target_id = int(target_str)
    dest_id = int(dest_str)

    if kind == "f":
        row = get_file_by_id(target_id)
        old_folder = row[4]
        move_file(target_id, dest_id)
        await callback.answer("Перемещено")
        await callback.message.edit_text(
            f"✅ Файл перемещён в **{build_path_names(dest_id)}**.",
            parse_mode="Markdown",
            reply_markup=build_folder_keyboard(dest_id),
        )
    else:
        old_parent = get_folder(target_id)[2]
        ok = move_folder(target_id, dest_id)
        if not ok:
            await callback.answer("Нельзя переместить сюда", show_alert=True)
            return
        await callback.answer("Перемещено")
        await callback.message.edit_text(
            f"✅ Папка перемещена в **{build_path_names(dest_id)}**.",
            parse_mode="Markdown",
            reply_markup=build_folder_keyboard(dest_id),
        )


@dp.message(lambda m: m.text == "/cancel")
async def cancel_any(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Отменено.", reply_markup=build_folder_keyboard(0))


@dp.callback_query(F.data.startswith("upload:"))
async def request_upload(callback: CallbackQuery):
    folder_id = int(callback.data.split(":")[1])
    await callback.answer()
    pending_upload[callback.from_user.id] = folder_id
    await callback.message.answer(
        f"📤 Отправьте документ — он будет сохранён в **{build_path_names(folder_id)}**.",
        parse_mode="Markdown",
    )


@dp.message(F.document)
async def save_document(message: Message):
    doc = message.document
    folder_id = pending_upload.pop(message.from_user.id, 0)
    add_file(doc.file_id, doc.file_name or "file", doc.file_size or 0, folder_id)
    await message.answer(
        f"✅ Сохранено: `{doc.file_name}`\nПапка: **{build_path_names(folder_id)}**",
        parse_mode="Markdown",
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
    await callback.message.edit_reply_markup(reply_markup=build_folder_keyboard(folder_id))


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
    await callback.message.edit_reply_markup(reply_markup=build_folder_keyboard(parent_id))


@dp.callback_query(F.data == "noop")
async def noop(callback: CallbackQuery):
    await callback.answer()


async def main():
    init_db()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())