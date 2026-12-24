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
        if "reply_to_tg_id" not in cols:
            conn.execute("ALTER TABLE chat_messages ADD COLUMN reply_to_tg_id INTEGER")
        if "thread_id" not in cols:
            conn.execute("ALTER TABLE chat_messages ADD COLUMN thread_id INTEGER DEFAULT 0")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_topics (
                chat_id INTEGER NOT NULL,
                thread_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                updated_at TEXT DEFAULT (datetime('now', 'localtime')),
                PRIMARY KEY (chat_id, thread_id)
            )
            """
        )

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_messages_user_id "
            "ON chat_messages (user_id, id DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_messages_thread "
            "ON chat_messages (user_id, thread_id, id DESC)"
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


def upsert_chat_topic_sync(chat_id: int, thread_id: int, title: str = "") -> None:
    """Запоминает топик форум-группы; не затирает хорошее название пустой строкой."""
    if not thread_id or int(thread_id) <= 0:
        return
    init_chat_history_db()
    clean_title = str(title or "").strip()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = _connect()
    try:
        if clean_title:
            conn.execute(
                """
                INSERT INTO chat_topics (chat_id, thread_id, title, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(chat_id, thread_id) DO UPDATE SET
                    title = excluded.title,
                    updated_at = excluded.updated_at
                """,
                (int(chat_id), int(thread_id), clean_title, now_str),
            )
        else:
            conn.execute(
                """
                INSERT INTO chat_topics (chat_id, thread_id, title, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(chat_id, thread_id) DO UPDATE SET
                    updated_at = excluded.updated_at
                """,
                (int(chat_id), int(thread_id), f"Топик #{int(thread_id)}", now_str),
            )
        conn.commit()
    finally:
        conn.close()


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
    reply_to_tg_id: Optional[int] = None,
    thread_id: Optional[int] = None,
) -> int:
    init_chat_history_db()
    tid = int(thread_id) if thread_id else 0
    conn = _connect()
    try:
        cur = conn.execute(
            """
            INSERT INTO chat_messages
                (user_id, username, first_name, direction, msg_type, text,
                 media_path, media_file_id, media_mime, tg_message_id, reactions,
                 reply_to_tg_id, thread_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', ?, ?, ?)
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
                int(reply_to_tg_id) if reply_to_tg_id else None,
                tid,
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


def _flatten_tg_text(raw) -> str:
    """Склеивает поле text из Telegram Desktop JSON (строка или список сегментов)."""
    if isinstance(raw, str):
        return raw
    if isinstance(raw, list):
        parts = []
        for item in raw:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("text"):
                parts.append(str(item["text"]))
        return "".join(parts)
    return ""


def import_telegram_export_sync(
    peer_id: int,
    export_data: dict,
    bot_user_id: int = 0,
    max_messages: int = 500,
) -> dict:
    """Импортирует последние сообщения из result.json (экспорт Telegram Desktop) в chat_history.db."""
    init_chat_history_db()
    raw_msgs = export_data.get("messages")
    if not isinstance(raw_msgs, list):
        return {"imported": 0, "skipped": 0}

    # Берём только реальные сообщения (не service), последние max_messages штук
    valid = [m for m in raw_msgs if isinstance(m, dict) and m.get("type") == "message"]
    if len(valid) > max_messages:
        valid = valid[-max_messages:]

    conn = _connect()
    imported = 0
    skipped = 0
    try:
        existing_mids = {
            int(r[0]) for r in conn.execute(
                "SELECT tg_message_id FROM chat_messages WHERE user_id = ? AND tg_message_id IS NOT NULL",
                (int(peer_id),),
            ).fetchall()
        }
        for m in valid:
            tg_mid = m.get("id")
            try:
                tg_mid_int = int(tg_mid) if tg_mid is not None else None
            except (TypeError, ValueError):
                tg_mid_int = None

            if tg_mid_int is not None and tg_mid_int in existing_mids:
                skipped += 1
                continue

            from_id_str = str(m.get("from_id") or "")
            is_bot = bool(bot_user_id and from_id_str == f"user{bot_user_id}")
            direction = "out" if is_bot else "in"
            first_name = str(m.get("from") or "")
            text = _flatten_tg_text(m.get("text")).strip()

            msg_type = "text"
            media_label = ""
            if m.get("photo"):
                msg_type = "photo"
                media_label = "[Фото]"
            elif m.get("media_type") == "animation":
                msg_type = "animation"
                media_label = "[GIF]"
            elif m.get("media_type") == "sticker":
                msg_type = "sticker"
                media_label = f"[Стикер {m.get('sticker_emoji') or ''}]".strip()
            elif m.get("media_type") in ("video_file", "video_message"):
                msg_type = "video"
                media_label = "[Видео]"
            elif m.get("media_type") == "voice_message":
                msg_type = "voice"
                media_label = "[Голосовое]"
            elif m.get("file"):
                msg_type = "document"
                media_label = "[Файл]"

            if media_label and not text:
                text = media_label
            elif media_label and text:
                text = f"{media_label} {text}"

            if not text:
                skipped += 1
                continue

            raw_date = str(m.get("date") or "").replace("T", " ")[:19]
            if len(raw_date) < 19:
                raw_date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            conn.execute(
                """
                INSERT INTO chat_messages
                    (user_id, username, first_name, direction, msg_type, text,
                     media_path, media_file_id, media_mime, tg_message_id, reactions, created_at)
                VALUES (?, '', ?, ?, ?, ?, '', '', '', ?, '[]', ?)
                """,
                (int(peer_id), first_name, direction, msg_type, text, tg_mid_int, raw_date),
            )
            if tg_mid_int is not None:
                existing_mids.add(tg_mid_int)
            imported += 1

        conn.commit()
    finally:
        conn.close()

    return {"imported": imported, "skipped": skipped}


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
    reply_to_tg_id: Optional[int] = None,
    thread_id: Optional[int] = None,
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
        reply_to_tg_id,
        thread_id,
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

    thread_id = getattr(message, "message_thread_id", None) or 0
    if is_tracked_group and thread_id:
        topic_name = ""
        if getattr(message, "forum_topic_created", None):
            topic_name = getattr(message.forum_topic_created, "name", "") or ""
        elif getattr(message, "forum_topic_edited", None):
            topic_name = getattr(message.forum_topic_edited, "name", "") or ""
        elif getattr(message, "reply_to_message", None) and getattr(message.reply_to_message, "forum_topic_created", None):
            topic_name = getattr(message.reply_to_message.forum_topic_created, "name", "") or ""
        await asyncio.to_thread(upsert_chat_topic_sync, peer_id, thread_id, topic_name)

    reply_to_id = getattr(getattr(message, "reply_to_message", None), "message_id", None)
    # В форум-топиках Telegram ставит reply_to_message.message_id == thread_id на обычные сообщения
    if reply_to_id and thread_id and int(reply_to_id) == int(thread_id):
        reply_to_id = None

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
        reply_to_tg_id=reply_to_id,
        thread_id=thread_id,
    )
