"""API вкладки «Чаты бота»: групповые чаты сверху, личные диалоги по дате, галерея и отправка от бота."""
import logging
import mimetypes
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path

import aiohttp
from aiohttp import FormData, web

import config as bot_config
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


def _pinned_group_chats() -> list[dict]:
    """Закреплённые групповые чаты в самом верху списка (Основа, Академия, Ивенты, Базар админов)."""
    clan_chats = getattr(bot_config, "CLAN_CHATS", {}) or {}
    news_targets = getattr(bot_config, "ADMIN_NEWS_TARGETS", {}) or {}
    admin_chat_id = getattr(bot_config, "ADMIN_CHAT_ID", None)

    groups: list[dict] = []
    order = [
        ("squad", "🏰 Вигарик Основа"),
        ("academy", "🎓 Вигарик Академия"),
        ("events", "⚔️ Вигарик Ивенты"),
    ]
    for key, title in order:
        info = clan_chats.get(key)
        if not info or not info.get("chat_id"):
            continue
        cid = int(info["chat_id"])
        topics = [{"id": 0, "label": "Общий чат"}]
        news = news_targets.get(key)
        if news and news.get("thread_id"):
            topics.append({"id": int(news["thread_id"]), "label": "Новости клана"})
        groups.append({
            "user_id": cid,
            "nick": title,
            "key": key,
            "is_group": True,
            "topics": topics,
        })

    if admin_chat_id:
        groups.append({
            "user_id": int(admin_chat_id),
            "nick": "💬 Базар админов",
            "key": "admin_chat",
            "is_group": True,
            "topics": [{"id": 0, "label": "Общий чат"}],
        })
    return groups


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
    """Закреплённые групповые чаты сверху + личные диалоги по дате последнего сообщения + контакты."""
    q = (request.query.get("q") or "").strip().lower()
    media_only = request.query.get("media_only") == "1"

    m_map = _members_map()
    pinned_groups = _pinned_group_chats()
    group_ids = {g["user_id"] for g in pinned_groups}

    conn = _open_chat_db()
    try:
        where_media = "WHERE TRIM(COALESCE(m.media_path, '')) != ''" if media_only else ""
        rows = conn.execute(
            f"""
            SELECT m.user_id,
                   COUNT(*) AS msg_count,
                   SUM(CASE WHEN TRIM(COALESCE(m.media_path, '')) != '' THEN 1 ELSE 0 END) AS media_count,
                   MAX(m.id) AS last_id,
                   MAX(m.created_at) AS last_at
            FROM chat_messages m
            {where_media}
            GROUP BY m.user_id
            ORDER BY last_at DESC, last_id DESC
            LIMIT 250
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

    stats_by_uid = {int(r["user_id"]): dict(r) for r in rows}

    # 1. Групповые чаты — всегда сверху в фиксированном порядке
    groups_out = []
    for g in pinned_groups:
        cid = g["user_id"]
        st = stats_by_uid.get(cid, {})
        last = last_map.get(int(st.get("last_id") or 0), {})
        preview = last.get("text") or ("🎞 GIF / медиа" if last.get("media_path") else "Написать от лица бота")
        if q and q not in g["nick"].lower() and q not in preview.lower():
            continue
        groups_out.append({
            **g,
            "msg_count": int(st.get("msg_count") or 0),
            "media_count": int(st.get("media_count") or 0),
            "last_text": preview[:80],
            "last_direction": last.get("direction") or "",
            "last_time": last.get("created_at") or "",
        })

    # 2. Личные диалоги — строго по дате последнего сообщения (свежие сверху)
    dialogs = []
    seen_uids = set(group_ids)
    for r in rows:
        uid = int(r["user_id"])
        if uid <= 0 or uid in group_ids:
            continue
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
            preview = "🎞 GIF" if last.get("msg_type") == "animation" else "🖼 Фото / медиа"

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

    # Гарантированная сортировка по дате последнего сообщения (свежие сверху)
    dialogs.sort(key=lambda d: d["last_time"] or "", reverse=True)

    # 3. Контакты из vigarik.db (кто ещё не писал боту)
    contacts = []
    for uid, mem in m_map.items():
        if uid in seen_uids or uid <= 0:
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
        "groups": groups_out,
        "dialogs": dialogs,
        "contacts": contacts[:40],
        "storage": get_media_storage_stats(),
    })


async def api_chat_messages(request: web.Request) -> web.Response:
    try:
        peer_id = int(request.match_info["id"])
    except ValueError:
        return web.json_response({"error": "invalid_id"}, status=400)

    limit = max(20, min(int(request.query.get("limit", 120) or 120), 400))
    media_only = request.query.get("media_only") == "1"

    pinned_by_id = {g["user_id"]: g for g in _pinned_group_chats()}
    group_info = pinned_by_id.get(peer_id)

    m_map = _members_map()
    mem = m_map.get(peer_id, {})

    conn = _open_chat_db()
    try:
        media_sql = "AND TRIM(COALESCE(media_path, '')) != ''" if media_only else ""
        rows = conn.execute(
            f"SELECT * FROM chat_messages WHERE user_id = ? {media_sql} ORDER BY id DESC LIMIT ?",
            (peer_id, limit),
        ).fetchall()
    finally:
        conn.close()

    messages = []
    for r in reversed(rows):
        d = dict(r)
        mp = (d.get("media_path") or "").strip().replace("\\", "/")
        d["media_url"] = f"/api/chats/media/{mp}" if mp else ""
        messages.append(d)

    if group_info:
        peer = {
            "user_id": peer_id,
            "nick": group_info["nick"],
            "username": "",
            "player_tag": "",
            "clan_label": "Групповой чат",
            "trophies": 0,
            "is_group": True,
            "topics": group_info["topics"],
        }
    else:
        peer = {
            "user_id": peer_id,
            "nick": mem.get("game_nick") or mem.get("first_name") or mem.get("username") or f"ID {peer_id}",
            "username": mem.get("username") or "",
            "player_tag": mem.get("player_tag") or "",
            "clan_label": CLAN_LABELS.get(mem.get("clan") or "", "—"),
            "trophies": int(mem.get("trophies") or 0),
            "is_group": False,
            "topics": [],
        }
    return web.json_response({"peer": peer, "messages": messages})


async def api_chats_gallery(request: web.Request) -> web.Response:
    """Общая галерея всех сохранённых картинок и гифок, присланных боту."""
    limit = max(12, min(int(request.query.get("limit", 80) or 80), 200))
    m_map = _members_map()
    pinned_by_id = {g["user_id"]: g for g in _pinned_group_chats()}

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
        grp = pinned_by_id.get(uid)
        mp = (d.get("media_path") or "").strip().replace("\\", "/")
        author = grp["nick"] if grp else (mem.get("game_nick") or d.get("first_name") or mem.get("username") or f"ID {uid}")
        items.append({
            "id": d["id"],
            "user_id": uid,
            "nick": author,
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
    """Отправка текста, фото или GIF игроку или в групповой чат от лица бота."""
    try:
        chat_id = int(request.match_info["id"])
    except ValueError:
        return web.json_response({"ok": False, "error": "Некорректный ID чата"}, status=400)

    token = get_secret("TELEGRAM_BOT_TOKEN", "").strip()
    if not token or ":" not in token:
        return web.json_response({"ok": False, "error": "TELEGRAM_BOT_TOKEN не найден в server_secrets.env"}, status=500)

    text = ""
    thread_id = 0
    file_bytes: bytes | None = None
    file_name = ""
    file_mime = "image/jpeg"

    ct = request.content_type or ""
    if ct.startswith("multipart/"):
        reader = await request.multipart()
        async for part in reader:
            if part.name == "text":
                text = (await part.text()).strip()
            elif part.name == "thread_id":
                raw_tid = (await part.text()).strip()
                thread_id = int(raw_tid) if raw_tid.isdigit() else 0
            elif part.name == "photo":
                file_name = part.filename or "media.jpg"
                file_mime = part.headers.get("Content-Type") or mimetypes.guess_type(file_name)[0] or "image/jpeg"
                file_bytes = await part.read(decode=False)
    else:
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"ok": False, "error": "Некорректный JSON"}, status=400)
        text = str(body.get("text") or "").strip()
        raw_tid = str(body.get("thread_id") or "").strip()
        thread_id = int(raw_tid) if raw_tid.isdigit() else 0

    if not text and not file_bytes:
        return web.json_response({"ok": False, "error": "Введи текст или прикрепи фото/GIF"}, status=400)

    api_base = f"https://api.telegram.org/bot{token}"
    media_rel_path = ""
    is_gif = bool(
        file_bytes and (
            file_mime in ("image/gif", "video/mp4", "video/webm")
            or file_name.lower().endswith((".gif", ".mp4", ".webm"))
        )
    )
    msg_type = "animation" if is_gif else ("photo" if file_bytes else "text")

    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25)) as session:
            if file_bytes:
                month_dir = datetime.now().strftime("%Y-%m")
                target_dir = CHAT_MEDIA_DIR / month_dir
                target_dir.mkdir(parents=True, exist_ok=True)
                ext = Path(file_name).suffix or (".gif" if is_gif else ".jpg")
                fname = f"bot_{abs(chat_id)}_{int(datetime.now().timestamp())}_{uuid.uuid4().hex[:6]}{ext}"
                saved_path = target_dir / fname
                saved_path.write_bytes(file_bytes)
                if not is_gif:
                    saved_path, file_mime = _compress_image_to_webp(saved_path)
                media_rel_path = saved_path.relative_to(CHAT_MEDIA_DIR).as_posix()
                enforce_storage_limits_sync(False)

                form = FormData()
                form.add_field("chat_id", str(chat_id))
                if thread_id > 0:
                    form.add_field("message_thread_id", str(thread_id))
                if text:
                    form.add_field("caption", text)

                if is_gif:
                    form.add_field("animation", file_bytes, filename=file_name, content_type=file_mime)
                    tg_method = "sendAnimation"
                else:
                    form.add_field("photo", file_bytes, filename=file_name, content_type=file_mime)
                    tg_method = "sendPhoto"

                async with session.post(f"{api_base}/{tg_method}", data=form) as resp:
                    tg_res = await resp.json()
            else:
                payload = {"chat_id": chat_id, "text": text}
                if thread_id > 0:
                    payload["message_thread_id"] = thread_id
                async with session.post(f"{api_base}/sendMessage", json=payload) as resp:
                    tg_res = await resp.json()
    except Exception as exc:
        logger.exception("Telegram send error")
        return web.json_response({"ok": False, "error": f"Сбой сети Telegram: {exc}"}, status=502)

    if not tg_res.get("ok"):
        desc = tg_res.get("description") or "Неизвестная ошибка Telegram"
        return web.json_response({"ok": False, "error": f"Telegram: {desc}"}, status=400)

    msg_id = save_chat_message_sync(
        user_id=chat_id,
        direction="admin_web",
        text=text,
        msg_type=msg_type,
        media_path=media_rel_path,
        media_mime=file_mime if file_bytes else "",
    )
    _append_admin_log(
        f"Отправил от лица бота в чат {chat_id}{f' (топик {thread_id})' if thread_id else ''}: "
        f"{'[GIF] ' if is_gif else ('[Фото] ' if file_bytes else '')}{text[:80]}"
    )

    return web.json_response({
        "ok": True,
        "id": msg_id,
        "media_url": f"/api/chats/media/{media_rel_path}" if media_rel_path else "",
    })
