"""Read-only аналитика и выборки по всем 4 SQLite-базам ViGarik Squad."""
import json
import re
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import aiohttp

from utils.secrets import get_secret

from .config import (
    CHAT_HISTORY_DB,
    CLAN_LABELS,
    LEAGUE_DB,
    LOG_FILES,
    OLD_MEMB_DB,
    ROLE_LABELS,
    STATS_DB,
    VIGARIK_DB,
)

# 5-минутный RAM-кэш live-профилей Brawl Stars API по нормализованному тегу
_bs_profile_cache: dict[str, tuple[dict, float]] = {}
_BS_CACHE_TTL = 300

LEFT_REASON_RU = {
    "left_chat": "Вышел из чата",
    "daily_check": "Не найден в чатах",
    "kicked": "Исключён",
}

# SQL-логика исхода боя, идентичная player_stats_db._OUTCOME_SQL
OUTCOME_SQL = """
CASE
    WHEN LOWER(COALESCE(result, '')) IN ('victory', 'defeat', 'draw') THEN LOWER(result)
    WHEN LOWER(COALESCE(mode, '')) LIKE '%soloshowdown%' AND rank IS NOT NULL THEN
        CASE WHEN rank <= 4 THEN 'victory' ELSE 'defeat' END
    WHEN LOWER(COALESCE(mode, '')) LIKE '%duoshowdown%' AND rank IS NOT NULL THEN
        CASE WHEN rank <= 2 THEN 'victory' ELSE 'defeat' END
    WHEN LOWER(COALESCE(mode, '')) LIKE '%trioshowdown%' AND rank IS NOT NULL THEN
        CASE WHEN rank <= 1 THEN 'victory' ELSE 'defeat' END
    ELSE 'other'
END
"""


def _open_ro(path: Path) -> sqlite3.Connection | None:
    if not path.is_file():
        return None
    try:
        uri = f"file:{path.as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn
    except Exception:
        try:
            conn = sqlite3.connect(str(path), timeout=10.0)
            conn.row_factory = sqlite3.Row
            return conn
        except Exception:
            return None


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return bool(row)


def _table_cols(conn: sqlite3.Connection, table: str) -> set[str]:
    try:
        return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    except Exception:
        return set()


def _norm_tag(tag: Any) -> str:
    return str(tag or "").strip().upper().replace("#", "")


STATUS_RU = {
    "pending": "ожидает",
    "approved": "одобрено",
    "answered": "отвечено",
    "rejected": "отклонено",
    "resolved": "решено",
    "solved": "решено",
    "closed": "закрыто",
    "cancelled": "отменено",
    "expired": "истекло",
}


def _ru_status(val: Any) -> str:
    s = str(val or "").strip().lower()
    return STATUS_RU.get(s, s or "—")


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(val or 0)
    except (TypeError, ValueError):
        return default


def _days_axis(days: int = 14) -> list[str]:
    today = datetime.utcnow().date()
    return [(today - timedelta(days=days - 1 - i)).isoformat() for i in range(days)]


# ─── 1. ОБЗОР (OVERVIEW) ─────────────────────────────────────────────────────

def get_overview() -> dict:
    days_14 = _days_axis(14)
    kpi = {
        "members_total": 0,
        "members_registered": 0,
        "members_unregistered": 0,
        "twinks_total": 0,
        "total_trophies": 0,
        "top_player": None,
        "battles_24h": 0,
        "battles_7d": 0,
        "winrate_7d": 0.0,
        "trophy_delta_7d": 0,
        "leagues_total": 0,
        "leagues_verified": 0,
        "scrims_active": 0,
        "lft_active": 0,
        "tournaments_active": 0,
        "proposals_pending": 0,
        "conflicts_pending": 0,
        "archived_members": 0,
    }
    clans_dist: list[dict] = []
    push_summary = {"trophies": 0, "league": 0, "undecided": 0, "total": 0}
    daily_battles = {d: {"date": d, "battles": 0, "wins": 0, "trophies": 0} for d in days_14}
    top_brawlers: list[dict] = []
    top_modes: list[dict] = []
    recent_events: list[dict] = []

    # ── vigarik.db ──
    vconn = _open_ro(VIGARIK_DB)
    if vconn:
        try:
            mcols = _table_cols(vconn, "members")
            hidden_sql = "COALESCE(hidden, 0) = 0" if "hidden" in mcols else "1=1"
            rows = vconn.execute(f"SELECT * FROM members WHERE {hidden_sql}").fetchall()
            kpi["members_total"] = len(rows)
            reg_rows = [r for r in rows if _safe_int(r["registered"]) == 1]
            kpi["members_registered"] = len(reg_rows)
            kpi["members_unregistered"] = len(rows) - len(reg_rows)
            kpi["total_trophies"] = sum(_safe_int(r["trophies"]) for r in reg_rows)

            if reg_rows:
                top = max(reg_rows, key=lambda r: _safe_int(r["trophies"]))
                kpi["top_player"] = {
                    "user_id": top["user_id"],
                    "nick": top["game_nick"] or top["username"] or str(top["user_id"]),
                    "trophies": _safe_int(top["trophies"]),
                    "clan": top["clan"],
                }

            # Распределение по кланам
            clan_buckets: dict[str, dict] = {}
            for r in rows:
                c = (r["clan"] or "none").strip() or "none"
                b = clan_buckets.setdefault(c, {"clan": c, "label": CLAN_LABELS.get(c, "Без клана"), "count": 0, "registered": 0, "trophies": 0})
                b["count"] += 1
                if _safe_int(r["registered"]) == 1:
                    b["registered"] += 1
                    b["trophies"] += _safe_int(r["trophies"])
            clans_dist = sorted(clan_buckets.values(), key=lambda x: x["count"], reverse=True)

            if _table_exists(vconn, "member_twinks"):
                kpi["twinks_total"] = _safe_int(
                    vconn.execute("SELECT COUNT(*) FROM member_twinks").fetchone()[0]
                )

            if _table_exists(vconn, "proposals"):
                kpi["proposals_pending"] = _safe_int(
                    vconn.execute("SELECT COUNT(*) FROM proposals WHERE status = 'pending'").fetchone()[0]
                )
                for p in vconn.execute(
                    "SELECT p.id, p.from_id, p.text, p.sent_at, p.status, m.game_nick, m.username "
                    "FROM proposals p LEFT JOIN members m ON m.user_id = p.from_id "
                    "ORDER BY p.id DESC LIMIT 5"
                ).fetchall():
                    recent_events.append({
                        "type": "proposal",
                        "title": f"Предложка #{p['id']} ({_ru_status(p['status'])})",
                        "subtitle": f"{p['game_nick'] or p['username'] or p['from_id']}: {(p['text'] or '')[:70]}",
                        "time": p["sent_at"] or "",
                    })

            if _table_exists(vconn, "clan_entry_conflicts"):
                kpi["conflicts_pending"] = _safe_int(
                    vconn.execute("SELECT COUNT(*) FROM clan_entry_conflicts WHERE status = 'pending'").fetchone()[0]
                )
                for c in vconn.execute(
                    "SELECT id, user_id, username, old_clan, new_clan, status, created_at "
                    "FROM clan_entry_conflicts ORDER BY id DESC LIMIT 4"
                ).fetchall():
                    recent_events.append({
                        "type": "conflict",
                        "title": f"Конфликт входа #{c['id']} ({_ru_status(c['status'])})",
                        "subtitle": f"{c['username'] or c['user_id']}: {CLAN_LABELS.get(c['old_clan'] or '', c['old_clan'] or '—')} → {CLAN_LABELS.get(c['new_clan'] or '', c['new_clan'] or '—')}",
                        "time": c["created_at"] or "",
                    })

            if _table_exists(vconn, "push_goals"):
                push_members = [
                    r for r in reg_rows if (r["clan"] or "") in ("squad", "academy")
                ]
                push_ids = {int(r["user_id"]) for r in push_members if r["user_id"]}
                goals_rows = vconn.execute("SELECT user_id, goal FROM push_goals").fetchall()
                goal_map = {int(g["user_id"]): g["goal"] for g in goals_rows if g["user_id"] in push_ids}
                push_summary["total"] = len(push_ids)
                push_summary["trophies"] = sum(1 for v in goal_map.values() if v == "trophies")
                push_summary["league"] = sum(1 for v in goal_map.values() if v == "league")
                push_summary["undecided"] = max(0, len(push_ids) - len(goal_map))
        finally:
            vconn.close()

    # ── player_stats.db ──
    sconn = _open_ro(STATS_DB)
    if sconn:
        try:
            if _table_exists(sconn, "battles"):
                r24 = sconn.execute(
                    "SELECT COUNT(*) FROM battles WHERE datetime(battle_time) >= datetime('now', '-1 day')"
                ).fetchone()
                kpi["battles_24h"] = _safe_int(r24[0]) if r24 else 0

                r7 = sconn.execute(
                    f"""SELECT COUNT(*) AS cnt,
                               SUM(CASE WHEN ({OUTCOME_SQL}) = 'victory' THEN 1 ELSE 0 END) AS wins,
                               SUM(CASE WHEN ({OUTCOME_SQL}) = 'defeat' THEN 1 ELSE 0 END) AS losses,
                               COALESCE(SUM(trophy_change), 0) AS tr
                        FROM battles WHERE datetime(battle_time) >= datetime('now', '-7 days')"""
                ).fetchone()
                if r7:
                    kpi["battles_7d"] = _safe_int(r7["cnt"])
                    w, l = _safe_int(r7["wins"]), _safe_int(r7["losses"])
                    kpi["winrate_7d"] = round(w * 100.0 / (w + l), 1) if (w + l) > 0 else 0.0
                    kpi["trophy_delta_7d"] = _safe_int(r7["tr"])

                for row in sconn.execute(
                    f"""SELECT substr(battle_time, 1, 10) AS d,
                               COUNT(*) AS cnt,
                               SUM(CASE WHEN ({OUTCOME_SQL}) = 'victory' THEN 1 ELSE 0 END) AS wins,
                               COALESCE(SUM(trophy_change), 0) AS tr
                        FROM battles
                        WHERE datetime(battle_time) >= datetime('now', '-14 days')
                        GROUP BY d"""
                ).fetchall():
                    d = row["d"]
                    if d in daily_battles:
                        daily_battles[d] = {
                            "date": d,
                            "battles": _safe_int(row["cnt"]),
                            "wins": _safe_int(row["wins"]),
                            "trophies": _safe_int(row["tr"]),
                        }

                bcols = _table_cols(sconn, "battles")
                if "brawler" in bcols:
                    for row in sconn.execute(
                        f"""SELECT brawler, COUNT(*) AS cnt,
                                   SUM(CASE WHEN ({OUTCOME_SQL}) = 'victory' THEN 1 ELSE 0 END) AS wins,
                                   SUM(CASE WHEN ({OUTCOME_SQL}) = 'defeat' THEN 1 ELSE 0 END) AS losses
                            FROM battles
                            WHERE TRIM(COALESCE(brawler, '')) != ''
                              AND datetime(battle_time) >= datetime('now', '-14 days')
                            GROUP BY brawler ORDER BY cnt DESC LIMIT 8"""
                    ).fetchall():
                        w, l = _safe_int(row["wins"]), _safe_int(row["losses"])
                        top_brawlers.append({
                            "brawler": row["brawler"],
                            "games": _safe_int(row["cnt"]),
                            "winrate": round(w * 100.0 / (w + l), 1) if (w + l) > 0 else 0.0,
                        })

                for row in sconn.execute(
                    f"""SELECT mode, COUNT(*) AS cnt,
                               SUM(CASE WHEN ({OUTCOME_SQL}) = 'victory' THEN 1 ELSE 0 END) AS wins,
                               SUM(CASE WHEN ({OUTCOME_SQL}) = 'defeat' THEN 1 ELSE 0 END) AS losses
                        FROM battles
                        WHERE TRIM(COALESCE(mode, '')) != ''
                          AND datetime(battle_time) >= datetime('now', '-14 days')
                        GROUP BY mode ORDER BY cnt DESC LIMIT 6"""
                ).fetchall():
                    w, l = _safe_int(row["wins"]), _safe_int(row["losses"])
                    top_modes.append({
                        "mode": row["mode"],
                        "games": _safe_int(row["cnt"]),
                        "winrate": round(w * 100.0 / (w + l), 1) if (w + l) > 0 else 0.0,
                    })
        finally:
            sconn.close()

    # ── league.db ──
    lconn = _open_ro(LEAGUE_DB)
    if lconn:
        try:
            if _table_exists(lconn, "leagues"):
                lcols = _table_cols(lconn, "leagues")
                hid = "COALESCE(hidden, 0) = 0" if "hidden" in lcols else "1=1"
                kpi["leagues_total"] = _safe_int(
                    lconn.execute(f"SELECT COUNT(*) FROM leagues WHERE {hid}").fetchone()[0]
                )
                if "is_verified" in lcols:
                    kpi["leagues_verified"] = _safe_int(
                        lconn.execute(f"SELECT COUNT(*) FROM leagues WHERE {hid} AND is_verified = 1").fetchone()[0]
                    )
            if _table_exists(lconn, "scrims"):
                kpi["scrims_active"] = _safe_int(
                    lconn.execute(
                        "SELECT COUNT(*) FROM scrims WHERE status IN ('searching', 'invited', 'scheduled', 'awaiting_scores')"
                    ).fetchone()[0]
                )
            if _table_exists(lconn, "lft_searches"):
                kpi["lft_active"] = _safe_int(
                    lconn.execute(
                        "SELECT COUNT(*) FROM lft_searches WHERE is_active = 1 AND datetime(expires_at) > datetime('now')"
                    ).fetchone()[0]
                )
            if _table_exists(lconn, "tournaments"):
                kpi["tournaments_active"] = _safe_int(
                    lconn.execute(
                        "SELECT COUNT(*) FROM tournaments WHERE status IN ('registration', 'running')"
                    ).fetchone()[0]
                )
        finally:
            lconn.close()

    # ── old_memb.db ──
    oconn = _open_ro(OLD_MEMB_DB)
    if oconn:
        try:
            if _table_exists(oconn, "old_members"):
                kpi["archived_members"] = _safe_int(
                    oconn.execute("SELECT COUNT(*) FROM old_members").fetchone()[0]
                )
        finally:
            oconn.close()

    recent_events.sort(key=lambda x: x.get("time") or "", reverse=True)

    return {
        "kpi": kpi,
        "daily_battles": [daily_battles[d] for d in days_14],
        "clans": clans_dist,
        "top_brawlers": top_brawlers,
        "top_modes": top_modes,
        "push_summary": push_summary,
        "recent_events": recent_events[:8],
    }


# ─── 2. УЧАСТНИКИ И ТВИНКИ ───────────────────────────────────────────────────

def get_members(q: str = "", clan: str = "", role: str = "", reg: str = "",
                sort: str = "trophies", page: int = 1, per_page: int = 50) -> dict:
    vconn = _open_ro(VIGARIK_DB)
    if not vconn:
        return {"items": [], "total": 0, "page": 1, "pages": 1, "twinks": []}

    try:
        mcols = _table_cols(vconn, "members")
        hidden_sql = "COALESCE(hidden, 0) = 0" if "hidden" in mcols else "1=1"
        rows = [dict(r) for r in vconn.execute(f"SELECT * FROM members WHERE {hidden_sql}").fetchall()]

        goals_map: dict[int, str] = {}
        if _table_exists(vconn, "push_goals"):
            for g in vconn.execute("SELECT user_id, goal FROM push_goals").fetchall():
                goals_map[_safe_int(g["user_id"])] = g["goal"]

        twinks = []
        if _table_exists(vconn, "member_twinks"):
            for t in vconn.execute(
                "SELECT t.*, m.username AS owner_username, m.game_nick AS owner_nick "
                "FROM member_twinks t LEFT JOIN members m ON m.user_id = t.owner_user_id "
                "ORDER BY t.trophies DESC"
            ).fetchall():
                twinks.append(dict(t))
    finally:
        vconn.close()

    # Подтягиваем 7-дневную статистику боёв из player_stats.db
    stats_7d: dict[str, dict] = {}
    sconn = _open_ro(STATS_DB)
    if sconn:
        try:
            if _table_exists(sconn, "battles"):
                for r in sconn.execute(
                    f"""SELECT player_tag, COUNT(*) AS cnt,
                               SUM(CASE WHEN ({OUTCOME_SQL}) = 'victory' THEN 1 ELSE 0 END) AS wins,
                               SUM(CASE WHEN ({OUTCOME_SQL}) = 'defeat' THEN 1 ELSE 0 END) AS losses,
                               COALESCE(SUM(trophy_change), 0) AS tr_delta
                        FROM battles
                        WHERE datetime(battle_time) >= datetime('now', '-7 days')
                        GROUP BY player_tag"""
                ).fetchall():
                    w, l = _safe_int(r["wins"]), _safe_int(r["losses"])
                    stats_7d[_norm_tag(r["player_tag"])] = {
                        "battles_7d": _safe_int(r["cnt"]),
                        "winrate_7d": round(w * 100.0 / (w + l), 1) if (w + l) > 0 else 0.0,
                        "trophy_delta_7d": _safe_int(r["tr_delta"]),
                    }
        finally:
            sconn.close()

    q_low = q.strip().lower()
    filtered = []
    for r in rows:
        uid = _safe_int(r.get("user_id"))
        m_clan = (r.get("clan") or "").strip()
        m_role = (r.get("role") or "member").strip()
        m_reg = _safe_int(r.get("registered")) == 1

        if clan == "none" and m_clan:
            continue
        elif clan and clan != "none" and m_clan != clan:
            continue
        if role and m_role != role:
            continue
        if reg == "1" and not m_reg:
            continue
        if reg == "0" and m_reg:
            continue

        if q_low:
            hay = " ".join(str(r.get(k) or "") for k in ("user_id", "username", "first_name", "game_nick", "player_tag")).lower()
            if q_low not in hay:
                continue

        st = stats_7d.get(_norm_tag(r.get("player_tag")), {"battles_7d": 0, "winrate_7d": 0.0, "trophy_delta_7d": 0})
        filtered.append({
            "user_id": uid,
            "username": r.get("username") or "",
            "first_name": r.get("first_name") or "",
            "game_nick": r.get("game_nick") or "",
            "player_tag": r.get("player_tag") or "",
            "clan": m_clan,
            "clan_label": CLAN_LABELS.get(m_clan, "—"),
            "role": m_role,
            "role_label": ROLE_LABELS.get(m_role, m_role),
            "trophies": _safe_int(r.get("trophies")),
            "ranked_elo": _safe_int(r.get("ranked_elo")),
            "ranked_rank_name": r.get("ranked_rank_name") or "",
            "ranked_season_max_rank": r.get("ranked_season_max_rank") or "",
            "registered": m_reg,
            "push_goal": goals_map.get(uid) or "",
            "joined_at": r.get("joined_at") or "",
            "updated_at": r.get("updated_at") or "",
            **st,
        })

    sort_keys = {
        "trophies": lambda x: (x["trophies"], x["ranked_elo"]),
        "elo": lambda x: (x["ranked_elo"], x["trophies"]),
        "battles": lambda x: (x["battles_7d"], x["trophies"]),
        "joined": lambda x: x["joined_at"],
        "nick": lambda x: (x["game_nick"] or x["username"] or "").lower(),
    }
    reverse = sort != "nick"
    filtered.sort(key=sort_keys.get(sort, sort_keys["trophies"]), reverse=reverse)

    total = len(filtered)
    per_page = max(10, min(int(per_page or 50), 200))
    pages = max(1, (total + per_page - 1) // per_page)
    page = max(1, min(int(page or 1), pages))
    start = (page - 1) * per_page

    archived = []
    oconn = _open_ro(OLD_MEMB_DB)
    if oconn:
        try:
            if _table_exists(oconn, "old_members"):
                for r in oconn.execute("SELECT * FROM old_members ORDER BY left_at DESC LIMIT 120").fetchall():
                    d = dict(r)
                    d["clan_label"] = CLAN_LABELS.get(d.get("clan") or "", "—")
                    d["role_label"] = ROLE_LABELS.get(d.get("role") or "member", d.get("role") or "—")
                    d["reason_label"] = LEFT_REASON_RU.get(d.get("left_reason") or "", d.get("left_reason") or "—")
                    archived.append(d)
        finally:
            oconn.close()

    return {
        "items": filtered[start:start + per_page],
        "total": total,
        "page": page,
        "pages": pages,
        "twinks": twinks,
        "archived": archived,
    }


def get_member_detail(user_id: int) -> dict | None:
    vconn = _open_ro(VIGARIK_DB)
    if not vconn:
        return None
    try:
        row = vconn.execute("SELECT * FROM members WHERE user_id = ?", (user_id,)).fetchone()
        if not row:
            return None
        member = dict(row)
        twinks = []
        if _table_exists(vconn, "member_twinks"):
            twinks = [
                dict(t) for t in vconn.execute(
                    "SELECT * FROM member_twinks WHERE owner_user_id = ? ORDER BY trophies DESC",
                    (user_id,),
                ).fetchall()
            ]
        push_goal = None
        if _table_exists(vconn, "push_goals"):
            pg = vconn.execute("SELECT * FROM push_goals WHERE user_id = ?", (user_id,)).fetchone()
            if pg:
                push_goal = dict(pg)
    finally:
        vconn.close()

    norm = _norm_tag(member.get("player_tag"))
    windows = {}
    recent_battles = []
    top_brawlers = []
    daily_trend = []

    sconn = _open_ro(STATS_DB)
    if sconn and norm:
        try:
            if _table_exists(sconn, "battles"):
                bcols = _table_cols(sconn, "battles")
                has_brawler = "brawler" in bcols
                has_star = "star_player" in bcols
                for label, clause in (
                    ("24h", "datetime(battle_time) >= datetime('now', '-1 day')"),
                    ("7d", "datetime(battle_time) >= datetime('now', '-7 days')"),
                    ("30d", "datetime(battle_time) >= datetime('now', '-30 days')"),
                    ("all", "1=1"),
                ):
                    st = sconn.execute(
                        f"""SELECT COUNT(*) AS cnt,
                                   SUM(CASE WHEN ({OUTCOME_SQL}) = 'victory' THEN 1 ELSE 0 END) AS wins,
                                   SUM(CASE WHEN ({OUTCOME_SQL}) = 'defeat' THEN 1 ELSE 0 END) AS losses,
                                   COALESCE(SUM(trophy_change), 0) AS tr,
                                   COALESCE(SUM(ranked_elo_change), 0) AS elo,
                                   {'COALESCE(SUM(star_player), 0)' if has_star else '0'} AS stars
                            FROM battles WHERE player_tag = ? AND {clause}""",
                        (norm,),
                    ).fetchone()
                    w, l = _safe_int(st["wins"]), _safe_int(st["losses"])
                    windows[label] = {
                        "battles": _safe_int(st["cnt"]),
                        "wins": w,
                        "losses": l,
                        "winrate": round(w * 100.0 / (w + l), 1) if (w + l) > 0 else 0.0,
                        "trophy_delta": _safe_int(st["tr"]),
                        "elo_delta": _safe_int(st["elo"]),
                        "stars": _safe_int(st["stars"]),
                    }

                brawler_col = "brawler" if has_brawler else "'' AS brawler"
                star_col = "star_player" if has_star else "0 AS star_player"
                recent_battles = [
                    dict(b) for b in sconn.execute(
                        f"SELECT battle_time, mode, map, battle_type, result, rank, trophy_change, "
                        f"ranked_elo_change, {brawler_col}, {star_col} "
                        f"FROM battles WHERE player_tag = ? ORDER BY battle_time DESC LIMIT 25",
                        (norm,),
                    ).fetchall()
                ]

                if has_brawler:
                    for b in sconn.execute(
                        f"""SELECT brawler, COUNT(*) AS cnt,
                                   SUM(CASE WHEN ({OUTCOME_SQL}) = 'victory' THEN 1 ELSE 0 END) AS wins,
                                   SUM(CASE WHEN ({OUTCOME_SQL}) = 'defeat' THEN 1 ELSE 0 END) AS losses
                            FROM battles WHERE player_tag = ? AND TRIM(COALESCE(brawler, '')) != ''
                            GROUP BY brawler ORDER BY cnt DESC LIMIT 6""",
                        (norm,),
                    ).fetchall():
                        w, l = _safe_int(b["wins"]), _safe_int(b["losses"])
                        top_brawlers.append({
                            "brawler": b["brawler"],
                            "games": _safe_int(b["cnt"]),
                            "winrate": round(w * 100.0 / (w + l), 1) if (w + l) > 0 else 0.0,
                        })

                for d in sconn.execute(
                    """SELECT substr(battle_time, 1, 10) AS day, COUNT(*) AS cnt,
                              COALESCE(SUM(trophy_change), 0) AS tr
                       FROM battles WHERE player_tag = ?
                         AND datetime(battle_time) >= datetime('now', '-14 days')
                       GROUP BY day ORDER BY day""",
                    (norm,),
                ).fetchall():
                    daily_trend.append({
                        "date": d["day"],
                        "battles": _safe_int(d["cnt"]),
                        "trophies": _safe_int(d["tr"]),
                    })
        finally:
            sconn.close()

    # Участие в составе и LFT
    league_info = None
    lconn = _open_ro(LEAGUE_DB)
    if lconn:
        try:
            if _table_exists(lconn, "league_members"):
                row = lconn.execute(
                    "SELECT l.id, l.name, l.tag, l.mmr, l.is_verified, m.role, m.slot_index "
                    "FROM league_members m JOIN leagues l ON l.id = m.league_id "
                    "WHERE m.user_id = ? LIMIT 1",
                    (user_id,),
                ).fetchone()
                if row:
                    league_info = dict(row)
        finally:
            lconn.close()

    # Актив в чате из chat_history.db
    chat_activity = {"messages_total": 0, "messages_7d": 0, "last_message_at": ""}
    cconn = _open_ro(CHAT_HISTORY_DB)
    if cconn:
        try:
            if _table_exists(cconn, "chat_messages"):
                uname = (member.get("username") or "").strip().lower()
                r_all = cconn.execute(
                    "SELECT COUNT(*) AS cnt, MAX(created_at) AS last_at FROM chat_messages "
                    "WHERE (user_id = ? AND direction = 'in') "
                    "   OR (user_id < 0 AND direction = 'in' AND LOWER(COALESCE(username,'')) = ? AND ? != '')",
                    (user_id, uname, uname),
                ).fetchone()
                r_7d = cconn.execute(
                    "SELECT COUNT(*) AS cnt FROM chat_messages "
                    "WHERE ((user_id = ? AND direction = 'in') "
                    "   OR (user_id < 0 AND direction = 'in' AND LOWER(COALESCE(username,'')) = ? AND ? != '')) "
                    "  AND datetime(created_at) >= datetime('now', '-7 days')",
                    (user_id, uname, uname),
                ).fetchone()
                chat_activity = {
                    "messages_total": _safe_int(r_all["cnt"]) if r_all else 0,
                    "messages_7d": _safe_int(r_7d["cnt"]) if r_7d else 0,
                    "last_message_at": (r_all["last_at"] or "") if r_all else "",
                }
        finally:
            cconn.close()

    # Прогресс сезонного пуша игрока (что пушит и сколько осталось)
    push_progress = None
    m_clan = (member.get("clan") or "").strip()
    if m_clan in ("squad", "academy"):
        try:
            po = get_push_overview()
            clan_po = (po.get("clans") or {}).get(m_clan)
            if clan_po:
                pl = next((x for x in clan_po.get("players", []) if int(x["user_id"]) == int(user_id)), None)
                if pl:
                    push_progress = {
                        **pl,
                        "norms": clan_po.get("norms") or {},
                        "top_trophies": clan_po.get("top_trophies") or 0,
                        "started_at": clan_po.get("started_at") or "",
                    }
        except Exception:
            pass

    # Неактив в игре
    last_battle_at = recent_battles[0]["battle_time"] if recent_battles else ""
    inactive_label = "Нет боёв"
    if last_battle_at:
        try:
            dt = datetime.strptime(last_battle_at[:19], "%Y-%m-%d %H:%M:%S")
            diff_h = max(0.0, (datetime.utcnow() - dt).total_seconds() / 3600.0)
            if diff_h >= 24:
                inactive_label = f"{int(diff_h // 24)} дн. назад"
            elif diff_h >= 1:
                inactive_label = f"{int(diff_h)} ч. назад"
            else:
                inactive_label = "< 1 ч. назад"
        except Exception:
            pass

    return {
        "member": member,
        "clan_label": CLAN_LABELS.get(member.get("clan") or "", "—"),
        "role_label": ROLE_LABELS.get(member.get("role") or "member", member.get("role") or "member"),
        "twinks": twinks,
        "push_goal": push_goal,
        "push_progress": push_progress,
        "windows": windows,
        "recent_battles": recent_battles,
        "top_brawlers": top_brawlers,
        "daily_trend": daily_trend,
        "league": league_info,
        "chat_activity": chat_activity,
        "last_battle_at": last_battle_at,
        "inactive_label": inactive_label,
    }


async def fetch_bs_live_profile(player_tag: str) -> dict | None:
    """Live-профиль Brawl Stars API (с кэшем 5 мин): аватарка, победы 3v3/Solo/Duo и иконки бравлеров."""
    nt = _norm_tag(player_tag)
    if not nt:
        return None
    now = time.time()
    cached = _bs_profile_cache.get(nt)
    if cached and cached[1] > now:
        return cached[0]

    token = get_secret("BRAWL_API_TOKEN", "").strip()
    if not token:
        return None

    url = f"https://api.brawlstars.com/v1/players/%23{nt}"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.get(url, headers={"Authorization": f"Bearer {token}"}) as resp:
                if resp.status != 200:
                    return None
                raw = await resp.json()
    except Exception:
        return None

    icon_id = (raw.get("icon") or {}).get("id")
    brawlers_raw = raw.get("brawlers") or []
    brawlers_by_name = {}
    top_bs = []
    for b in sorted(brawlers_raw, key=lambda x: int(x.get("trophies") or 0), reverse=True):
        bid = int(b.get("id") or 0)
        bname = str(b.get("name") or "")
        entry = {
            "id": bid,
            "name": bname,
            "trophies": int(b.get("trophies") or 0),
            "highest_trophies": int(b.get("highestTrophies") or 0),
            "power": int(b.get("power") or 0),
            "rank": int(b.get("rank") or 0),
            "icon_url": f"https://cdn.brawlify.com/brawlers/borderless/{bid}.png" if bid else "",
        }
        brawlers_by_name[bname.upper()] = entry
        if len(top_bs) < 8:
            top_bs.append(entry)

    club = raw.get("club") or {}
    parsed = {
        "name": raw.get("name") or "",
        "tag": raw.get("tag") or f"#{nt}",
        "icon_id": icon_id,
        "icon_url": f"https://cdn.brawlify.com/profile-icons/regular/{icon_id}.png" if icon_id else "",
        "trophies": int(raw.get("trophies") or 0),
        "highest_trophies": int(raw.get("highestTrophies") or 0),
        "exp_level": int(raw.get("expLevel") or 0),
        "trio_victories": int(raw.get("3vs3Victories") or 0),
        "solo_victories": int(raw.get("soloVictories") or 0),
        "duo_victories": int(raw.get("duoVictories") or 0),
        "brawlers_count": len(brawlers_raw),
        "club_name": club.get("name") or "",
        "club_tag": club.get("tag") or "",
        "top_brawlers_bs": top_bs,
        "brawlers_by_name": brawlers_by_name,
    }
    if len(_bs_profile_cache) > 200:
        _bs_profile_cache.clear()
    _bs_profile_cache[nt] = (parsed, now + _BS_CACHE_TTL)
    return parsed


async def get_member_full_profile(user_id: int) -> dict | None:
    """Полный профиль игрока: БД + live Brawl Stars API + иконка любимого бравлера."""
    base = get_member_detail(user_id)
    if not base:
        return None
    bs = await fetch_bs_live_profile(base["member"].get("player_tag") or "")
    favorite = None
    if bs:
        bmap = bs.get("brawlers_by_name") or {}
        # Обогащаем top_brawlers (из истории боёв) реальными иконками бойцов
        for tb in base.get("top_brawlers") or []:
            matched = bmap.get(str(tb.get("brawler") or "").upper())
            tb["icon_url"] = matched["icon_url"] if matched else ""
            tb["trophies"] = matched["trophies"] if matched else 0
            tb["power"] = matched["power"] if matched else 0
        if base.get("top_brawlers"):
            top_played = base["top_brawlers"][0]
            matched = bmap.get(str(top_played.get("brawler") or "").upper())
            favorite = {
                "name": top_played["brawler"],
                "games": top_played["games"],
                "winrate": top_played["winrate"],
                "icon_url": matched["icon_url"] if matched else "",
                "trophies": matched["trophies"] if matched else 0,
                "highest_trophies": matched["highest_trophies"] if matched else 0,
                "power": matched["power"] if matched else 0,
                "rank": matched["rank"] if matched else 0,
            }
        elif bs.get("top_brawlers_bs"):
            b0 = bs["top_brawlers_bs"][0]
            favorite = {
                "name": b0["name"],
                "games": 0,
                "winrate": 0.0,
                "icon_url": b0["icon_url"],
                "trophies": b0["trophies"],
                "highest_trophies": b0["highest_trophies"],
                "power": b0["power"],
                "rank": b0["rank"],
            }
        # Не гоним лишний огромный словарь на фронт
        bs_clean = {k: v for k, v in bs.items() if k != "brawlers_by_name"}
    else:
        bs_clean = None

    base["bs_profile"] = bs_clean
    base["favorite_brawler"] = favorite
    return base


# ─── 3. БОИ И МЕТА ───────────────────────────────────────────────────────────

def get_battles_and_meta(q: str = "", mode: str = "", btype: str = "", result: str = "",
                         star_only: bool = False, days: int = 7, page: int = 1, per_page: int = 50,
                         clan: str = "") -> dict:
    # Карта тег -> ник/клан/кубки из vigarik.db (только не скрытые)
    tag_map: dict[str, dict] = {}
    clan_members_tags: list[dict] = []
    vconn = _open_ro(VIGARIK_DB)
    if vconn:
        try:
            mcols = _table_cols(vconn, "members")
            hidden_sql = "COALESCE(hidden, 0) = 0" if "hidden" in mcols else "1=1"
            for r in vconn.execute(
                f"SELECT user_id, game_nick, username, player_tag, clan, trophies, registered "
                f"FROM members WHERE {hidden_sql}"
            ).fetchall():
                nt = _norm_tag(r["player_tag"])
                if not nt:
                    continue
                info = {
                    "user_id": r["user_id"],
                    "nick": r["game_nick"] or r["username"] or f"#{nt}",
                    "clan": (r["clan"] or "").strip(),
                    "clan_label": CLAN_LABELS.get((r["clan"] or "").strip(), "—"),
                    "trophies": _safe_int(r["trophies"]),
                    "registered": _safe_int(r["registered"]) == 1,
                    "tag": nt,
                }
                tag_map[nt] = info
                if info["registered"] and info["clan"] in ("squad", "academy", "events"):
                    if not clan or info["clan"] == clan:
                        clan_members_tags.append(info)
        finally:
            vconn.close()

    sconn = _open_ro(STATS_DB)
    if not sconn or not _table_exists(sconn, "battles"):
        if sconn:
            sconn.close()
        return {
            "items": [], "total": 0, "page": 1, "pages": 1,
            "modes": [], "leaderboard": [], "brawlers": [],
            "top_active": [], "top_inactive": [],
        }

    try:
        bcols = _table_cols(sconn, "battles")
        has_brawler = "brawler" in bcols
        has_star = "star_player" in bcols
        days = max(1, min(int(days or 7), 90))

        where = [f"datetime(battle_time) >= datetime('now', '-{days} days')"]
        params: list[Any] = []
        if mode:
            where.append("mode = ?")
            params.append(mode)
        if btype:
            where.append("LOWER(COALESCE(battle_type, '')) = ?")
            params.append(btype.lower())
        if result in ("victory", "defeat", "draw"):
            where.append(f"({OUTCOME_SQL}) = ?")
            params.append(result)
        if star_only and has_star:
            where.append("star_player = 1")
        if clan:
            clan_tags = [t for t, info in tag_map.items() if info["clan"] == clan]
            if clan_tags:
                ph = ",".join("?" for _ in clan_tags)
                where.append(f"player_tag IN ({ph})")
                params.extend(clan_tags)
            else:
                where.append("1=0")
        if q.strip():
            ql = q.strip().lower()
            matching_tags = [t for t, info in tag_map.items() if ql in (info["nick"] or "").lower() or ql in t.lower()]
            if matching_tags:
                ph = ",".join("?" for _ in matching_tags)
                where.append(f"(player_tag IN ({ph}) OR LOWER(COALESCE(map,'')) LIKE ? OR LOWER(COALESCE(brawler,'')) LIKE ?)")
                params.extend(matching_tags)
                params.extend([f"%{ql}%", f"%{ql}%"])
            else:
                where.append("(LOWER(player_tag) LIKE ? OR LOWER(COALESCE(map,'')) LIKE ? OR LOWER(COALESCE(brawler,'')) LIKE ?)")
                params.extend([f"%{ql}%", f"%{ql}%", f"%{ql}%"])

        where_sql = " AND ".join(where)
        total = _safe_int(sconn.execute(f"SELECT COUNT(*) FROM battles WHERE {where_sql}", params).fetchone()[0])
        per_page = max(10, min(int(per_page or 50), 100))
        pages = max(1, (total + per_page - 1) // per_page)
        page = max(1, min(int(page or 1), pages))
        offset = (page - 1) * per_page

        brawler_col = "brawler" if has_brawler else "'' AS brawler"
        star_col = "star_player" if has_star else "0 AS star_player"
        rows = sconn.execute(
            f"""SELECT id, player_tag, battle_time, mode, map, battle_type, result, rank,
                       trophy_change, ranked_elo_change,
                       {brawler_col},
                       {star_col},
                       ({OUTCOME_SQL}) AS outcome
                FROM battles WHERE {where_sql}
                ORDER BY battle_time DESC LIMIT ? OFFSET ?""",
            (*params, per_page, offset),
        ).fetchall()

        items = []
        for r in rows:
            nt = _norm_tag(r["player_tag"])
            info = tag_map.get(nt, {"user_id": None, "nick": f"#{nt}", "clan": ""})
            items.append({
                "id": r["id"],
                "player_tag": f"#{nt}",
                "user_id": info["user_id"],
                "nick": info["nick"],
                "clan": info["clan"],
                "battle_time": r["battle_time"],
                "mode": r["mode"] or "—",
                "map": r["map"] or "—",
                "battle_type": r["battle_type"] or "",
                "outcome": r["outcome"],
                "rank": r["rank"],
                "trophy_change": _safe_int(r["trophy_change"]),
                "ranked_elo_change": _safe_int(r["ranked_elo_change"]),
                "brawler": r["brawler"] or "",
                "star_player": bool(r["star_player"]),
            })

        modes = [
            r["mode"] for r in sconn.execute(
                "SELECT DISTINCT mode FROM battles WHERE TRIM(COALESCE(mode,'')) != '' ORDER BY mode"
            ).fetchall()
        ]

        # Лидерборд за окно
        lb_rows = sconn.execute(
            f"""SELECT player_tag, COUNT(*) AS games,
                       SUM(CASE WHEN ({OUTCOME_SQL}) = 'victory' THEN 1 ELSE 0 END) AS wins,
                       SUM(CASE WHEN ({OUTCOME_SQL}) = 'defeat' THEN 1 ELSE 0 END) AS losses,
                       COALESCE(SUM(trophy_change), 0) AS tr_delta,
                       COALESCE(SUM(ranked_elo_change), 0) AS elo_delta,
                       {'COALESCE(SUM(star_player), 0)' if has_star else '0'} AS stars
                FROM battles
                WHERE datetime(battle_time) >= datetime('now', '-{days} days')
                GROUP BY player_tag HAVING games >= 3
                ORDER BY tr_delta DESC, games DESC LIMIT 15"""
        ).fetchall()
        leaderboard = []
        for r in lb_rows:
            nt = _norm_tag(r["player_tag"])
            info = tag_map.get(nt, {"user_id": None, "nick": f"#{nt}", "clan": ""})
            w, l = _safe_int(r["wins"]), _safe_int(r["losses"])
            leaderboard.append({
                "user_id": info["user_id"],
                "nick": info["nick"],
                "clan": info["clan"],
                "games": _safe_int(r["games"]),
                "winrate": round(w * 100.0 / (w + l), 1) if (w + l) > 0 else 0.0,
                "trophy_delta": _safe_int(r["tr_delta"]),
                "elo_delta": _safe_int(r["elo_delta"]),
                "stars": _safe_int(r["stars"]),
            })

        brawlers = []
        if has_brawler:
            for r in sconn.execute(
                f"""SELECT brawler, COUNT(*) AS games,
                           SUM(CASE WHEN ({OUTCOME_SQL}) = 'victory' THEN 1 ELSE 0 END) AS wins,
                           SUM(CASE WHEN ({OUTCOME_SQL}) = 'defeat' THEN 1 ELSE 0 END) AS losses,
                           {'COALESCE(SUM(star_player), 0)' if has_star else '0'} AS stars
                    FROM battles
                    WHERE TRIM(COALESCE(brawler,'')) != ''
                      AND datetime(battle_time) >= datetime('now', '-{days} days')
                    GROUP BY brawler ORDER BY games DESC LIMIT 12"""
            ).fetchall():
                w, l = _safe_int(r["wins"]), _safe_int(r["losses"])
                brawlers.append({
                    "brawler": r["brawler"],
                    "games": _safe_int(r["games"]),
                    "winrate": round(w * 100.0 / (w + l), 1) if (w + l) > 0 else 0.0,
                    "stars": _safe_int(r["stars"]),
                })

        # ── Топ по активу и топ по неактиву в игре ──
        win_by_tag: dict[str, dict] = {}
        for r in sconn.execute(
            f"""SELECT player_tag, COUNT(*) AS games,
                       SUM(CASE WHEN ({OUTCOME_SQL}) = 'victory' THEN 1 ELSE 0 END) AS wins,
                       SUM(CASE WHEN ({OUTCOME_SQL}) = 'defeat' THEN 1 ELSE 0 END) AS losses,
                       COALESCE(SUM(trophy_change), 0) AS tr_delta,
                       MAX(battle_time) AS last_win_battle
                FROM battles
                WHERE datetime(battle_time) >= datetime('now', '-{days} days')
                GROUP BY player_tag"""
        ).fetchall():
            nt = _norm_tag(r["player_tag"])
            w, l = _safe_int(r["wins"]), _safe_int(r["losses"])
            win_by_tag[nt] = {
                "games": _safe_int(r["games"]),
                "winrate": round(w * 100.0 / (w + l), 1) if (w + l) > 0 else 0.0,
                "trophy_delta": _safe_int(r["tr_delta"]),
                "last_battle": r["last_win_battle"] or "",
            }

        last_all_by_tag: dict[str, str] = {}
        for r in sconn.execute(
            "SELECT player_tag, MAX(battle_time) AS last_time FROM battles GROUP BY player_tag"
        ).fetchall():
            last_all_by_tag[_norm_tag(r["player_tag"])] = r["last_time"] or ""

        now_utc = datetime.utcnow()
        activity_rows = []
        for info in clan_members_tags:
            nt = info["tag"]
            wst = win_by_tag.get(nt, {"games": 0, "winrate": 0.0, "trophy_delta": 0, "last_battle": ""})
            last_t = last_all_by_tag.get(nt) or wst["last_battle"] or ""
            inactive_hours = None
            inactive_days = None
            inactive_label = "Нет боёв"
            if last_t:
                try:
                    dt = datetime.strptime(last_t[:19], "%Y-%m-%d %H:%M:%S")
                    diff_h = max(0.0, (now_utc - dt).total_seconds() / 3600.0)
                    inactive_hours = round(diff_h, 1)
                    inactive_days = int(diff_h // 24)
                    if inactive_days >= 1:
                        inactive_label = f"{inactive_days} дн."
                    elif diff_h >= 1:
                        inactive_label = f"{int(diff_h)} ч."
                    else:
                        inactive_label = "< 1 ч."
                except Exception:
                    pass
            activity_rows.append({
                "user_id": info["user_id"],
                "nick": info["nick"],
                "clan": info["clan"],
                "clan_label": info["clan_label"],
                "trophies": info["trophies"],
                "games": wst["games"],
                "winrate": wst["winrate"],
                "trophy_delta": wst["trophy_delta"],
                "last_battle": last_t,
                "inactive_hours": inactive_hours,
                "inactive_days": inactive_days,
                "inactive_label": inactive_label,
            })

        top_active = sorted(
            [r for r in activity_rows if r["games"] > 0],
            key=lambda x: (x["games"], x["trophy_delta"]),
            reverse=True,
        )[:15]

        # Неактив: сначала те, у кого вообще нет боёв, затем у кого больше часов без игры.
        # Показываем минимум 15 человек, но если неактивных >= 2 дней больше 15 — показываем всех их.
        sorted_inactive = sorted(
            activity_rows,
            key=lambda x: (
                0 if x["inactive_hours"] is None else 1,
                -(x["inactive_hours"] or 0.0),
                x["games"],
            ),
        )
        inactive_2plus_count = sum(
            1 for x in sorted_inactive
            if x["inactive_days"] is None or x["inactive_days"] >= 2
        )
        top_inactive = sorted_inactive[:max(15, inactive_2plus_count)]
    finally:
        sconn.close()

    return {
        "items": items,
        "total": total,
        "page": page,
        "pages": pages,
        "modes": modes,
        "leaderboard": leaderboard,
        "brawlers": brawlers,
        "top_active": top_active,
        "top_inactive": top_inactive,
    }


# ─── 4. СЕЗОННЫЙ ПУШ ─────────────────────────────────────────────────────────

def get_push_overview() -> dict:
    from push_system.control import get_norms, season_start_trophies

    vconn = _open_ro(VIGARIK_DB)
    if not vconn:
        return {"clans": {}}

    try:
        mcols = _table_cols(vconn, "members")
        hidden_sql = "COALESCE(hidden, 0) = 0" if "hidden" in mcols else "1=1"
        members = [dict(r) for r in vconn.execute(f"SELECT * FROM members WHERE registered = 1 AND {hidden_sql}").fetchall()]
        goals = {}
        if _table_exists(vconn, "push_goals"):
            for g in vconn.execute("SELECT * FROM push_goals").fetchall():
                goals[_safe_int(g["user_id"])] = dict(g)
        settings = {}
        if _table_exists(vconn, "system_settings"):
            for s in vconn.execute("SELECT key, value FROM system_settings").fetchall():
                settings[s["key"]] = s["value"]
    finally:
        vconn.close()

    result = {}
    for clan in ("squad", "academy"):
        clan_members = [m for m in members if (m.get("clan") or "") == clan]
        top_trophies = max((_safe_int(m.get("trophies")) for m in clan_members), default=0)
        top_nick = next((m.get("game_nick") or m.get("username") for m in clan_members if _safe_int(m.get("trophies")) == top_trophies), "—")
        norms = get_norms(clan)
        mins = {k: int(top_trophies / float(v[0])) if top_trophies > 0 else 0 for k, v in norms.items()}

        snap_key = "push_season_start" if clan == "squad" else "push_season_start_academy"
        snapshot = {}
        if settings.get(snap_key):
            try:
                snapshot = json.loads(settings[snap_key])
            except Exception:
                snapshot = {}

        rows = []
        for m in sorted(clan_members, key=lambda x: _safe_int(x.get("trophies")), reverse=True):
            uid = _safe_int(m.get("user_id"))
            g = goals.get(uid)
            goal = g["goal"] if g else ""
            trophies = _safe_int(m.get("trophies"))
            start = season_start_trophies(snapshot, uid)
            target = mins.get("trophies_main", 0) if goal == "trophies" else (mins.get("league_main", 0) if goal == "league" else mins.get("trophies_main", 0))
            progress = min(100, round(trophies * 100.0 / target, 1)) if target > 0 else 0.0
            rows.append({
                "user_id": uid,
                "nick": m.get("game_nick") or m.get("username") or str(uid),
                "username": m.get("username") or "",
                "trophies": trophies,
                "start_trophies": start,
                "delta": (trophies - start) if start is not None else None,
                "goal": goal,
                "chosen_at": g.get("chosen_at") if g else "",
                "target": target,
                "left": max(0, target - trophies),
                "progress": progress,
                "ranked_max": m.get("ranked_season_max_rank") or m.get("ranked_rank_name") or "",
            })

        result[clan] = {
            "label": CLAN_LABELS.get(clan, clan),
            "top_nick": top_nick,
            "top_trophies": top_trophies,
            "started_at": snapshot.get("started_at") or "",
            "norms": {k: {"coef": float(v[0]), "league": v[1], "min_trophies": mins[k]} for k, v in norms.items()},
            "players": rows,
        }
    return {"clans": result}


# ─── 5. ЛИГА, СОСТАВЫ, СКРИМЫ, LFT ───────────────────────────────────────────

def get_league_overview() -> dict:
    lconn = _open_ro(LEAGUE_DB)
    if not lconn:
        return {"leagues": [], "scrims": [], "lft": [], "departures": []}

    try:
        leagues = []
        if _table_exists(lconn, "leagues"):
            lcols = _table_cols(lconn, "leagues")
            hid = "COALESCE(hidden, 0) = 0" if "hidden" in lcols else "1=1"
            for l in lconn.execute(f"SELECT * FROM leagues WHERE {hid} ORDER BY COALESCE(mmr, 0) DESC, id").fetchall():
                ld = dict(l)
                slots = [
                    dict(m) for m in lconn.execute(
                        "SELECT slot_index, user_id, game_nick, player_tag, username, role "
                        "FROM league_members WHERE league_id = ? ORDER BY slot_index",
                        (ld["id"],),
                    ).fetchall()
                ]
                ld["slots"] = slots
                ld["occupied"] = sum(1 for s in slots if s.get("user_id"))
                leagues.append(ld)

        scrims = []
        if _table_exists(lconn, "scrims"):
            scrims = [
                dict(s) for s in lconn.execute(
                    "SELECT * FROM scrims ORDER BY id DESC LIMIT 60"
                ).fetchall()
            ]

        lft = []
        if _table_exists(lconn, "lft_searches"):
            lft = [
                dict(r) for r in lconn.execute(
                    "SELECT * FROM lft_searches WHERE is_active = 1 AND datetime(expires_at) > datetime('now') "
                    "ORDER BY datetime(updated_at) DESC"
                ).fetchall()
            ]

        departures = []
        if _table_exists(lconn, "composition_departures"):
            departures = [
                dict(d) for d in lconn.execute(
                    "SELECT d.*, l.name AS league_name FROM composition_departures d "
                    "LEFT JOIN leagues l ON l.id = d.league_id ORDER BY d.check_after"
                ).fetchall()
            ]
    finally:
        lconn.close()

    # Обогащаем LFT никами и кубками из vigarik.db
    if lft:
        vconn = _open_ro(VIGARIK_DB)
        if vconn:
            try:
                m_map = {
                    _safe_int(r["user_id"]): dict(r)
                    for r in vconn.execute("SELECT user_id, game_nick, username, player_tag, trophies, clan FROM members").fetchall()
                }
                for item in lft:
                    m = m_map.get(_safe_int(item["user_id"]), {})
                    item["game_nick"] = m.get("game_nick") or m.get("username") or str(item["user_id"])
                    item["player_tag"] = m.get("player_tag") or ""
                    item["trophies"] = _safe_int(m.get("trophies"))
                    item["clan"] = m.get("clan") or ""
            finally:
                vconn.close()

    return {"leagues": leagues, "scrims": scrims, "lft": lft, "departures": departures}


# ─── 6. ТУРНИРЫ ──────────────────────────────────────────────────────────────

def get_tournaments_overview() -> dict:
    lconn = _open_ro(LEAGUE_DB)
    if not lconn or not _table_exists(lconn, "tournaments"):
        if lconn:
            lconn.close()
        return {"tournaments": []}
    try:
        rows = lconn.execute("SELECT * FROM tournaments ORDER BY id DESC LIMIT 50").fetchall()
        items = []
        for t in rows:
            td = dict(t)
            td["teams_count"] = _safe_int(
                lconn.execute("SELECT COUNT(*) FROM tournament_teams WHERE tournament_id = ?", (td["id"],)).fetchone()[0]
            )
            td["matches_total"] = _safe_int(
                lconn.execute("SELECT COUNT(*) FROM tournament_matches WHERE tournament_id = ?", (td["id"],)).fetchone()[0]
            )
            td["matches_done"] = _safe_int(
                lconn.execute("SELECT COUNT(*) FROM tournament_matches WHERE tournament_id = ? AND status = 'done'", (td["id"],)).fetchone()[0]
            )
            items.append(td)
    finally:
        lconn.close()
    return {"tournaments": items}


def get_tournament_detail(tid: int) -> dict | None:
    lconn = _open_ro(LEAGUE_DB)
    if not lconn or not _table_exists(lconn, "tournaments"):
        if lconn:
            lconn.close()
        return None
    try:
        t = lconn.execute("SELECT * FROM tournaments WHERE id = ?", (tid,)).fetchone()
        if not t:
            return None
        teams = [
            dict(r) for r in lconn.execute(
                "SELECT * FROM tournament_teams WHERE tournament_id = ? ORDER BY COALESCE(seed, 999), id", (tid,)
            ).fetchall()
        ]
        team_names = {r["id"]: r["name"] for r in teams}
        matches = []
        for m in lconn.execute(
            "SELECT * FROM tournament_matches WHERE tournament_id = ? ORDER BY bracket, round_no, slot_no", (tid,)
        ).fetchall():
            md = dict(m)
            md["team_a_name"] = team_names.get(md["team_a_id"], "TBD")
            md["team_b_name"] = team_names.get(md["team_b_id"], "TBD")
            md["winner_name"] = team_names.get(md["winner_team_id"], "")
            matches.append(md)
        results = [
            dict(r) for r in lconn.execute(
                "SELECT * FROM tournament_results WHERE tournament_id = ? ORDER BY id DESC LIMIT 30", (tid,)
            ).fetchall()
        ]
    finally:
        lconn.close()
    return {"tournament": dict(t), "teams": teams, "matches": matches, "results": results}


# ─── 7. МОДЕРАЦИЯ (ПРЕДЛОЖКИ, КОНФЛИКТЫ, АДМИН-ЛОГ) ─────────────────────────

def get_moderation_overview(status: str = "") -> dict:
    proposals = []
    conflicts = []
    vconn = _open_ro(VIGARIK_DB)
    if vconn:
        try:
            if _table_exists(vconn, "proposals"):
                if status:
                    rows = vconn.execute(
                        "SELECT p.*, m.game_nick, m.username FROM proposals p "
                        "LEFT JOIN members m ON m.user_id = p.from_id "
                        "WHERE p.status = ? ORDER BY p.id DESC LIMIT 100",
                        (status,),
                    ).fetchall()
                else:
                    rows = vconn.execute(
                        "SELECT p.*, m.game_nick, m.username FROM proposals p "
                        "LEFT JOIN members m ON m.user_id = p.from_id "
                        "ORDER BY p.id DESC LIMIT 100"
                    ).fetchall()
                proposals = [dict(r) for r in rows]

            if _table_exists(vconn, "clan_entry_conflicts"):
                conflicts = [
                    dict(r) for r in vconn.execute(
                        "SELECT c.*, m.game_nick FROM clan_entry_conflicts c "
                        "LEFT JOIN members m ON m.user_id = c.user_id "
                        "ORDER BY c.id DESC LIMIT 80"
                    ).fetchall()
                ]
        finally:
            vconn.close()

    admin_log_tail = []
    alog = LOG_FILES["admin_actions"]
    if alog.is_file():
        try:
            tag_re = re.compile(r"</?(?:b|i|code|pre|u|s|a)(?:\s[^>]*)?>", re.IGNORECASE)
            with alog.open("r", encoding="utf-8", errors="replace") as fh:
                lines = [tag_re.sub("", ln.rstrip("\r\n")) for ln in fh if ln.strip()]
                admin_log_tail = list(reversed(lines[-60:]))
        except Exception:
            pass

    return {"proposals": proposals, "conflicts": conflicts, "admin_log": admin_log_tail}


# ─── 8. ЗДОРОВЬЕ СИСТЕМЫ И БД ────────────────────────────────────────────────

def get_system_health() -> dict:
    dbs = []
    for name, path in (
        ("vigarik.db", VIGARIK_DB),
        ("player_stats.db", STATS_DB),
        ("league/league.db", LEAGUE_DB),
        ("old_memb.db", OLD_MEMB_DB),
        ("chat_history.db", CHAT_HISTORY_DB),
    ):
        exists = path.is_file()
        size = path.stat().st_size if exists else 0
        wal_path = Path(f"{path}-wal")
        wal_size = wal_path.stat().st_size if wal_path.is_file() else 0
        mtime = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S") if exists else "—"
        tables = {}
        if exists:
            conn = _open_ro(path)
            if conn:
                try:
                    for t in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                    ).fetchall():
                        tname = t["name"]
                        tables[tname] = _safe_int(conn.execute(f"SELECT COUNT(*) FROM \"{tname}\"").fetchone()[0])
                finally:
                    conn.close()
        dbs.append({
            "name": name,
            "exists": exists,
            "size_kb": round(size / 1024, 1),
            "wal_kb": round(wal_size / 1024, 1),
            "updated_at": mtime,
            "tables": tables,
        })

    freshness = {"last_battle": "—", "last_member_update": "—"}
    sconn = _open_ro(STATS_DB)
    if sconn and _table_exists(sconn, "battles"):
        try:
            r = sconn.execute("SELECT MAX(battle_time) FROM battles").fetchone()
            if r and r[0]:
                freshness["last_battle"] = r[0]
        finally:
            sconn.close()
    vconn = _open_ro(VIGARIK_DB)
    if vconn and _table_exists(vconn, "members"):
        try:
            r = vconn.execute("SELECT MAX(updated_at) FROM members").fetchone()
            if r and r[0]:
                freshness["last_member_update"] = r[0]
        finally:
            vconn.close()

    return {
        "databases": dbs,
        "freshness": freshness,
        "server_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
