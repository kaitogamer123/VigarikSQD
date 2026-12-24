"""Подключение к SQLite и инициализация схемы league.db."""
import logging
import os
import sqlite3
import sys

logger = logging.getLogger(__name__)

# Переопределяется переменной окружения — удобно гонять бота на тестовой БД
# (например, наполненной tools/seed_test_data.py), не трогая боевую league.db.
DB_PATH = os.getenv("LEAGUE_DB_PATH") or os.path.join("league", "league.db")
DEPUTY_PERMISSIONS = ("can_review_apps", "can_invite", "can_kick", "can_toggle_open")

# MMR-настройки скримов: (победа за карту, поражение за карту)
MMR_NORMAL = (10, -7)
MMR_RANDOM = (15, -10)

SCRIM_ACTIVE_STATUSES = ("searching", "invited", "scheduled", "awaiting_scores")
VERIFICATION_MIN_MEMBERS = 3


def _resolve_db_path() -> str:
    """Учитывает возможное переопределение league_db.DB_PATH в тестах/утилитах."""
    facade = sys.modules.get("league.league_db")
    if facade is not None and getattr(facade, "DB_PATH", None):
        return facade.DB_PATH
    return os.getenv("LEAGUE_DB_PATH") or DB_PATH


def get_connection():
    path = _resolve_db_path()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path, timeout=20.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _columns(conn, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def init_league_db():
    """Создаёт схему и безопасно мигрирует старую league.db без потери данных."""
    conn = get_connection()
    cur = conn.cursor()
    cur.executescript("""
        CREATE TABLE IF NOT EXISTS leagues (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, tag TEXT NOT NULL,
            leader_id INTEGER NOT NULL, is_open INTEGER DEFAULT 1,
            record_league INTEGER DEFAULT 0, created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS league_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT, league_id INTEGER, slot_index INTEGER,
            user_id INTEGER, game_nick TEXT, player_tag TEXT, username TEXT,
            role TEXT DEFAULT 'участник', trophies_record INTEGER DEFAULT 0,
            joined_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (league_id) REFERENCES leagues(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS league_applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT, league_id INTEGER, user_id INTEGER,
            text_reason TEXT, sent_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (league_id) REFERENCES leagues(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS league_invites (
            id INTEGER PRIMARY KEY AUTOINCREMENT, league_id INTEGER, inviter_id INTEGER,
            invitee_id INTEGER, FOREIGN KEY (league_id) REFERENCES leagues(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS league_deputies (
            id INTEGER PRIMARY KEY AUTOINCREMENT, league_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
            appointed_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            can_review_apps INTEGER DEFAULT 1, can_invite INTEGER DEFAULT 1,
            can_kick INTEGER DEFAULT 1, can_toggle_open INTEGER DEFAULT 1,
            UNIQUE (league_id, user_id),
            FOREIGN KEY (league_id) REFERENCES leagues(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS composition_departures (
            user_id INTEGER PRIMARY KEY,
            league_id INTEGER NOT NULL,
            reason TEXT NOT NULL,
            old_clan TEXT,
            player_tag TEXT,
            left_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            check_after DATETIME NOT NULL,
            FOREIGN KEY (league_id) REFERENCES leagues(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS league_verify_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            league_id INTEGER NOT NULL,
            leader_id INTEGER NOT NULL,
            status TEXT DEFAULT 'pending',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            decided_at DATETIME,
            decided_by INTEGER,
            FOREIGN KEY (league_id) REFERENCES leagues(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS scrims (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scrim_type TEXT NOT NULL,
            format TEXT NOT NULL,
            challenger_league_id INTEGER NOT NULL,
            opponent_league_id INTEGER,
            challenger_leader_id INTEGER NOT NULL,
            opponent_leader_id INTEGER,
            challenger_name TEXT DEFAULT '',
            challenger_tag TEXT DEFAULT '',
            opponent_name TEXT DEFAULT '',
            opponent_tag TEXT DEFAULT '',
            scheduled_text TEXT DEFAULT '',
            status TEXT DEFAULT 'invited',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            invite_expires_at DATETIME,
            challenger_score_a INTEGER,
            challenger_score_b INTEGER,
            opponent_score_a INTEGER,
            opponent_score_b INTEGER,
            challenger_shots TEXT DEFAULT '[]',
            opponent_shots TEXT DEFAULT '[]',
            mmr_challenger INTEGER,
            mmr_opponent INTEGER,
            completed_at DATETIME
        );
        CREATE TABLE IF NOT EXISTS lft_searches (
            user_id     INTEGER PRIMARY KEY,
            comment     TEXT DEFAULT '',
            is_active   INTEGER DEFAULT 1,
            created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
            expires_at  DATETIME NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_unique_invite ON league_invites (league_id, invitee_id);
        CREATE INDEX IF NOT EXISTS idx_lft_active
            ON lft_searches (is_active, expires_at, updated_at);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_unique_league_member
            ON league_members (league_id, user_id) WHERE user_id IS NOT NULL;
        CREATE INDEX IF NOT EXISTS idx_deputies_order ON league_deputies (league_id, appointed_at, id);
        CREATE INDEX IF NOT EXISTS idx_composition_departures_due
            ON composition_departures (check_after);
        CREATE INDEX IF NOT EXISTS idx_scrims_status ON scrims (status);
        CREATE INDEX IF NOT EXISTS idx_scrims_leagues ON scrims (challenger_league_id, opponent_league_id);
    """)
    if "joined_at" not in _columns(conn, "league_members"):
        cur.execute("ALTER TABLE league_members ADD COLUMN joined_at DATETIME")
    if "is_verified" not in _columns(conn, "leagues"):
        cur.execute("ALTER TABLE leagues ADD COLUMN is_verified INTEGER DEFAULT 0")
    if "mmr" not in _columns(conn, "leagues"):
        cur.execute("ALTER TABLE leagues ADD COLUMN mmr INTEGER DEFAULT 0")
    if "notify_lft" not in _columns(conn, "leagues"):
        cur.execute("ALTER TABLE leagues ADD COLUMN notify_lft INTEGER DEFAULT 1")
    if "hidden" not in _columns(conn, "leagues"):
        cur.execute("ALTER TABLE leagues ADD COLUMN hidden INTEGER DEFAULT 0")
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_league_members_joined "
        "ON league_members (league_id, joined_at, id)"
    )
    cur.execute("""
        UPDATE league_members SET joined_at = COALESCE(
            joined_at, (SELECT created_at FROM leagues WHERE leagues.id = league_members.league_id),
            CURRENT_TIMESTAMP) WHERE joined_at IS NULL AND user_id IS NOT NULL
    """)
    cur.execute("UPDATE league_members SET role = 'лидер' WHERE slot_index = 1 AND user_id IS NOT NULL")
    cur.execute("""
        UPDATE league_members SET role = 'участник'
        WHERE slot_index != 1 AND user_id IS NOT NULL AND role NOT IN ('участник', 'заместитель')
    """)
    # Полные составы закрыты для набора: чистим старые заявки/приглашения.
    full = [int(r["league_id"]) for r in cur.execute(
        "SELECT league_id FROM league_members GROUP BY league_id "
        "HAVING SUM(CASE WHEN user_id IS NULL THEN 1 ELSE 0 END) = 0"
    ).fetchall()]
    for league_id in full:
        cur.execute("UPDATE leagues SET is_open = 0 WHERE id = ?", (league_id,))
        cur.execute("DELETE FROM league_applications WHERE league_id = ?", (league_id,))
        cur.execute("DELETE FROM league_invites WHERE league_id = ?", (league_id,))
    conn.commit()
    conn.close()
