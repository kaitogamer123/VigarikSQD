"""Безопасные базовые админ-действия из веб-дашборда с записью в admin_actions.log."""
import asyncio
import html as html_lib
import json
import logging
import mimetypes
import os
import sqlite3
from datetime import datetime
import aiohttp
from aiohttp import FormData, web

import config as bot_config
from utils.chat_history import save_chat_message_sync
from utils.secrets import get_secret
from utils.violations_report import build_violations_data, format_violations_html

from .config import LOG_FILES, STATS_DB, VIGARIK_DB

logger = logging.getLogger("dashboard.admin")

ALLOWED_PROPOSAL_STATUSES = {"pending", "approved", "answered", "rejected"}
ALLOWED_CONFLICT_RESOLUTIONS = {"resolved_web", "ignored_web"}
ALLOWED_SETTING_PREFIXES = ("push_norms_", "tournament_topic_")

_sync_lock = asyncio.Lock()


def _append_admin_log(action_text: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"{ts} | INFO | [WEB-DASHBOARD] {action_text}\n"
    try:
        with LOG_FILES["admin_actions"].open("a", encoding="utf-8") as fh:
            fh.write(line)
    except Exception as exc:
        logger.warning("Не удалось записать в admin_actions.log: %s", exc)


def _open_vigarik_rw() -> sqlite3.Connection:
    conn = sqlite3.connect(str(VIGARIK_DB), timeout=20.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


async def _notify_proposal_author(user_id: int, proposal_id: int, status: str, reply_text: str = "") -> bool:
    """Отправляет игроку уведомление/ответ в ЛС от лица бота и фиксирует в chat_history.db."""
    token = get_secret("TELEGRAM_BOT_TOKEN", "").strip()
    if not token or ":" not in token or not user_id:
        return False

    safe_reply = html_lib.escape(reply_text.strip()) if reply_text else ""
    if status == "answered":
        if not safe_reply:
            return False
        html_msg = (
            f"✉️ <b>Ответ от Администрации по вашему предложению №{proposal_id}:</b>\n\n"
            f"{safe_reply}"
        )
        plain_msg = f"Ответ по предложению №{proposal_id}:\n{reply_text.strip()}"
    elif status == "approved":
        html_msg = f"✅ <b>Твоё предложение №{proposal_id} одобрено администрацией!</b>"
        if safe_reply:
            html_msg += f"\n\n{safe_reply}"
        plain_msg = f"Предложение №{proposal_id} одобрено." + (f"\n{reply_text.strip()}" if reply_text else "")
    elif status == "rejected":
        html_msg = (
            f"😔 <b>Твоё предложение №{proposal_id} было рассмотрено и отклонено.</b>\n"
            "Ты можешь отправить новое предложение в любой момент."
        )
        if safe_reply:
            html_msg += f"\n\nКомментарий: {safe_reply}"
        plain_msg = f"Предложение №{proposal_id} отклонено." + (f"\nКомментарий: {reply_text.strip()}" if reply_text else "")
    else:
        return False

    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": int(user_id), "text": html_msg, "parse_mode": "HTML"},
            ) as resp:
                res = await resp.json()
        if res.get("ok"):
            tg_mid = (res.get("result") or {}).get("message_id")
            save_chat_message_sync(
                user_id=int(user_id),
                direction="admin_web",
                text=plain_msg,
                msg_type="text",
                tg_message_id=tg_mid,
            )
            return True
    except Exception as exc:
        logger.warning("Не удалось уведомить игрока %s по предложке #%s: %s", user_id, proposal_id, exc)
    return False


async def handle_proposal_status(request: web.Request) -> web.Response:
    try:
        proposal_id = int(request.match_info["id"])
    except (KeyError, ValueError):
        return web.json_response({"ok": False, "error": "Некорректный ID предложки"}, status=400)
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Некорректный JSON"}, status=400)

    status = str(body.get("status") or "").strip().lower()
    reply_text = str(body.get("reply_text") or "").strip()
    if status not in ALLOWED_PROPOSAL_STATUSES:
        return web.json_response({"ok": False, "error": "Недопустимый статус"}, status=400)
    if status == "answered" and not reply_text:
        return web.json_response({"ok": False, "error": "Введите текст ответа"}, status=400)

    if not VIGARIK_DB.is_file():
        return web.json_response({"ok": False, "error": "vigarik.db не найдена"}, status=404)

    conn = _open_vigarik_rw()
    try:
        row = conn.execute("SELECT from_id FROM proposals WHERE id = ?", (proposal_id,)).fetchone()
        if not row:
            return web.json_response({"ok": False, "error": "Предложка не найдена"}, status=404)
        from_id = int(row["from_id"])
        conn.execute("UPDATE proposals SET status = ? WHERE id = ?", (status, proposal_id))
        conn.commit()
    finally:
        conn.close()

    notified = await _notify_proposal_author(from_id, proposal_id, status, reply_text)
    _append_admin_log(
        f"Предложка #{proposal_id} → {status}"
        + (f" (ответ: {reply_text[:60]})" if reply_text else "")
        + (" [ЛС доставлено]" if notified else " [ЛС не доставлено]")
    )
    return web.json_response({"ok": True, "id": proposal_id, "status": status, "notified": notified})


async def handle_conflict_resolve(request: web.Request) -> web.Response:
    try:
        conflict_id = int(request.match_info["id"])
    except (KeyError, ValueError):
        return web.json_response({"ok": False, "error": "Некорректный ID конфликта"}, status=400)
    try:
        body = await request.json()
    except Exception:
        body = {}
    resolution = str(body.get("resolution") or "resolved_web").strip()
    if resolution not in ALLOWED_CONFLICT_RESOLUTIONS:
        resolution = "resolved_web"

    if not VIGARIK_DB.is_file():
        return web.json_response({"ok": False, "error": "vigarik.db не найдена"}, status=404)

    conn = _open_vigarik_rw()
    try:
        cur = conn.execute(
            "UPDATE clan_entry_conflicts SET status = 'resolved', resolution = ?, "
            "resolved_by = 0, resolved_at = datetime('now') WHERE id = ? AND status = 'pending'",
            (resolution, conflict_id),
        )
        conn.commit()
        updated = cur.rowcount > 0
    finally:
        conn.close()

    if not updated:
        return web.json_response({"ok": False, "error": "Конфликт не найден или уже закрыт"}, status=404)

    _append_admin_log(f"Закрыл конфликт входа #{conflict_id} ({resolution})")
    return web.json_response({"ok": True, "id": conflict_id, "status": "resolved"})


async def handle_update_push_norm(request: web.Request) -> web.Response:
    """Обновление коэффициента и лиги для пуш-нормы (squad/academy) из веба."""
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Некорректный JSON"}, status=400)

    clan = str(body.get("clan") or "").strip().lower()
    key = str(body.get("key") or "").strip()
    league = str(body.get("league") or "").strip()
    try:
        coef = float(str(body.get("coef")).replace(",", "."))
    except (TypeError, ValueError):
        return web.json_response({"ok": False, "error": "Коэффициент должен быть числом"}, status=400)

    if clan not in ("squad", "academy"):
        return web.json_response({"ok": False, "error": "Клан должен быть squad или academy"}, status=400)
    if key not in ("trophies_main", "trophies_alt", "league_main", "league_alt"):
        return web.json_response({"ok": False, "error": "Неизвестный ключ нормы"}, status=400)
    if coef <= 1.0 or coef > 5.0:
        return web.json_response({"ok": False, "error": "Коэффициент должен быть в пределах (1, 5]"}, status=400)
    if not league or len(league) > 30:
        return web.json_response({"ok": False, "error": "Лига должна быть строкой 1..30 символов"}, status=400)

    try:
        from push_system.control import set_push_norm
        await set_push_norm(clan, key, coef, league)
    except Exception as exc:
        return web.json_response({"ok": False, "error": f"Ошибка сохранения: {exc}"}, status=500)

    _append_admin_log(f"Обновил норму пуша {clan}.{key} → ÷{coef:g} / {league}")
    return web.json_response({"ok": True, "clan": clan, "key": key, "coef": coef, "league": league})


async def handle_trigger_sync(request: web.Request) -> web.Response:
    """Ручной запуск сбора статистики активных игроков (через stats_collector)."""
    if _sync_lock.locked():
        return web.json_response({"ok": False, "error": "Синхронизация уже выполняется"}, status=409)

    async with _sync_lock:
        try:
            from utils.stats_collector import collect_active_once
            saved = await collect_active_once()
            _append_admin_log(f"Запустил ручной сбор статистики активных игроков (новых боёв: {saved})")
            return web.json_response({"ok": True, "saved_battles": int(saved or 0)})
        except Exception as exc:
            logger.exception("Manual sync error")
            return web.json_response({"ok": False, "error": str(exc)}, status=500)


async def handle_member_update(request: web.Request) -> web.Response:
    """Обновляет роль, клан и/или цель пуша игрока из карточки/полного профиля."""
    try:
        user_id = int(request.match_info["id"])
    except (KeyError, ValueError):
        return web.json_response({"ok": False, "error": "Некорректный user_id"}, status=400)
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Некорректный JSON"}, status=400)

    if not VIGARIK_DB.is_file():
        return web.json_response({"ok": False, "error": "vigarik.db не найдена"}, status=404)

    new_role = body.get("role")
    new_clan = body.get("clan")
    new_goal = body.get("push_goal")

    valid_roles = {"president", "grand_vice", "vice", "veteran", "helper", "member", "old"}
    valid_clans = {"squad", "academy", "events", ""}
    valid_goals = {"trophies", "league", ""}

    changes = []
    conn = _open_vigarik_rw()
    try:
        row = conn.execute("SELECT * FROM members WHERE user_id = ?", (user_id,)).fetchone()
        if not row:
            return web.json_response({"ok": False, "error": "Участник не найден"}, status=404)
        member = dict(row)

        if new_role is not None:
            r = str(new_role).strip()
            if r not in valid_roles:
                return web.json_response({"ok": False, "error": "Неизвестная роль"}, status=400)
            conn.execute("UPDATE members SET role = ?, updated_at = datetime('now') WHERE user_id = ?", (r, user_id))
            changes.append(f"роль → {r}")
            # Синхронизируем admins.txt
            admins_path = getattr(bot_config, "ADMINS_FILE_PATH", "admins.txt")
            uname = member.get("username") or "unknown"
            clan_val = (new_clan if new_clan is not None else member.get("clan")) or "none"
            lines = []
            if os.path.exists(admins_path):
                with open(admins_path, "r", encoding="utf-8") as fh:
                    lines = [ln for ln in fh if not ln.strip().startswith(f"{user_id}:")]
            if r not in ("member", "old"):
                lines.append(f"{user_id}:{uname}:{r}:{clan_val}\n")
            with open(admins_path, "w", encoding="utf-8") as fh:
                fh.writelines(lines)

        if new_clan is not None:
            c = str(new_clan).strip()
            if c not in valid_clans:
                return web.json_response({"ok": False, "error": "Неизвестный клан"}, status=400)
            c_db = c if c else None
            conn.execute(
                "UPDATE members SET clan = ?, clan_joined_at = COALESCE(clan_joined_at, datetime('now')), "
                "updated_at = datetime('now') WHERE user_id = ?",
                (c_db, user_id),
            )
            changes.append(f"клан → {c or 'без клана'}")

        if new_goal is not None:
            g = str(new_goal).strip()
            if g not in valid_goals:
                return web.json_response({"ok": False, "error": "Неизвестная цель пуша"}, status=400)
            if g == "":
                conn.execute("DELETE FROM push_goals WHERE user_id = ?", (user_id,))
                changes.append("цель пуша сброшена")
            else:
                conn.execute(
                    """INSERT INTO push_goals (user_id, goal, chosen_at, season_id)
                       VALUES (?, ?, datetime('now'), 'current')
                       ON CONFLICT(user_id) DO UPDATE SET goal = excluded.goal, chosen_at = datetime('now')""",
                    (user_id, g),
                )
                changes.append(f"цель пуша → {g}")

        conn.commit()
    finally:
        conn.close()

    if changes:
        _append_admin_log(f"Обновил игрока ID {user_id}: {', '.join(changes)}")
    return web.json_response({"ok": True, "changes": changes})


async def handle_violations_get(request: web.Request) -> web.Response:
    days = max(1, min(int(request.query.get("days", 7) or 7), 60))
    data = build_violations_data(VIGARIK_DB, STATS_DB, inactive_days_threshold=days)
    return web.json_response(data)


async def handle_violations_send(request: web.Request) -> web.Response:
    """Отправляет сводку по нарушителям в Базар админов по кнопке на сайте."""
    token = get_secret("TELEGRAM_BOT_TOKEN", "").strip()
    admin_chat_id = getattr(bot_config, "ADMIN_CHAT_ID", None)
    if not token or not admin_chat_id:
        return web.json_response({"ok": False, "error": "Не настроен TELEGRAM_BOT_TOKEN или ADMIN_CHAT_ID"}, status=500)

    data = build_violations_data(VIGARIK_DB, STATS_DB, inactive_days_threshold=7)
    html_text = format_violations_html(data)

    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": int(admin_chat_id), "text": html_text, "parse_mode": "HTML"},
            ) as resp:
                res = await resp.json()
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=502)

    if not res.get("ok"):
        return web.json_response({"ok": False, "error": res.get("description", "Ошибка Telegram")}, status=400)

    _append_admin_log("Отправил сводку по нарушителям в Базар админов из панели")
    return web.json_response({
        "ok": True,
        "counts": {
            "inactive": len(data["inactive"]),
            "no_push_goal": len(data["no_push_goal"]),
            "unregistered": len(data["unregistered"]),
        },
    })


async def handle_broadcast(request: web.Request) -> web.Response:
    """Рассылка объявлений из веба в новостные топики кланов или должникам в ЛС."""
    token = get_secret("TELEGRAM_BOT_TOKEN", "").strip()
    if not token or ":" not in token:
        return web.json_response({"ok": False, "error": "TELEGRAM_BOT_TOKEN не найден"}, status=500)

    target = ""
    text = ""
    file_bytes: bytes | None = None
    file_name = ""
    file_mime = "image/jpeg"

    ct = request.content_type or ""
    if ct.startswith("multipart/"):
        reader = await request.multipart()
        async for part in reader:
            if part.name == "target":
                target = (await part.text()).strip()
            elif part.name == "text":
                text = (await part.text()).strip()
            elif part.name == "photo":
                file_name = part.filename or "media.jpg"
                file_mime = part.headers.get("Content-Type") or mimetypes.guess_type(file_name)[0] or "image/jpeg"
                file_bytes = await part.read(decode=False)
    else:
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"ok": False, "error": "Некорректный JSON"}, status=400)
        target = str(body.get("target") or "").strip()
        text = str(body.get("text") or "").strip()

    if not text and not file_bytes:
        return web.json_response({"ok": False, "error": "Введите текст или прикрепите фото/GIF"}, status=400)

    news = getattr(bot_config, "ADMIN_NEWS_TARGETS", {}) or {}
    destinations: list[tuple[int, int]] = []  # (chat_id, thread_id)

    if target in ("news_squad", "news_academy", "news_events"):
        ckey = target.removeprefix("news_")
        info = news.get(ckey)
        if info:
            destinations.append((int(info["chat_id"]), int(info.get("thread_id") or 0)))
    elif target == "news_all":
        for ckey in ("squad", "academy", "events"):
            info = news.get(ckey)
            if info:
                destinations.append((int(info["chat_id"]), int(info.get("thread_id") or 0)))
    elif target == "dm_no_push":
        v = build_violations_data(VIGARIK_DB, STATS_DB)
        destinations = [(int(x["user_id"]), 0) for x in v["no_push_goal"]]
    elif target == "dm_inactive":
        v = build_violations_data(VIGARIK_DB, STATS_DB, inactive_days_threshold=7)
        destinations = [(int(x["user_id"]), 0) for x in v["inactive"]]
    else:
        return web.json_response({"ok": False, "error": "Неизвестная аудитория рассылки"}, status=400)

    if not destinations:
        return web.json_response({"ok": True, "sent": 0, "failed": 0, "total": 0})

    is_gif = bool(
        file_bytes and (
            file_mime in ("image/gif", "video/mp4", "video/webm")
            or file_name.lower().endswith((".gif", ".mp4", ".webm"))
        )
    )
    api_base = f"https://api.telegram.org/bot{token}"
    sent = 0
    failed = 0

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
        for cid, tid in destinations:
            try:
                if file_bytes:
                    form = FormData()
                    form.add_field("chat_id", str(cid))
                    if tid > 0:
                        form.add_field("message_thread_id", str(tid))
                    if text:
                        form.add_field("caption", text)
                    if is_gif:
                        form.add_field("animation", file_bytes, filename=file_name, content_type=file_mime)
                        method = "sendAnimation"
                    else:
                        form.add_field("photo", file_bytes, filename=file_name, content_type=file_mime)
                        method = "sendPhoto"
                    async with session.post(f"{api_base}/{method}", data=form) as resp:
                        r = await resp.json()
                else:
                    payload = {"chat_id": cid, "text": text}
                    if tid > 0:
                        payload["message_thread_id"] = tid
                    async with session.post(f"{api_base}/sendMessage", json=payload) as resp:
                        r = await resp.json()
                if r.get("ok"):
                    sent += 1
                else:
                    failed += 1
            except Exception:
                failed += 1
            await asyncio.sleep(0.06)

    _append_admin_log(f"Рассылка ({target}): доставлено {sent}, ошибок {failed} | {text[:60]}")
    return web.json_response({"ok": True, "sent": sent, "failed": failed, "total": len(destinations)})
