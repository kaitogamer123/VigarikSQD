"""Безопасные базовые админ-действия из веб-дашборда с записью в admin_actions.log."""
import asyncio
import html as html_lib
import json
import logging
import sqlite3
from datetime import datetime
import aiohttp
from aiohttp import web

from utils.chat_history import save_chat_message_sync
from utils.secrets import get_secret

from .config import LOG_FILES, VIGARIK_DB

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
