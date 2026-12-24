"""API вкладки «Чаты бота»: переписки с игроками, галерея медиа и отправка от лица бота."""
import logging
import mimetypes
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import aiohttp
from aiohttp import FormData, web

from utils.chat_history import (
    _compress_image_to_webp,
    enforce_storage_limits_sync,
    get_media_storage_stats,
    init_chat_history_db,
    save_chat_message_sync,
)
from utils.secrets import get_secret

from .admin_actions import _append_admin_log
from .config import CHAT_HISTORY_DB, CHAT_MEDIA_DIR, CLAN_LABELS, VIGARIK_DB

logger = logging.getLogger("dashboard.chats")


def _open_chat_db() -> sqlite3.Connection:
    init_chat_history_db()
    conn = sqlite3.connect(str(CHAT_HISTORY_DB), timeout=15.0)
    conn.row_factory = sqlite3.Row
    return conn


def _members_map() -> dict[int, dict]:
    if not VIGARIK_DB.is_file():
        return {}
    conn = sqlite3.connect(str(VIGARIK_DB), timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT user_id, username, first_name, game_nick, player_tag, clan, role, trophies "
            "FROM members WHERE user_id IS NOT NULL"
        ).fetchall()
        return {int(r["user_id"]): dict(r) for r in rows}
    except Exception:
        return {}
    finally:
        conn.close()


async def api_chats_list(request: web.Request) -> web.Response:
    """Список диалогов из chat_history.db + контакты из vigarik.db для старта нового чата."""
    q = (request.query.get("q") or "").strip().lower()
    media_only = request.query.get("media_only") == "1"

    m_map = _members_map()
    conn = _open_chat_db()
    try:
        where_media = "WHERE TRIM(COALESCE(media_path, '')) != ''" if media_only else ""
        rows = conn.execute(
            f"""
            SELECT m.user_id,
                   COUNT(*) AS msg_count,
                   SUM(CASE WHEN TRIM(COALESCE(m.media_path, '')) != '' THEN 1 ELSE 0 END) AS media_count,
                   MAX(m.id) AS last_id
            FROM chat_messages m
            {where_media}
            GROUP BY m.user_id
            ORDER BY last_id DESC
            LIMIT 200
            """
        ).fetchall()

        last_ids = [int(r["last_id"]) for r in rows]
        last_map: dict[int, dict] = {}
        if last_ids:
            ph = ",".join("?" for _ in last_ids)
            for lr in conn.execute(f"SELECT * FROM chat_messages WHERE id IN ({ph})", last_ids).fetchall():
                last_map[int(lr["id"])] = dict(lr)
    finally:
        conn.close()

    dialogs = []
    seen_uids = set()
    for r in rows:
        uid = int(r["user_id"])
        seen_uids.add(uid)
        last = last_map.get(int(r["last_id"]), {})
        mem = m_map.get(uid, {})
        nick = mem.get("game_nick") or last.get("first_name") or mem.get("first_name") or last.get("username") or f"ID {uid}"
        username = mem.get("username") or last.get("username") or ""
        clan = mem.get("clan") or ""

        if q:
            hay = f"{uid} {nick} {username} {mem.get('player_tag') or ''} {last.get('text') or ''}".lower()
            if q not in hay:
                continue

        preview = last.get("text") or ""
        if not preview and last.get("media_path"):
            preview = "🖼 Фото / медиа"

        dialogs.append({
            "user_id": uid,
            "nick": nick,
            "username": username,
            "clan": clan,
            "clan_label": CLAN_LABELS.get(clan, "—"),
            "trophies": int(mem.get("trophies") or 0),
            "msg_count": int(r["msg_count"] or 0),
            "media_count": int(r["media_count"] or 0),
            "last_text": preview[:80],
            "last_direction": last.get("direction") or "in",
            "last_type": last.get("msg_type") or "text",
            "last_time": last.get("created_at") or "",
        })

    # Контакты из vigarik.db (чтобы можно было написать любому игроку, даже если он ещё не писал боту)
    contacts = []
    for uid, mem in m_map.items():
        if uid in seen_uids:
            continue
        nick = mem.get("game_nick") or mem.get("first_name") or mem.get("username") or f"ID {uid}"
        username = mem.get("username") or ""
        if q:
            hay = f"{uid} {nick} {username} {mem.get('player_tag') or ''}".lower()
            if q not in hay:
                continue
        contacts.append({
            "user_id": uid,
            "nick": nick,
            "username": username,
            "clan": mem.get("clan") or "",
            "clan_label": CLAN_LABELS.get(mem.get("clan") or "", "—"),
            "trophies": int(mem.get("trophies") or 0),
        })
    contacts.sort(key=lambda c: c["trophies"], reverse=True)

    return web.json_response({
        "dialogs": dialogs,
        "contacts": contacts[:40],
        "storage": get_media_storage_stats(),
    })


async def api_chat_messages(request: web.Request) -> web.Response:
    try:
        user_id = int(request.match_info["id"])
    except ValueError:
        return web.json_response({"error": "invalid_id"}, status=400)

    limit = max(20, min(int(request.query.get("limit", 120) or 120), 400))
    media_only = request.query.get("media_only") == "1"

    m_map = _members_map()
    mem = m_map.get(user_id, {})

    conn = _open_chat_db()
    try:
        media_sql = "AND TRIM(COALESCE(media_path, '')) != ''" if media_only else ""
        rows = conn.execute(
            f"SELECT * FROM chat_messages WHERE user_id = ? {media_sql} ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    finally:
        conn.close()

    messages = []
    for r in reversed(rows):
        d = dict(r)
        mp = (d.get("media_path") or "").strip().replace("\\", "/")
        d["media_url"] = f"/api/chats/media/{mp}" if mp else ""
        messages.append(d)

    peer = {
        "user_id": user_id,
        "nick": mem.get("game_nick") or mem.get("first_name") or mem.get("username") or f"ID {user_id}",
        "username": mem.get("username") or "",
        "player_tag": mem.get("player_tag") or "",
        "clan_label": CLAN_LABELS.get(mem.get("clan") or "", "—"),
        "trophies": int(mem.get("trophies") or 0),
    }
    return web.json_response({"peer": peer, "messages": messages})


async def api_chats_gallery(request: web.Request) -> web.Response:
    """Общая галерея всех сохранённых картинок/медиа, присланных боту."""
    limit = max(12, min(int(request.query.get("limit", 80) or 80), 200))
    m_map = _members_map()
    conn = _open_chat_db()
    try:
        rows = conn.execute(
            "SELECT * FROM chat_messages WHERE TRIM(COALESCE(media_path, '')) != '' "
            "ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    finally:
        conn.close()

    items = []
    for r in rows:
        d = dict(r)
        uid = int(d["user_id"])
        mem = m_map.get(uid, {})
        mp = (d.get("media_path") or "").strip().replace("\\", "/")
        items.append({
            "id": d["id"],
            "user_id": uid,
            "nick": mem.get("game_nick") or d.get("first_name") or mem.get("username") or f"ID {uid}",
            "username": mem.get("username") or d.get("username") or "",
            "direction": d.get("direction"),
            "msg_type": d.get("msg_type"),
            "text": d.get("text") or "",
            "media_mime": d.get("media_mime") or "",
            "media_url": f"/api/chats/media/{mp}",
            "created_at": d.get("created_at") or "",
        })
    return web.json_response({"items": items})


async def api_chat_media_file(request: web.Request) -> web.StreamResponse:
    """Защищённая отдача файла из chat_media/ (только авторизованному админу)."""
    rel = request.match_info.get("path", "").lstrip("/\\")
    base = CHAT_MEDIA_DIR.resolve()
    try:
        target = (base / rel).resolve()
        if not target.is_relative_to(base) or not target.is_file():
            return web.Response(status=404, text="Not found")
    except Exception:
        return web.Response(status=404, text="Not found")

    return web.FileResponse(target)


async def api_chat_send(request: web.Request) -> web.Response:
    """Отправка текста или фото игроку в ЛС от лица бота через Telegram Bot API."""
    try:
        user_id = int(request.match_info["id"])
    except ValueError:
        return web.json_response({"ok": False, "error": "Некорректный ID игрока"}, status=400)

    token = get_secret("TELEGRAM_BOT_TOKEN", "").strip()
    if not token or ":" not in token:
        return web.json_response({"ok": False, "error": "TELEGRAM_BOT_TOKEN не найден в server_secrets.env"}, status=500)

    text = ""
    photo_bytes: bytes | None = None
    photo_filename = ""
    photo_mime = "image/jpeg"

    ct = request.content_type or ""
    if ct.startswith("multipart/"):
        reader = await request.multipart()
        async for part in reader:
            if part.name == "text":
                text = (await part.text()).strip()
            elif part.name == "photo":
                photo_filename = part.filename or "photo.jpg"
                photo_mime = part.headers.get("Content-Type") or mimetypes.guess_type(photo_filename)[0] or "image/jpeg"
                photo_bytes = await part.read(decode=False)
    else:
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"ok": False, "error": "Некорректный JSON"}, status=400)
        text = str(body.get("text") or "").strip()

    if not text and not photo_bytes:
        return web.json_response({"ok": False, "error": "Введи текст или прикрепи картинку"}, status=400)

    api_base = f"https://api.telegram.org/bot{token}"
    media_rel_path = ""

    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
            if photo_bytes:
                month_dir = datetime.now().strftime("%Y-%m")
                target_dir = CHAT_MEDIA_DIR / month_dir
                target_dir.mkdir(parents=True, exist_ok=True)
                ext = Path(photo_filename).suffix or ".jpg"
                fname = f"bot_{user_id}_{int(datetime.now().timestamp())}_{uuid.uuid4().hex[:6]}{ext}"
                saved_path = target_dir / fname
                saved_path.write_bytes(photo_bytes)
                saved_path, saved_mime = _compress_image_to_webp(saved_path)
                media_rel_path = saved_path.relative_to(CHAT_MEDIA_DIR).as_posix()
                photo_mime = saved_mime
                enforce_storage_limits_sync(False)

                form = FormData()
                form.add_field("chat_id", str(user_id))
                if text:
                    form.add_field("caption", text)
                form.add_field("photo", photo_bytes, filename=photo_filename, content_type=photo_mime)
                async with session.post(f"{api_base}/sendPhoto", data=form) as resp:
                    tg_res = await resp.json()
            else:
                async with session.post(
                    f"{api_base}/sendMessage",
                    json={"chat_id": user_id, "text": text},
                ) as resp:
                    tg_res = await resp.json()
    except Exception as exc:
        logger.exception("Telegram send error")
        return web.json_response({"ok": False, "error": f"Сбой сети Telegram: {exc}"}, status=502)

    if not tg_res.get("ok"):
        desc = tg_res.get("description") or "Неизвестная ошибка Telegram"
        return web.json_response({"ok": False, "error": f"Telegram: {desc}"}, status=400)

    msg_id = save_chat_message_sync(
        user_id=user_id,
        direction="admin_web",
        text=text,
        msg_type="photo" if photo_bytes else "text",
        media_path=media_rel_path,
        media_mime=photo_mime if photo_bytes else "",
    )
    _append_admin_log(
        f"Отправил от лица бота игроку ID {user_id}: "
        f"{'[Фото] ' if photo_bytes else ''}{text[:80]}"
    )

    return web.json_response({
        "ok": True,
        "id": msg_id,
        "media_url": f"/api/chats/media/{media_rel_path}" if media_rel_path else "",
    })
