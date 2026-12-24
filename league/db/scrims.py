"""Скримы, скриншоты, отчёты по счёту и расчёт MMR."""
import json

from .base import MMR_NORMAL, MMR_RANDOM, SCRIM_ACTIVE_STATUSES, get_connection


def calc_mmr(scrim_type: str, score_a: int, score_b: int) -> tuple:
    """Возвращает (delta_challenger, delta_opponent) по картам счёта."""
    if scrim_type == "friendly":
        return (0, 0)
    win, loss = MMR_RANDOM if scrim_type == "random" else MMR_NORMAL
    return (
        int(score_a) * win + int(score_b) * loss,
        int(score_b) * win + int(score_a) * loss,
    )


def add_mmr(league_id: int, delta: int) -> int:
    conn = get_connection()
    conn.execute(
        "UPDATE leagues SET mmr = COALESCE(mmr, 0) + ? WHERE id = ?",
        (int(delta), league_id),
    )
    conn.commit()
    row = conn.execute("SELECT mmr FROM leagues WHERE id = ?", (league_id,)).fetchone()
    conn.close()
    return int(row["mmr"]) if row else 0


def create_scrim(scrim_type: str, fmt: str, challenger_league_id: int,
                 challenger_leader_id: int, scheduled_text: str = "",
                 opponent_league_id: int = None, opponent_leader_id: int = None,
                 status: str = "invited", expire_hours: int = 24):
    conn = get_connection()
    challenger = conn.execute(
        "SELECT name, tag FROM leagues WHERE id = ?", (challenger_league_id,)
    ).fetchone()
    opp_name, opp_tag = "", ""
    if opponent_league_id:
        opp = conn.execute(
            "SELECT name, tag FROM leagues WHERE id = ?", (opponent_league_id,)
        ).fetchone()
        if opp:
            opp_name, opp_tag = opp["name"] or "", opp["tag"] or ""
    cur = conn.execute(
        """INSERT INTO scrims (scrim_type, format, challenger_league_id, opponent_league_id,
            challenger_leader_id, opponent_leader_id, challenger_name, challenger_tag,
            opponent_name, opponent_tag, scheduled_text, status, invite_expires_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
            datetime('now', '+' || ? || ' hours'))""",
        (scrim_type, fmt, challenger_league_id, opponent_league_id,
         challenger_leader_id, opponent_leader_id,
         challenger["name"] if challenger else "",
         challenger["tag"] if challenger else "",
         opp_name, opp_tag, scheduled_text or "", status, int(expire_hours)),
    )
    conn.commit()
    scrim_id = cur.lastrowid
    conn.close()
    return scrim_id


def get_scrim(scrim_id: int):
    conn = get_connection()
    row = conn.execute("SELECT * FROM scrims WHERE id = ?", (scrim_id,)).fetchone()
    conn.close()
    return row


def set_scrim_status(scrim_id: int, status: str) -> bool:
    conn = get_connection()
    cur = conn.execute("UPDATE scrims SET status = ? WHERE id = ?", (status, scrim_id))
    conn.commit()
    ok = cur.rowcount > 0
    conn.close()
    return ok


def get_expired_scrims():
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM scrims WHERE status IN ('invited', 'searching') "
        "AND invite_expires_at IS NOT NULL "
        "AND datetime(invite_expires_at) <= datetime('now')"
    ).fetchall()
    conn.close()
    return rows


def get_active_scrims_for_leader(leader_id: int):
    conn = get_connection()
    placeholders = ",".join("?" for _ in SCRIM_ACTIVE_STATUSES)
    rows = conn.execute(
        f"SELECT * FROM scrims WHERE status IN ({placeholders}) "
        f"AND (challenger_leader_id = ? OR opponent_leader_id = ?) "
        f"ORDER BY id DESC",
        (*SCRIM_ACTIVE_STATUSES, leader_id, leader_id),
    ).fetchall()
    conn.close()
    return rows


def claim_random_scrim(scrim_id: int, league_id: int, leader_id: int) -> bool:
    """Атомарно занимает рандомный скрим: кто первый — тот соперник."""
    conn = get_connection()
    league = conn.execute(
        "SELECT name, tag FROM leagues WHERE id = ?", (league_id,)
    ).fetchone()
    if not league:
        conn.close()
        return False
    cur = conn.execute(
        """UPDATE scrims SET opponent_league_id = ?, opponent_leader_id = ?,
            opponent_name = ?, opponent_tag = ?, status = 'scheduled'
        WHERE id = ? AND status = 'searching' AND opponent_league_id IS NULL""",
        (league_id, leader_id, league["name"] or "", league["tag"] or "", scrim_id),
    )
    conn.commit()
    ok = cur.rowcount > 0
    conn.close()
    return ok


def last_random_opponent(league_id: int):
    conn = get_connection()
    row = conn.execute(
        """SELECT challenger_league_id, opponent_league_id FROM scrims
        WHERE scrim_type = 'random' AND status = 'completed'
          AND (challenger_league_id = ? OR opponent_league_id = ?)
        ORDER BY datetime(completed_at) DESC, id DESC LIMIT 1""",
        (league_id, league_id),
    ).fetchone()
    conn.close()
    if not row:
        return None
    if int(row["challenger_league_id"]) == int(league_id):
        return row["opponent_league_id"]
    return row["challenger_league_id"]


def save_score_report(scrim_id: int, side: str, score_a: int, score_b: int) -> None:
    if side == "challenger":
        sql = "UPDATE scrims SET challenger_score_a = ?, challenger_score_b = ? WHERE id = ?"
    else:
        sql = "UPDATE scrims SET opponent_score_a = ?, opponent_score_b = ? WHERE id = ?"
    conn = get_connection()
    conn.execute(sql, (int(score_a), int(score_b), scrim_id))
    conn.commit()
    conn.close()


def _shots_list(raw) -> list:
    try:
        data = json.loads(raw or "[]")
        return data if isinstance(data, list) else []
    except Exception:
        return []


def add_scrim_screenshot(scrim_id: int, side: str, file_id: str) -> int:
    column = "challenger_shots" if side == "challenger" else "opponent_shots"
    conn = get_connection()
    row = conn.execute(
        f"SELECT {column} FROM scrims WHERE id = ?", (scrim_id,)
    ).fetchone()
    shots = _shots_list(row[column] if row else None)
    shots.append(file_id)
    conn.execute(
        f"UPDATE scrims SET {column} = ? WHERE id = ?",
        (json.dumps(shots), scrim_id),
    )
    conn.commit()
    conn.close()
    return len(shots)


def get_scrim_shots_count(scrim_id: int, side: str) -> int:
    column = "challenger_shots" if side == "challenger" else "opponent_shots"
    conn = get_connection()
    row = conn.execute(
        f"SELECT {column} FROM scrims WHERE id = ?", (scrim_id,)
    ).fetchone()
    conn.close()
    return len(_shots_list(row[column] if row else None))


def clear_score_reports(scrim_id: int) -> None:
    conn = get_connection()
    conn.execute(
        """UPDATE scrims SET challenger_score_a = NULL, challenger_score_b = NULL,
            opponent_score_a = NULL, opponent_score_b = NULL,
            challenger_shots = '[]', opponent_shots = '[]', status = 'scheduled'
        WHERE id = ?""",
        (scrim_id,),
    )
    conn.commit()
    conn.close()


def complete_scrim(scrim_id: int):
    conn = get_connection()
    scrim = conn.execute("SELECT * FROM scrims WHERE id = ?", (scrim_id,)).fetchone()
    if (not scrim or scrim["status"] == "completed"
            or scrim["challenger_score_a"] is None or scrim["opponent_score_a"] is None):
        conn.close()
        return None
    score_a = int(scrim["challenger_score_a"])
    score_b = int(scrim["challenger_score_b"])
    delta_a, delta_b = calc_mmr(scrim["scrim_type"], score_a, score_b)
    conn.execute(
        """UPDATE scrims SET status = 'completed', completed_at = CURRENT_TIMESTAMP,
            mmr_challenger = ?, mmr_opponent = ? WHERE id = ?""",
        (delta_a, delta_b, scrim_id),
    )
    conn.execute(
        "UPDATE leagues SET mmr = COALESCE(mmr, 0) + ? WHERE id = ?",
        (delta_a, scrim["challenger_league_id"]),
    )
    if scrim["opponent_league_id"]:
        conn.execute(
            "UPDATE leagues SET mmr = COALESCE(mmr, 0) + ? WHERE id = ?",
            (delta_b, scrim["opponent_league_id"]),
        )
    conn.commit()
    conn.close()
    return {
        "score_a": score_a,
        "score_b": score_b,
        "delta_a": delta_a,
        "delta_b": delta_b,
    }


def get_league_history(league_id: int, limit: int = 10):
    conn = get_connection()
    rows = conn.execute(
        """SELECT * FROM scrims WHERE status = 'completed'
          AND (challenger_league_id = ? OR opponent_league_id = ?)
        ORDER BY datetime(completed_at) DESC, id DESC LIMIT ?""",
        (league_id, league_id, int(limit)),
    ).fetchall()
    conn.close()
    return rows


def get_recent_completed(limit: int = 10):
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM scrims WHERE status = 'completed' "
        "ORDER BY datetime(completed_at) DESC, id DESC LIMIT ?",
        (int(limit),),
    ).fetchall()
    conn.close()
    return rows
