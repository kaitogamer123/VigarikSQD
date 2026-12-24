"""Конфигурация веб-дашборда ViGarik Squad."""
import hashlib
import os
from pathlib import Path

from utils.secrets import get_secret

ROOT_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"

VIGARIK_DB = Path(os.getenv("VIGARIK_DB_PATH") or (ROOT_DIR / "vigarik.db"))
STATS_DB = Path(os.getenv("PLAYER_STATS_DB_PATH") or (ROOT_DIR / "player_stats.db"))
LEAGUE_DB = Path(os.getenv("LEAGUE_DB_PATH") or (ROOT_DIR / "league" / "league.db"))
OLD_MEMB_DB = Path(os.getenv("OLD_MEMB_DB_PATH") or (ROOT_DIR / "old_memb.db"))
CHAT_HISTORY_DB = Path(os.getenv("CHAT_HISTORY_DB_PATH") or (ROOT_DIR / "chat_history.db"))
CHAT_MEDIA_DIR = Path(os.getenv("CHAT_MEDIA_DIR") or (ROOT_DIR / "chat_media"))

_LOGS_BASE = Path(os.getenv("DASHBOARD_LOGS_DIR") or ROOT_DIR)
LOG_FILES = {
    "bot_events": _LOGS_BASE / "bot_events.log",
    "admin_actions": _LOGS_BASE / "admin_actions.log",
}

DASHBOARD_HOST = os.getenv("DASHBOARD_HOST") or get_secret("DASHBOARD_HOST", "127.0.0.1")
DASHBOARD_PORT = int(os.getenv("DASHBOARD_PORT") or get_secret("DASHBOARD_PORT", "8080"))

# Пароль для входа в дашборд: читается из server_secrets.env или переменной окружения.
# Если не задан — локальный фоллбек 'vigarik' (для продакшена задай DASHBOARD_PASSWORD в server_secrets.env).
DASHBOARD_PASSWORD = (
    os.getenv("DASHBOARD_PASSWORD")
    or get_secret("DASHBOARD_PASSWORD", "")
    or "vigarik"
)

# Секрет подписи сессионной cookie.
_raw_secret = (
    os.getenv("DASHBOARD_SESSION_SECRET")
    or get_secret("DASHBOARD_SESSION_SECRET", "")
    or f"vgs-dashboard::{DASHBOARD_PASSWORD}::{ROOT_DIR}"
)
SESSION_SECRET = hashlib.sha256(_raw_secret.encode("utf-8")).digest()
SESSION_COOKIE_NAME = "vgs_dash_session"
SESSION_TTL_SECONDS = 60 * 60 * 24 * 7  # 7 дней

CLAN_LABELS = {
    "squad": "ViGarik Squad",
    "academy": "ViGarik Academy",
    "events": "ViGarik Events",
}

ROLE_LABELS = {
    "president": "Президент",
    "grand_vice": "Гранд Вице",
    "vice": "Вице",
    "veteran": "Ветеран",
    "helper": "Хелпер",
    "member": "Участник",
    "old": "Олд",
}
