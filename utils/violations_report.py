"""Ежедневная сводка по нарушителям (неактив >= 7д, без цели пуша, без регистрации)."""
import logging
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

import config

logger = logging.getLogger(__name__)

CLAN_SHORT = {
    "squad": "Основа",
    "academy": "Академия",
    "events": "Ивенты",
}


def _norm_tag(tag: Any) -> str:
    return str(tag or "").strip().upper().replace("#", "")


def build_violations_data(
    vigarik_db: Path | str = "vigarik.db",
    stats_db: Path | str = "player_stats.db",
    inactive_days_threshold: int = 7,
) -> dict:
    """Собирает 3 списка нарушителей из vigarik.db и player_stats.db."""
    vpath = Path(vigarik_db)
    spath = Path(stats_db)

    inactive_list: list[dict] = []
    no_push_goal: list[dict] = []
    unregistered: list[dict] = []

    if not vpath.is_file():
        return {
            "inactive": inactive_list,
            "no_push_goal": no_push_goal,
            "unregistered": unregistered,
            "threshold_days": inactive_days_threshold,
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }

    vconn = sqlite3.connect(str(vpath), timeout=15.0)
    vconn.row_factory = sqlite3.Row
    try:
        cols = {r["name"] for r in vconn.execute("PRAGMA table_info(members)").fetchall()}
        hidden_sql = "COALESCE(hidden, 0) = 0" if "hidden" in cols else "1=1"
        members = [dict(r) for r in vconn.execute(f"SELECT * FROM members WHERE {hidden_sql}").fetchall()]

        goals_set = set()
        if vconn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='push_goals'").fetchone():
            goals_set = {
                int(r["user_id"])
                for r in vconn.execute("SELECT user_id FROM push_goals WHERE user_id IS NOT NULL").fetchall()
            }
    finally:
        vconn.close()

    # Последний бой каждого игрока из player_stats.db
    last_battle_map: dict[str, str] = {}
    if spath.is_file():
        sconn = sqlite3.connect(str(spath), timeout=15.0)
        sconn.row_factory = sqlite3.Row
        try:
            if sconn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='battles'").fetchone():
                for r in sconn.execute(
                    "SELECT player_tag, MAX(battle_time) AS last_t FROM battles GROUP BY player_tag"
                ).fetchall():
                    last_battle_map[_norm_tag(r["player_tag"])] = r["last_t"] or ""
        finally:
            sconn.close()

    now_utc = datetime.utcnow()

    for m in members:
        uid = m.get("user_id")
        if not uid:
            continue
        uid = int(uid)
        clan = (m.get("clan") or "").strip()
        role = (m.get("role") or "member").strip()
        if role == "old" or clan not in ("squad", "academy", "events"):
            continue
        reg = int(m.get("registered") or 0) == 1
        nick = str(m.get("game_nick") or m.get("first_name") or m.get("username") or uid)
        username = str(m.get("username") or "")
        clan_label = CLAN_SHORT.get(clan, clan)

        if not reg or not str(m.get("game_nick") or "").strip():
            unregistered.append({
                "user_id": uid,
                "nick": nick,
                "username": username,
                "clan": clan,
                "clan_label": clan_label,
            })
            continue

        # Цель пуша проверяем для Основы и Академии
        if clan in ("squad", "academy") and uid not in goals_set:
            no_push_goal.append({
                "user_id": uid,
                "nick": nick,
                "username": username,
                "clan": clan,
                "clan_label": clan_label,
                "trophies": int(m.get("trophies") or 0),
            })

        # Неактив в игре
        nt = _norm_tag(m.get("player_tag"))
        last_t = last_battle_map.get(nt, "")
        days_off = None
        if last_t:
            try:
                dt = datetime.strptime(last_t[:19], "%Y-%m-%d %H:%M:%S")
                days_off = int(max(0.0, (now_utc - dt).total_seconds()) // 86400)
            except Exception:
                days_off = None

        if days_off is None or days_off >= inactive_days_threshold:
            inactive_list.append({
                "user_id": uid,
                "nick": nick,
                "username": username,
                "clan": clan,
                "clan_label": clan_label,
                "trophies": int(m.get("trophies") or 0),
                "days_off": days_off,
                "last_battle": last_t,
            })

    inactive_list.sort(key=lambda x: (0 if x["days_off"] is None else 1, -(x["days_off"] or 0)))
    no_push_goal.sort(key=lambda x: (x["clan"], x["nick"].lower()))
    unregistered.sort(key=lambda x: (x["clan"], x["nick"].lower()))

    return {
        "inactive": inactive_list,
        "no_push_goal": no_push_goal,
        "unregistered": unregistered,
        "threshold_days": inactive_days_threshold,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }


def format_violations_html(data: dict) -> str:
    """Форматирует HTML-сводку по нарушителям для отправки в Базар админов."""
    import html as html_lib

    def esc(v: Any) -> str:
        return html_lib.escape(str(v or ""))

    inactive = data.get("inactive") or []
    no_push = data.get("no_push_goal") or []
    unreg = data.get("unregistered") or []
    thr = int(data.get("threshold_days") or 7)

    lines = [
        f"🚨 <b>Ежедневная сводка по нарушителям</b> ({esc(data.get('generated_at'))})",
        "",
        f"💤 <b>Неактив в игре ≥ {thr} дн. ({len(inactive)}):</b>",
    ]
    if not inactive:
        lines.append("• Все активны ✅")
    else:
        for it in inactive[:25]:
            d_txt = f"{it['days_off']} дн." if it["days_off"] is not None else "нет боёв"
            u_txt = f" (@{esc(it['username'])})" if it["username"] else ""
            lines.append(f"• {esc(it['nick'])}{u_txt} [{esc(it['clan_label'])}] — <b>{d_txt}</b>")
        if len(inactive) > 25:
            lines.append(f"  … и ещё {len(inactive) - 25}")

    lines += ["", f"🎯 <b>Не выбрали цель пуша ({len(no_push)}):</b>"]
    if not no_push:
        lines.append("• Все выбрали цель ✅")
    else:
        for it in no_push[:25]:
            u_txt = f" (@{esc(it['username'])})" if it["username"] else ""
            lines.append(f"• {esc(it['nick'])}{u_txt} [{esc(it['clan_label'])}]")
        if len(no_push) > 25:
            lines.append(f"  … и ещё {len(no_push) - 25}")

    lines += ["", f"👤 <b>Без регистрации в боте ({len(unreg)}):</b>"]
    if not unreg:
        lines.append("• Все зарегистрированы ✅")
    else:
        for it in unreg[:20]:
            u_txt = f" (@{esc(it['username'])})" if it["username"] else ""
            lines.append(f"• {esc(it['nick'])}{u_txt} [{esc(it['clan_label'])}]")
        if len(unreg) > 20:
            lines.append(f"  … и ещё {len(unreg) - 20}")

    return "\n".join(lines)[:4050]


async def send_daily_violations_report(bot) -> None:
    """Задача планировщика: раз в сутки шлёт сводку нарушителей в Базар админов."""
    chat_id = getattr(config, "ADMIN_CHAT_ID", None)
    if not chat_id:
        return
    try:
        data = build_violations_data()
        text = format_violations_html(data)
        await bot.send_message(chat_id=int(chat_id), text=text, parse_mode="HTML")
        logger.info("Ежедневная сводка по нарушителям отправлена в чат админов %s", chat_id)
    except Exception as exc:
        logger.error("Не удалось отправить ежедневную сводку по нарушителям: %s", exc)
