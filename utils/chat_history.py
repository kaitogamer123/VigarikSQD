"""Хранилище переписки бота с игроками (chat_history.db) и медиафайлов (chat_media/).

Защита диска и памяти:
- картинки автоматически сжимаются через Pillow до 1280px WebP (q=78) — ~50–120 КБ вместо МБ;
- антифлуд: не более 10 медиафайлов в час от одного пользователя;
- лимит размера: картинки до 10 МБ (до сжатия), прочие медиа (видео/аудио) до 3 МБ;
- общая квота папки chat_media/: 250 МБ и TTL 30 дней с автоматическим удалением самых старых;
- ротация chat_messages: хранятся последние 50 000 сообщений.
"""
import asyncio
import logging
import mimetypes
import os
import sqlite3
import time
import uuid
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Optional

from aiogram import Bot
from aiogram.types import Message

logger = logging.getLogger(__name__)

ROOT_DIR = Path(__file__).resolve().parent.parent
CHAT_DB_PATH = Path(os.getenv("CHAT_HISTORY_DB_PATH") or (ROOT_DIR / "chat_history.db"))
CHAT_MEDIA_DIR = Path(os.getenv("CHAT_MEDIA_DIR") or (ROOT_DIR / "chat_media"))

MAX_IMAGE_DOWNLOAD_BYTES = 10 * 1024 * 1024   # 10 МБ до сжатия
MAX_OTHER_DOWNLOAD_BYTES = 3 * 1024 * 1024    # 3 МБ для видео/аудио/документов
MAX_MEDIA_DIR_BYTES = int(os.getenv("CHAT_MEDIA_MAX_MB", "250")) * 1024 * 1024
MEDIA_TTL_SECONDS = int(os.getenv("CHAT_MEDIA_TTL_DAYS", "30")) * 86400
MAX_CHAT_MESSAGES = 50_000
PER_USER_MEDIA_PER_HOUR = 10
IMAGE_MAX_SIDE = 1280

_db_initialized = False
_last_cleanup_ts = 0.0
_user_media_timestamps: dict[int, deque[float]] = {}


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
                created_at TEXT DEFAULT (datetime('now', 'localtime'))
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_messages_user_id "
            "ON chat_messages (user_id, id DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_messages_media "
            "ON chat_messages (media_path)"
        )
        conn.commit()
        _db_initialized = True
    finally:
        conn.close()


def _check_user_media_quota(user_id: int) -> bool:
    """True — пользователь в пределах лимита (<= 10 медиа в час)."""
    now = time.time()
    q = _user_media_timestamps.setdefault(int(user_id), deque())
    while q and now - q[0] > 3600:
        q.popleft()
    if len(q) >= PER_USER_MEDIA_PER_HOUR:
        return False
    q.append(now)
    return True


def _compress_image_to_webp(src_path: Path) -> tuple[Path, str]:
    """Сжимает изображение до 1280px WebP, удаляя тяжёлый оригинал."""
    try:
        from PIL import Image, ImageOps
        with Image.open(src_path) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGB")
            img.thumbnail((IMAGE_MAX_SIDE, IMAGE_MAX_SIDE))
            webp_path = src_path.with_suffix(".webp")
            img.save(webp_path, format="WEBP", quality=78, method=4)
        if webp_path != src_path and src_path.exists():
            src_path.unlink(missing_ok=True)
        return webp_path, "image/webp"
    except Exception as exc:
        logger.debug("Не удалось сжать %s в WebP: %s", src_path, exc)
        return src_path, mimetypes.guess_type(str(src_path))[0] or "image/jpeg"


def enforce_storage_limits_sync(force: bool = False) -> dict:
    """Чистит старые файлы по TTL (30д) и общей квоте (250 МБ), а также старые строки БД."""
    global _last_cleanup_ts
    now = time.time()
    if not force and (now - _last_cleanup_ts) < 300:
        return {"skipped": True}
    _last_cleanup_ts = now

    removed_paths: list[str] = []
    total_size = 0
    files_info: list[tuple[float, int, Path]] = []

    if CHAT_MEDIA_DIR.is_dir():
        for p in CHAT_MEDIA_DIR.rglob("*"):
            if not p.is_file():
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            if now - st.st_mtime > MEDIA_TTL_SECONDS:
                rel = p.relative_to(CHAT_MEDIA_DIR).as_posix()
                p.unlink(missing_ok=True)
                removed_paths.append(rel)
            else:
                total_size += st.st_size
                files_info.append((st.st_mtime, st.st_size, p))

        # Если превышена общая квота — удаляем самые старые файлы (LRU)
        if total_size > MAX_MEDIA_DIR_BYTES:
            files_info.sort(key=lambda x: x[0])
            for _, sz, p in files_info:
                if total_size <= int(MAX_MEDIA_DIR_BYTES * 0.85):
                    break
                rel = p.relative_to(CHAT_MEDIA_DIR).as_posix()
                p.unlink(missing_ok=True)
                total_size -= sz
                removed_paths.append(rel)

    init_chat_history_db()
    conn = _connect()
    try:
        if removed_paths:
            for rel in removed_paths:
                conn.execute("UPDATE chat_messages SET media_path = '' WHERE media_path = ?", (rel,))
        # Обрезаем историю сообщений сверх MAX_CHAT_MESSAGES
        row = conn.execute("SELECT COUNT(*) FROM chat_messages").fetchone()
        cnt = int(row[0]) if row else 0
        if cnt > MAX_CHAT_MESSAGES:
            conn.execute(
                "DELETE FROM chat_messages WHERE id NOT IN "
                "(SELECT id FROM chat_messages ORDER BY id DESC LIMIT ?)",
                (MAX_CHAT_MESSAGES,),
            )
        conn.commit()
    finally:
        conn.close()

    return {"removed_files": len(removed_paths), "media_bytes": total_size}


def get_media_storage_stats() -> dict:
    """Возвращает занятый объём chat_media/ и лимит квоты."""
    total_bytes = 0
    file_count = 0
    if CHAT_MEDIA_DIR.is_dir():
        for p in CHAT_MEDIA_DIR.rglob("*"):
            if p.is_file():
                try:
                    total_bytes += p.stat().st_size
                    file_count += 1
                except OSError:
                    pass
    return {
        "used_mb": round(total_bytes / (1024 * 1024), 2),
        "limit_mb": round(MAX_MEDIA_DIR_BYTES / (1024 * 1024), 0),
        "file_count": file_count,
        "ttl_days": MEDIA_TTL_SECONDS // 86400,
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
) -> int:
    init_chat_history_db()
    conn = _connect()
    try:
        cur = conn.execute(
            """
            INSERT INTO chat_messages
                (user_id, username, first_name, direction, msg_type, text,
                 media_path, media_file_id, media_mime, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
        conn.commit()
        return int(cur.lastrowid)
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
    )


def _extract_media_info(message: Message) -> tuple[str, Optional[str], Optional[str], Optional[int], str, bool]:
    """Возвращает (msg_type, file_id, mime, file_size, default_ext, is_image)."""
    if message.photo:
        ph = message.photo[-1]
        return "photo", ph.file_id, "image/jpeg", getattr(ph, "file_size", None), ".jpg", True
    if message.sticker:
        st = message.sticker
        if st.is_animated:
            return "sticker", None, "", None, "", False
        ext = ".webm" if st.is_video else ".webp"
        mime = "video/webm" if st.is_video else "image/webp"
        return "sticker", st.file_id, mime, getattr(st, "file_size", None), ext, (not st.is_video)
    if message.animation:
        an = message.animation
        return "animation", an.file_id, an.mime_type or "video/mp4", getattr(an, "file_size", None), ".mp4", False
    if message.video:
        vd = message.video
        return "video", vd.file_id, vd.mime_type or "video/mp4", getattr(vd, "file_size", None), ".mp4", False
    if message.video_note:
        vn = message.video_note
        return "video_note", vn.file_id, "video/mp4", getattr(vn, "file_size", None), ".mp4", False
    if message.voice:
        vc = message.voice
        return "voice", vc.file_id, vc.mime_type or "audio/ogg", getattr(vc, "file_size", None), ".ogg", False
    if message.document:
        doc = message.document
        mime = doc.mime_type or "application/octet-stream"
        is_img = mime.startswith("image/")
        ext = Path(doc.file_name).suffix if doc.file_name else (mimetypes.guess_extension(mime) or ".bin")
        return "document", doc.file_id, mime, getattr(doc, "file_size", None), ext, is_img
    return "text", None, "", None, "", False


async def _download_telegram_media(bot: Bot, user_id: int, file_id: str, ext: str, is_image: bool) -> tuple[str, str]:
    """Скачивает файл из Telegram в chat_media/YYYY-MM/, сжимает картинки в WebP и следит за квотой."""
    month_dir = datetime.now().strftime("%Y-%m")
    target_dir = CHAT_MEDIA_DIR / month_dir
    target_dir.mkdir(parents=True, exist_ok=True)

    safe_ext = ext if ext.startswith(".") and len(ext) <= 8 else ".bin"
    fname = f"{user_id}_{int(datetime.now().timestamp())}_{uuid.uuid4().hex[:8]}{safe_ext}"
    dest = target_dir / fname
    await bot.download(file_id, destination=dest)

    mime = mimetypes.guess_type(str(dest))[0] or "application/octet-stream"
    if is_image:
        dest, mime = await asyncio.to_thread(_compress_image_to_webp, dest)

    await asyncio.to_thread(enforce_storage_limits_sync, False)
    return dest.relative_to(CHAT_MEDIA_DIR).as_posix(), mime


async def record_incoming_message(message: Message, tracked_group_ids: set[int] | None = None) -> None:
    """Сохраняет входящее ЛС игрока (или сообщение из отслеживаемого группового чата)
    и при соблюдении квот скачивает/сжимает медиа."""
    user = message.from_user
    if not user:
        return
    is_private = message.chat.type == "private"
    is_tracked_group = bool(tracked_group_ids and message.chat.id in tracked_group_ids)
    if not is_private and not is_tracked_group:
        return

    peer_id = user.id if is_private else message.chat.id
    msg_type, file_id, mime, file_size, ext, is_image = _extract_media_info(message)
    text = message.text or message.caption or ""
    media_rel_path = ""

    max_size = MAX_IMAGE_DOWNLOAD_BYTES if is_image else MAX_OTHER_DOWNLOAD_BYTES
    if file_id and (file_size is None or file_size <= max_size):
        if _check_user_media_quota(user.id):
            try:
                media_rel_path, mime = await _download_telegram_media(message.bot, user.id, file_id, ext, is_image)
            except Exception as exc:
                logger.warning("Не удалось скачать медиа от %s: %s", user.id, exc)
        else:
            logger.info("Антифлуд chat_media: пропущено медиа от ID %s (>%d/ч)", user.id, PER_USER_MEDIA_PER_HOUR)

    await save_chat_message(
        user_id=peer_id,
        direction="in",
        text=text,
        msg_type=msg_type,
        username=user.username or "",
        first_name=user.first_name or "",
        media_path=media_rel_path,
        media_file_id=file_id or "",
        media_mime=mime or "",
    )
