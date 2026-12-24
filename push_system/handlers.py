"""Фасад роутеров пуш-системы (Основа + Академия).

Логика разнесена по модулям:
- `common.py` — константы, состояния и вспомогательные функции;
- `goal_handlers.py` — выбор цели игроками, запуск опроса, не определившиеся;
- `admin_handlers.py` — перевод игроков, список целей с таймерами, настройка минималок;
- `report_handlers.py` — /PushReport, /MinTop, /start_season, /check_season.
"""
from aiogram import Router

from .admin_handlers import router as admin_router
from .common import (
    CLAN_SHORT,
    GOAL_VARIANTS,
    LEAGUE_REMINDER,
    MINTOP_HINT,
    NORM_LABELS,
    OWNER_IDS,
    PLAYERS_SETTINGS_TEXT,
    PushNormStates,
)
from .goal_handlers import router as goal_router
from .report_handlers import router as report_router

router = Router()
router.include_router(goal_router)
router.include_router(admin_router)
router.include_router(report_router)

__all__ = [
    "router",
    "CLAN_SHORT",
    "GOAL_VARIANTS",
    "LEAGUE_REMINDER",
    "MINTOP_HINT",
    "NORM_LABELS",
    "OWNER_IDS",
    "PLAYERS_SETTINGS_TEXT",
    "PushNormStates",
]
