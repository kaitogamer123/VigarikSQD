"""Хранилище переписки бота с игроками (chat_history.db).

Облачное хранение медиа:
- бот НЕ сохраняет фото/GIF/видео на диск VPS (0 МБ на диске сервера);
- в SQLite хранится только Telegram `file_id` + `mime`, а дашборд стримит файл
  напрямую из облака Telegram по запросу (`/api/chats/tgfile/{file_id}`);
- хранится `tg_message_id` и список реакций бота для `setMessageReaction`;
- ротация таблицы: хранятся последние 50 000 сообщений.
"""
import asyncio
import json
import logging
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

from aiogram.types import Message

logger = logging.getLogger(__name__)

ROOT_DIR = Path(__file__).resolve().parent.parent
CHAT_DB_PATH = Path(os.getenv("CHAT_HISTORY_DB_PATH") or (ROOT_DIR / "chat_history.db"))
CHAT_MEDIA_DIR = Path(os.getenv("CHAT_MEDIA_DIR") or (ROOT_DIR / "chat_media"))

MAX_CHAT_MESSAGES = 50_000
_db_initialized = False


def _connect() -> sqlite3.Connection:
    CHAT_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(CHAT_DB_PATH), timeout=15.0)
    conn.row_factory = sqlite3.Row
    return conn


def init_chat_history_db() -> None:
    global _db_initialized
    if _db_initialized:
        return
    conn = _connect()
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT DEFAULT '',
                first_name TEXT DEFAULT '',
                direction TEXT NOT NULL,
                msg_type TEXT DEFAULT 'text',
                text TEXT DEFAULT '',
                media_path TEXT DEFAULT '',
                media_file_id TEXT DEFAULT '',
                media_mime TEXT DEFAULT '',
                tg_message_id INTEGER,
                reactions TEXT DEFAULT '[]',
                created_at TEXT DEFAULT (datetime('now', 'localtime'))
            )
            """
        )
        # Безопасная миграция для уже существующей chat_history.db
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(chat_messages)").fetchall()}
        if "tg_message_id" not in cols:
            conn.execute("ALTER TABLE chat_messages ADD COLUMN tg_message_id INTEGER")
        if "reactions" not in cols:
            conn.execute("ALTER TABLE chat_messages ADD COLUMN reactions TEXT DEFAULT '[]'")

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_messages_user_id "
            "ON chat_messages (user_id, id DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_messages_file_id "
            "ON chat_messages (media_file_id)"
        )
        conn.commit()
        _db_initialized = True
    finally:
        conn.close()


def get_media_storage_stats() -> dict:
    """Возвращает статистику облачных медиафайлов (0 МБ на диске VPS)."""
    init_chat_history_db()
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM chat_messages "
            "WHERE TRIM(COALESCE(media_file_id, '')) != '' OR TRIM(COALESCE(media_path, '')) != ''"
        ).fetchone()
        media_count = int(row[0]) if row else 0
    finally:
        conn.close()
    return {
        "mode": "telegram_cloud",
        "used_mb": 0.0,
        "file_count": media_count,
    }


def save_chat_message_sync(
    user_id: int,
    direction: str,
    text: str = "",
    msg_type: str = "text",
    username: str = "",
    first_name: str = "",
    media_path: str = "",
    media_file_id: str = "",
    media_mime: str = "",
    tg_message_id: Optional[int] = None,
) -> int:
    init_chat_history_db()
    conn = _connect()
    try:
        cur = conn.execute(
            """
            INSERT INTO chat_messages
                (user_id, username, first_name, direction, msg_type, text,
                 media_path, media_file_id, media_mime, tg_message_id, reactions, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', ?)
            """,
            (
                int(user_id),
                str(username or ""),
                str(first_name or ""),
                str(direction or "in"),
                str(msg_type or "text"),
                str(text or ""),
                str(media_path or ""),
                str(media_file_id or ""),
                str(media_mime or ""),
                int(tg_message_id) if tg_message_id else None,
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
        msg_id = int(cur.lastrowid)
        # Раз в 500 вставок подрезаем историю свыше MAX_CHAT_MESSAGES
        if msg_id % 500 == 0:
            conn.execute(
                "DELETE FROM chat_messages WHERE id NOT IN "
                "(SELECT id FROM chat_messages ORDER BY id DESC LIMIT ?)",
                (MAX_CHAT_MESSAGES,),
            )
        conn.commit()
        return msg_id
    finally:
        conn.close()


def update_message_reaction_sync(chat_id: int, tg_message_id: int, emoji: str) -> None:
    init_chat_history_db()
    reactions_json = json.dumps([emoji] if emoji else [], ensure_ascii=False)
    conn = _connect()
    try:
        conn.execute(
            "UPDATE chat_messages SET reactions = ? WHERE user_id = ? AND tg_message_id = ?",
            (reactions_json, int(chat_id), int(tg_message_id)),
        )
        conn.commit()
    finally:
        conn.close()


async def save_chat_message(
    user_id: int,
    direction: str,
    text: str = "",
    msg_type: str = "text",
    username: str = "",
    first_name: str = "",
    media_path: str = "",
    media_file_id: str = "",
    media_mime: str = "",
    tg_message_id: Optional[int] = None,
) -> int:
    return await asyncio.to_thread(
        save_chat_message_sync,
        user_id,
        direction,
        text,
        msg_type,
        username,
        first_name,
        media_path,
        media_file_id,
        media_mime,
        tg_message_id,
    )


def _extract_media_info(message: Message) -> tuple[str, Optional[str], str]:
    """Возвращает (msg_type, file_id, mime) без скачивания на диск."""
    if message.photo:
        return "photo", message.photo[-1].file_id, "image/jpeg"
    if message.sticker:
        st = message.sticker
        if st.is_animated:
            return "sticker", None, ""
        mime = "video/webm" if st.is_video else "image/webp"
        return "sticker", st.file_id, mime
    if message.animation:
        return "animation", message.animation.file_id, message.animation.mime_type or "video/mp4"
    if message.video:
        return "video", message.video.file_id, message.video.mime_type or "video/mp4"
    if message.video_note:
        return "video_note", message.video_note.file_id, "video/mp4"
    if message.voice:
        return "voice", message.voice.file_id, message.voice.mime_type or "audio/ogg"
    if message.audio:
        return "audio", message.audio.file_id, message.audio.mime_type or "audio/mpeg"
    if message.document:
        doc = message.document
        return "document", doc.file_id, doc.mime_type or "application/octet-stream"
    return "text", None, ""


async def record_incoming_message(message: Message, tracked_group_ids: set[int] | None = None) -> None:
    """Сохраняет входящее сообщение (ЛС или отслеживаемая группа) с file_id из облака Telegram."""
    user = message.from_user
    if not user:
        return
    is_private = message.chat.type == "private"
    is_tracked_group = bool(tracked_group_ids and message.chat.id in tracked_group_ids)
    if not is_private and not is_tracked_group:
        return

    peer_id = user.id if is_private else message.chat.id
    msg_type, file_id, mime = _extract_media_info(message)
    text = message.text or message.caption or ""

    await save_chat_message(
        user_id=peer_id,
        direction="in",
        text=text,
        msg_type=msg_type,
        username=user.username or "",
        first_name=user.first_name or "",
        media_path="",
        media_file_id=file_id or "",
        media_mime=mime or "",
        tg_message_id=message.message_id,
    )
