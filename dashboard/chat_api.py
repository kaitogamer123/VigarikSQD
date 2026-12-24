"""API вкладки «Чаты бота»: групповые чаты, личные диалоги, облачные медиа Telegram и реакции."""
import json
import logging
import mimetypes
import sqlite3
import time
from urllib.parse import quote

import aiohttp
from aiohttp import FormData, web

import config as bot_config
from utils.chat_history import (
    get_media_storage_stats,
    import_telegram_export_sync,
    init_chat_history_db,
    save_chat_message_sync,
    update_message_reaction_sync,
    upsert_chat_topic_sync,
)
from utils.secrets import get_secret

from .admin_actions import _append_admin_log
from .config import CHAT_HISTORY_DB, CHAT_MEDIA_DIR, CLAN_LABELS, VIGARIK_DB

logger = logging.getLogger("dashboard.chats")

# RAM-кэш file_id -> (file_path, expires_ts), чтобы не дёргать getFile на каждый запрос
_tg_file_path_cache: dict[str, tuple[str, float]] = {}
_TG_CACHE_TTL = 1800  # 30 минут

ALLOWED_REACTIONS = {
    "", "👍", "👎", "❤️", "🔥", "🥰", "👏", "😁", "🤔", "🤯", "😱", "🤬", "😢",
    "🎉", "🤩", "🤮", "💩", "🙏", "👌", "🕊", "🤡", "🥱", "🥴", "😍", "🐳",
    "❤️‍🔥", "🌚", "🌭", "💯", "🤣", "⚡", "🍌", "🏆", "💔", "🤨", "😐", "🍓",
    "🍾", "💋", "🖕", "😈", "😴", "😭", "🤓", "👻", "👨‍💻", "👀", "🎃", "🙈",
    "😇", "😨", "🤝", "✍️", "🤗", "🫡", "🎅", "🎄", "☃️", "💅", "🤪", "🗿",
    "🆒", "💘", "🙉", "🦄", "😘", "💊", "🙊", "😎", "👾", "🤷‍♂️", "🤷", "🤷‍♀️",
}


def _pinned_group_chats() -> list[dict]:
    """Закреплённые групповые чаты (Основа, Академия, Ивенты, Базар админов) + известные топики."""
    clan_chats = getattr(bot_config, "CLAN_CHATS", {}) or {}
    news_targets = getattr(bot_config, "ADMIN_NEWS_TARGETS", {}) or {}
    roster_topics = getattr(bot_config, "ROSTER_TOPICS", {}) or {}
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
        topics = [{"id": 0, "label": "💬 Общий чат (General)"}]
        news = news_targets.get(key)
        if news and news.get("thread_id"):
            topics.append({"id": int(news["thread_id"]), "label": "📢 Новости клана"})
        roster = roster_topics.get(key)
        if roster and roster.get("thread_id"):
            topics.append({"id": int(roster["thread_id"]), "label": "📋 Ростер участников"})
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
            "topics": [{"id": 0, "label": "💬 Общий чат (General)"}],
        })
    return groups


def _merge_group_topics(conn: sqlite3.Connection, chat_id: int, base_topics: list[dict]) -> list[dict]:
    """Объединяет топики из config.py с автообнаруженными топиками из chat_topics и chat_messages."""
    by_id: dict[int, str] = {int(t["id"]): t["label"] for t in base_topics}
    for r in conn.execute(
        "SELECT thread_id, title FROM chat_topics WHERE chat_id = ? ORDER BY updated_at DESC",
        (int(chat_id),),
    ).fetchall():
        tid = int(r["thread_id"])
        title = str(r["title"] or "").strip()
        if tid not in by_id or (title and not title.startswith("Топик #") and by_id[tid].startswith("Топик #")):
            by_id[tid] = title or f"Топик #{tid}"
    for r in conn.execute(
        "SELECT DISTINCT thread_id FROM chat_messages WHERE user_id = ? AND COALESCE(thread_id, 0) > 0",
        (int(chat_id),),
    ).fetchall():
        tid = int(r["thread_id"])
        if tid not in by_id:
            by_id[tid] = f"Топик #{tid}"

    ordered = [{"id": 0, "label": by_id.get(0, "💬 Общий чат (General)")}]
    for tid, label in by_id.items():
        if tid != 0:
            ordered.append({"id": tid, "label": label})
    return ordered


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


def _build_media_url(row: dict) -> str:
    fid = (row.get("media_file_id") or "").strip()
    if fid:
        mime = (row.get("media_mime") or "").strip()
        q = f"?mime={quote(mime)}" if mime else ""
        return f"/api/chats/tgfile/{quote(fid, safe='')}{q}"
    mp = (row.get("media_path") or "").strip().replace("\\", "/")
    if mp:
        try:
            target = (CHAT_MEDIA_DIR.resolve() / mp).resolve()
            if target.is_relative_to(CHAT_MEDIA_DIR.resolve()) and target.is_file():
                return f"/api/chats/media/{mp}"
        except Exception:
            pass
    return ""


def _parse_reactions(raw) -> list[str]:
    try:
        val = json.loads(raw or "[]")
        return [str(x) for x in val if x] if isinstance(val, list) else []
    except Exception:
        return []


async def api_chats_list(request: web.Request) -> web.Response:
    """Закреплённые групповые чаты сверху + личные диалоги по дате последнего сообщения + контакты."""
    q = (request.query.get("q") or "").strip().lower()
    media_only = request.query.get("media_only") == "1"

    m_map = _members_map()
    pinned_groups = _pinned_group_chats()
    group_ids = {g["user_id"] for g in pinned_groups}

    conn = _open_chat_db()
    try:
        has_media_cond = "(TRIM(COALESCE(m.media_file_id, '')) != '' OR TRIM(COALESCE(m.media_path, '')) != '')"
        where_media = f"WHERE {has_media_cond}" if media_only else ""
        rows = conn.execute(
            f"""
            SELECT m.user_id,
                   COUNT(*) AS msg_count,
                   SUM(CASE WHEN {has_media_cond} THEN 1 ELSE 0 END) AS media_count,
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

    # 1. Групповые чаты — всегда сверху
    groups_out = []
    for g in pinned_groups:
        cid = g["user_id"]
        st = stats_by_uid.get(cid, {})
        last = last_map.get(int(st.get("last_id") or 0), {})
        has_med = bool(last.get("media_file_id") or last.get("media_path"))
        preview = last.get("text") or ("🎞 GIF / медиа" if has_med else "Написать от лица бота")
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
        if not preview and (last.get("media_file_id") or last.get("media_path")):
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

    dialogs.sort(key=lambda d: d["last_time"] or "", reverse=True)

    # 3. Контакты из vigarik.db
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
    raw_thread = (request.query.get("thread_id") or "").strip()
    filter_thread = int(raw_thread) if raw_thread.lstrip("-").isdigit() else None

    pinned_by_id = {g["user_id"]: g for g in _pinned_group_chats()}
    group_info = pinned_by_id.get(peer_id)

    m_map = _members_map()
    mem = m_map.get(peer_id, {})

    conn = _open_chat_db()
    try:
        topics = _merge_group_topics(conn, peer_id, group_info["topics"]) if group_info else []
        topic_labels = {int(t["id"]): t["label"] for t in topics}

        clauses = ["user_id = ?"]
        params: list = [peer_id]
        if media_only:
            clauses.append("(TRIM(COALESCE(media_file_id, '')) != '' OR TRIM(COALESCE(media_path, '')) != '')")
        if group_info and filter_thread is not None and filter_thread >= 0:
            clauses.append("COALESCE(thread_id, 0) = ?")
            params.append(filter_thread)

        rows = conn.execute(
            f"SELECT * FROM chat_messages WHERE {' AND '.join(clauses)} ORDER BY id DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
    finally:
        conn.close()

    messages = []
    by_tg_id: dict[int, dict] = {}
    for r in reversed(rows):
        d = dict(r)
        d["media_url"] = _build_media_url(d)
        d["reactions"] = _parse_reactions(d.get("reactions"))
        tid = int(d.get("thread_id") or 0)
        d["thread_id"] = tid
        d["topic_label"] = topic_labels.get(tid, f"Топик #{tid}" if tid > 0 else "Общий чат") if group_info else ""
        if d.get("tg_message_id"):
            by_tg_id[int(d["tg_message_id"])] = d
        messages.append(d)

    for d in messages:
        rtid = d.get("reply_to_tg_id")
        if rtid and int(rtid) in by_tg_id:
            orig = by_tg_id[int(rtid)]
            d["reply_preview"] = {
                "author": orig.get("first_name") or orig.get("username") or ("Бот" if orig.get("direction") != "in" else "Игрок"),
                "text": (orig.get("text") or f"[{orig.get('msg_type')}]")[:80],
            }
        else:
            d["reply_preview"] = None

    if group_info:
        peer = {
            "user_id": peer_id,
            "nick": group_info["nick"],
            "username": "",
            "player_tag": "",
            "clan_label": "Групповой чат",
            "trophies": 0,
            "is_group": True,
            "topics": topics,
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
    """Общая галерея всех облачных картинок и гифок из Telegram."""
    limit = max(12, min(int(request.query.get("limit", 80) or 80), 200))
    m_map = _members_map()
    pinned_by_id = {g["user_id"]: g for g in _pinned_group_chats()}

    conn = _open_chat_db()
    try:
        rows = conn.execute(
            "SELECT * FROM chat_messages "
            "WHERE TRIM(COALESCE(media_file_id, '')) != '' OR TRIM(COALESCE(media_path, '')) != '' "
            "ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    finally:
        conn.close()

    items = []
    for r in rows:
        d = dict(r)
        media_url = _build_media_url(d)
        if not media_url:
            continue
        uid = int(d["user_id"])
        mem = m_map.get(uid, {})
        grp = pinned_by_id.get(uid)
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
            "media_url": media_url,
            "created_at": d.get("created_at") or "",
        })
    return web.json_response({"items": items})


async def api_chat_tgfile_proxy(request: web.Request) -> web.StreamResponse:
    """Облачный прокси: отдаёт файл из серверов Telegram с Content-Length и Range (для GIF/video)."""
    file_id = (request.match_info.get("file_id") or "").strip()
    if not file_id or len(file_id) > 200 or "/" in file_id or ".." in file_id:
        return web.Response(status=400, text="Invalid file_id")

    token = get_secret("TELEGRAM_BOT_TOKEN", "").strip()
    if not token or ":" not in token:
        return web.Response(status=500, text="Bot token missing")

    now = time.time()
    cached = _tg_file_path_cache.get(file_id)
    file_path = cached[0] if (cached and cached[1] > now) else ""

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
        if not file_path:
            async with session.get(
                f"https://api.telegram.org/bot{token}/getFile",
                params={"file_id": file_id},
            ) as resp:
                data = await resp.json()
            if not data.get("ok") or not (data.get("result") or {}).get("file_path"):
                return web.Response(status=404, text="Telegram file not found")
            file_path = data["result"]["file_path"]
            if len(_tg_file_path_cache) > 500:
                _tg_file_path_cache.clear()
            _tg_file_path_cache[file_id] = (file_path, now + _TG_CACHE_TTL)

        async with session.get(f"https://api.telegram.org/file/bot{token}/{file_path}") as tg_resp:
            if tg_resp.status != 200:
                _tg_file_path_cache.pop(file_id, None)
                return web.Response(status=404, text="Telegram file expired")

            raw = await tg_resp.read()
            mime = (
                request.query.get("mime")
                or mimetypes.guess_type(file_path)[0]
                or tg_resp.headers.get("Content-Type")
                or "application/octet-stream"
            )

    total = len(raw)
    headers = {
        "Content-Type": mime,
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, max-age=86400",
    }

    range_hdr = request.headers.get("Range")
    if range_hdr and range_hdr.startswith("bytes=") and total > 0:
        try:
            spec = range_hdr.removeprefix("bytes=").split(",")[0].strip()
            s_raw, e_raw = spec.split("-", 1)
            start = int(s_raw) if s_raw else 0
            end = int(e_raw) if e_raw else total - 1
            start = max(0, min(start, total - 1))
            end = max(start, min(end, total - 1))
            chunk = raw[start:end + 1]
            headers["Content-Range"] = f"bytes {start}-{end}/{total}"
            return web.Response(status=206, body=chunk, headers=headers)
        except Exception:
            pass

    return web.Response(status=200, body=raw, headers=headers)


async def api_chat_media_file(request: web.Request) -> web.StreamResponse:
    """Фоллбек для старых локальных файлов из chat_media/, если такие остались."""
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
    """Отправка текста, фото или GIF игроку или в групповой чат от лица бота (0 МБ на диске)."""
    try:
        chat_id = int(request.match_info["id"])
    except ValueError:
        return web.json_response({"ok": False, "error": "Некорректный ID чата"}, status=400)

    token = get_secret("TELEGRAM_BOT_TOKEN", "").strip()
    if not token or ":" not in token:
        return web.json_response({"ok": False, "error": "TELEGRAM_BOT_TOKEN не найден в server_secrets.env"}, status=500)

    text = ""
    thread_id = 0
    reply_to_id = 0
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
            elif part.name == "reply_to_message_id":
                raw_rid = (await part.text()).strip()
                reply_to_id = int(raw_rid) if raw_rid.isdigit() else 0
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
        raw_rid = str(body.get("reply_to_message_id") or "").strip()
        reply_to_id = int(raw_rid) if raw_rid.isdigit() else 0

    if not text and not file_bytes:
        return web.json_response({"ok": False, "error": "Введи текст или прикрепи фото/GIF"}, status=400)

    api_base = f"https://api.telegram.org/bot{token}"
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
                form = FormData()
                form.add_field("chat_id", str(chat_id))
                if thread_id > 0:
                    form.add_field("message_thread_id", str(thread_id))
                if reply_to_id > 0:
                    form.add_field("reply_to_message_id", str(reply_to_id))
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
                if reply_to_id > 0:
                    payload["reply_to_message_id"] = reply_to_id
                async with session.post(f"{api_base}/sendMessage", json=payload) as resp:
                    tg_res = await resp.json()
    except Exception as exc:
        logger.exception("Telegram send error")
        return web.json_response({"ok": False, "error": f"Сбой сети Telegram: {exc}"}, status=502)

    if not tg_res.get("ok"):
        desc = tg_res.get("description") or "Неизвестная ошибка Telegram"
        return web.json_response({"ok": False, "error": f"Telegram: {desc}"}, status=400)

    res_obj = tg_res.get("result") or {}
    tg_msg_id = res_obj.get("message_id")
    saved_file_id = ""
    if res_obj.get("photo"):
        saved_file_id = res_obj["photo"][-1].get("file_id") or ""
        file_mime = "image/jpeg"
    elif res_obj.get("animation"):
        saved_file_id = res_obj["animation"].get("file_id") or ""
        file_mime = res_obj["animation"].get("mime_type") or "video/mp4"

    msg_id = save_chat_message_sync(
        user_id=chat_id,
        direction="admin_web",
        text=text,
        msg_type=msg_type,
        media_path="",
        media_file_id=saved_file_id,
        media_mime=file_mime if saved_file_id else "",
        tg_message_id=tg_msg_id,
        reply_to_tg_id=reply_to_id if reply_to_id > 0 else None,
        thread_id=thread_id if thread_id > 0 else 0,
    )
    _append_admin_log(
        f"Отправил от лица бота в чат {chat_id}{f' (топик {thread_id})' if thread_id else ''}: "
        f"{'[GIF] ' if is_gif else ('[Фото] ' if file_bytes else '')}{text[:80]}"
    )

    return web.json_response({
        "ok": True,
        "id": msg_id,
        "tg_message_id": tg_msg_id,
    })


async def api_chat_react(request: web.Request) -> web.Response:
    """Поставить или снять реакцию от лица бота на сообщение через Telegram setMessageReaction."""
    try:
        chat_id = int(request.match_info["id"])
    except ValueError:
        return web.json_response({"ok": False, "error": "Некорректный ID чата"}, status=400)

    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Некорректный JSON"}, status=400)

    try:
        tg_message_id = int(body.get("message_id"))
    except (TypeError, ValueError):
        return web.json_response({"ok": False, "error": "Некорректный message_id"}, status=400)

    emoji = str(body.get("emoji") or "").strip()
    if emoji not in ALLOWED_REACTIONS:
        return web.json_response({"ok": False, "error": "Эта реакция не поддерживается Telegram Bot API"}, status=400)

    token = get_secret("TELEGRAM_BOT_TOKEN", "").strip()
    if not token or ":" not in token:
        return web.json_response({"ok": False, "error": "TELEGRAM_BOT_TOKEN не найден"}, status=500)

    reaction_list = [{"type": "emoji", "emoji": emoji}] if emoji else []
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.post(
                f"https://api.telegram.org/bot{token}/setMessageReaction",
                json={
                    "chat_id": chat_id,
                    "message_id": tg_message_id,
                    "reaction": reaction_list,
                },
            ) as resp:
                tg_res = await resp.json()
    except Exception as exc:
        return web.json_response({"ok": False, "error": f"Сбой сети Telegram: {exc}"}, status=502)

    if not tg_res.get("ok"):
        return web.json_response({"ok": False, "error": f"Telegram: {tg_res.get('description', 'ошибка')}"}, status=400)

    update_message_reaction_sync(chat_id, tg_message_id, emoji)
    _append_admin_log(
        f"Реакция от бота в чате {chat_id} на msg #{tg_message_id}: {emoji or 'снята'}"
    )
    return web.json_response({"ok": True, "emoji": emoji})


async def api_chat_import_json(request: web.Request) -> web.Response:
    """Импорт истории чата из Telegram Desktop result.json в выбранный чат."""
    try:
        chat_id = int(request.match_info["id"])
    except ValueError:
        return web.json_response({"ok": False, "error": "Некорректный ID чата"}, status=400)

    raw_bytes = b""
    ct = request.content_type or ""
    if ct.startswith("multipart/"):
        reader = await request.multipart()
        async for part in reader:
            if part.name == "file":
                raw_bytes = await part.read(decode=False)
                break
    else:
        raw_bytes = await request.read()

    if not raw_bytes:
        return web.json_response({"ok": False, "error": "Файл пуст"}, status=400)

    try:
        export_data = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        return web.json_response({"ok": False, "error": f"Некорректный JSON: {exc}"}, status=400)

    token = get_secret("TELEGRAM_BOT_TOKEN", "").strip()
    bot_uid = int(token.split(":")[0]) if (token and ":" in token and token.split(":")[0].isdigit()) else 0

    res = import_telegram_export_sync(chat_id, export_data, bot_user_id=bot_uid, max_messages=500)
    _append_admin_log(
        f"Импортировал историю JSON в чат {chat_id}: добавлено {res['imported']}, пропущено дублей {res['skipped']}"
    )
    return web.json_response({"ok": True, **res})


async def api_chat_add_topic(request: web.Request) -> web.Response:
    """Ручное добавление или переименование топика форум-группы (ID + название)."""
    try:
        chat_id = int(request.match_info["id"])
    except ValueError:
        return web.json_response({"ok": False, "error": "Некорректный ID чата"}, status=400)
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Некорректный JSON"}, status=400)
    try:
        thread_id = int(body.get("thread_id"))
    except (TypeError, ValueError):
        return web.json_response({"ok": False, "error": "ID топика должен быть числом"}, status=400)
    if thread_id <= 0:
        return web.json_response({"ok": False, "error": "ID топика должен быть > 0"}, status=400)
    title = str(body.get("title") or "").strip()[:60] or f"Топик #{thread_id}"
    upsert_chat_topic_sync(chat_id, thread_id, title)
    _append_admin_log(f"Добавил/переименовал топик #{thread_id} («{title}») в чате {chat_id}")
    return web.json_response({"ok": True, "thread_id": thread_id, "title": title})
