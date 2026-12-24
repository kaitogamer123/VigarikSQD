"""Общие константы, состояния и хелперы для пуш-системы."""
import asyncio
import logging
from datetime import datetime

import aiosqlite
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message
from aiogram.utils.markdown import html_decoration as hd

import config
from database import DB_PATH, get_all_members, get_member, get_push_goals
from services.api_service import get_player_profile
from utils.formatting import ranked_rank_label
from utils.permissions import get_admin_rights_from_file, is_any_admin

from .control import (
    GOAL_LABELS,
    PUSH_CLANS,
    fmt_num,
    get_norms,
    league_check,
    season_start_trophies,
)

logger = logging.getLogger(__name__)

OWNER_IDS = config.OWNER_IDS
MINTOP_HINT = "📏 Минималки и сколько тебе осталось до нормы — команда /MinTop"
LEAGUE_REMINDER = "ℹ️ Лига сверяется по максимальному рангу за текущий сезон."

CLAN_SHORT = {"squad": "Основа", "academy": "Академия"}

GOAL_VARIANTS = {
    "trophies": ("trophies_main", "trophies_alt"),
    "league": ("league_main", "league_alt"),
}

PLAYERS_SETTINGS_TEXT = (
    "⚙️ Настройка игроков (Основа и Академия) \n\n"
    "Выбери игрока, чтобы перевести его с лиги на трофеи или обратно.\n"
    "🏆 — пушит трофеи, 🏅 — пушит лигу, ❓ — цель не выбрана"
)

# Защита от двойного нажатия «Да, запустить»: вторая рассылка стёрла бы выборы.
_launch_lock = asyncio.Lock()

NORM_LABELS = {
    "trophies_main": "🏆 Трофеи + лига",
    "trophies_alt": "🏆 Трофеи без лиги",
    "league_main": "🏅 Лига + кубки",
    "league_alt": "🏅 Лига без кубков",
}


class PushNormStates(StatesGroup):
    waiting_value = State()


def _goal_label(goal) -> str:
    return GOAL_LABELS.get(goal, "❓ не выбрана")


def _clan_of(member) -> str:
    return (member or {}).get("clan") or ""


def _is_push_player(member) -> bool:
    """Анкету видят зарегистрированные участники кланов с пуш-системой."""
    return bool(member) and _clan_of(member) in PUSH_CLANS and member.get("registered") == 1


def _can_manage_push(member) -> bool:
    """Доступ такой же, как у папки «🎯 Управление пуш-сезоном»."""
    return bool(member) and member.get("role") not in ("member", "helper")


async def _can_edit_norms(user_id: int) -> bool:
    if int(user_id) in OWNER_IDS:
        return True
    member = await get_member(user_id)
    return _can_manage_push(member)


def _norms(clan: str) -> dict:
    return get_norms(clan)


def _target_hint(clan: str, goal: str, mins: dict) -> str:
    """Подсказка нормы игроку по его клану/цели (все 4 варианта из коэффициентов)."""
    norms = _norms(clan)
    if goal == "trophies":
        return (
            f"Апни {fmt_num(mins['trophies_main'])} трофеев и лигу минимум {norms['trophies_main'][1]}\n"
            f"ИЛИ\n"
            f"Апни {fmt_num(mins['trophies_alt'])} трофеев и лигу минимум {norms['trophies_alt'][1]}"
        )
    return (
        f"Добей лигу минимум {norms['league_main'][1]} и {fmt_num(mins['league_main'])} трофеев\n"
        f"ИЛИ\n"
        f"Лигу минимум {norms['league_alt'][1]} и {fmt_num(mins['league_alt'])} трофеев"
    )


def _parse_chosen_at(raw):
    if not raw:
        return None
    try:
        return datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
    except Exception:
        try:
            return datetime.fromisoformat(raw)
        except Exception:
            return None


async def _answer_long(message: Message, text: str, **kwargs) -> None:
    """Отправляет длинный HTML-текст частями по целым строкам (лимит Telegram 4096)."""
    chunk = ""
    for line in text.split("\n"):
        candidate = f"{chunk}\n{line}" if chunk else line
        if chunk and len(candidate) > 3900:
            await message.answer(chunk, **kwargs)
            chunk = line
        else:
            chunk = candidate
    if chunk:
        await message.answer(chunk, **kwargs)


async def _force_set_goal(user_id: int, goal: str) -> bool:
    """Принудительная смена цели администрацией (в обход 2-дневного дедлайна)."""
    try:
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            await db.execute("PRAGMA journal_mode=WAL;")
            await db.execute(
                """
                INSERT INTO push_goals (user_id, goal, chosen_at, season_id)
                VALUES (?, ?, datetime('now'), 'current')
                ON CONFLICT(user_id) DO UPDATE SET goal = excluded.goal, chosen_at = datetime('now')
                """,
                (int(user_id), goal),
            )
            await db.commit()
        return True
    except Exception:
        logger.exception(f"Не удалось принудительно сохранить цель пуша для {user_id}")
        return False


async def _push_players() -> list[dict]:
    """Зарегистрированные игроки кланов пуш-системы с их текущей целью пуша."""
    goals_map = {}
    for g in await get_push_goals():
        try:
            goals_map[int(g["user_id"])] = g.get("goal")
        except (KeyError, TypeError, ValueError):
            continue
    players = []
    for m in await get_all_members():
        if not _is_push_player(m):
            continue
        try:
            uid = int(m.get("user_id") or 0)
        except (TypeError, ValueError):
            continue
        if uid <= 0:
            continue
        players.append({
            "user_id": uid,
            "nick": str(m.get("game_nick") or m.get("username") or uid),
            "clan": _clan_of(m),
            "goal": goals_map.get(uid),
        })
    return players


async def _push_trophies_map() -> tuple[dict, dict]:
    """(user_id -> текущие кубки, user_id -> ник) по кланам пуш-системы."""
    trophies_map, nick_map = {}, {}
    for m in await get_all_members():
        if not _is_push_player(m):
            continue
        try:
            uid = int(m["user_id"])
        except (KeyError, TypeError, ValueError):
            continue
        trophies_map[uid] = int(m.get("trophies") or 0)
        nick_map[uid] = str(m.get("game_nick") or m.get("username") or uid)
    return trophies_map, nick_map


def _progress_suffix(user_id: int, snapshot: dict, trophies_map: dict) -> str:
    """« | старт 120 000 🏆 → 121 500 (+1 500)» — если старт сезона зафиксирован."""
    start = season_start_trophies(snapshot, user_id)
    if start is None:
        return ""
    now = trophies_map.get(user_id)
    if now is None:
        return f" | старт {fmt_num(start)} 🏆"
    delta = now - start
    sign = f"+{fmt_num(delta)}" if delta > 0 else fmt_num(delta)
    return f" | старт {fmt_num(start)} 🏆 → {fmt_num(now)} ({sign})"


async def _can_view_mintop(user_id: int, member) -> bool:
    """/MinTop: зарегистрированные игроки пуш-кланов + администрация."""
    if user_id in OWNER_IDS or _is_push_player(member):
        return True
    if member and is_any_admin(member):
        return True
    try:
        return get_admin_rights_from_file(user_id) is not None
    except Exception:
        return False


def _mintop_text(mins: dict) -> str:
    """Блок минималок: коэффициенты и лиги берутся из норм клана (control.py)."""
    clan = mins.get("clan") or "squad"
    norms = _norms(clan)
    clan_title = CLAN_SHORT.get(clan, clan)
    return (
        f"📏 Минималки пуш-сезона ({clan_title}) на текущий момент \n"
        f"👑 ТОП-1 {clan_title}: {hd.quote(str(mins['top_nick']))} — {fmt_num(mins['top_trophies'])} 🏆\n"
        "   Трофеи = трофеи топ-1 участника клана ÷ коэффициент \n\n"
        "🏆 Пуш трофеев \n"
        f"• Трофеи {fmt_num(mins['trophies_main'])} (÷{norms['trophies_main'][0]}) "
        f"+ лига минимум {norms['trophies_main'][1]} \n"
        f"• Без пуша лиги: трофеи {fmt_num(mins['trophies_alt'])} (÷{norms['trophies_alt'][0]}) "
        f"+ лига минимум {norms['trophies_alt'][1]} \n\n"
        "🏅 Пуш лиги \n"
        f"• Лига минимум {norms['league_main'][1]} + трофеи {fmt_num(mins['league_main'])} "
        f"(÷{norms['league_main'][0]})\n"
        f"• Без пуша кубков: лига минимум {norms['league_alt'][1]} + трофеи "
        f"{fmt_num(mins['league_alt'])} (÷{norms['league_alt'][0]})\n\n"
        "   Цифры меняются вместе с кубками топ-1 (по данным последнего обновления кубков). "
    )


async def _player_trophies(member: dict) -> tuple[int, bool, dict]:
    """(кубки игрока, live, профиль API): при сбое API — кубки из базы."""
    tag = member.get("player_tag")
    if tag:
        try:
            profile = await get_player_profile(tag)
        except Exception:
            profile = None
        if profile:
            try:
                return int(profile.get("trophies") or 0), True, profile
            except (TypeError, ValueError):
                pass
    try:
        return int(member.get("trophies") or 0), False, {}
    except (TypeError, ValueError):
        return 0, False, {}


def _mintop_progress_text(
    trophies: int, live: bool, goal, mins: dict, clan: str, rank_value=None
) -> str:
    """Личный блок /MinTop: сколько трофеев осталось до нормы выбранной цели."""
    source = "" if live else " (по данным последнего обновления) "
    lines = ["━━━━━━━", "🎯 Твой прогресс "]
    if goal not in GOAL_VARIANTS:
        lines.append(f"У тебя {fmt_num(trophies)} 🏆{source}, цель ещё не выбрана.")
        rank_label = ranked_rank_label(rank_value)
        if rank_label:
            lines.append(f"🏅 Ранкед: макс. в сезоне {rank_label}")
        else:
            lines.append("🏅 Ранкед: API пока не отдал данные")
        lines.append("Выбери её кнопкой «🎯 Выбрать цель пуша» — и я посчитаю, сколько тебе осталось.")
        return "\n".join(lines)
    lines.append(f"У тебя {fmt_num(trophies)} 🏆{source}, выбрано: {_goal_label(goal)} ")
    norms = _norms(clan)
    variants = []
    for key in GOAL_VARIANTS[goal]:
        league = norms[key][1]
        target = int(mins.get(key) or 0)
        variants.append((target, league, target - trophies))
    if all(left <= 0 for _, _, left in variants):
        lines.append("✅ Обе нормы по кубкам добраны.")
    else:
        for target, league, left in variants:
            if left <= 0:
                status = "✅ добрано"
            else:
                status = f"осталось добрать {fmt_num(left)} 🏆"
            lines.append(f"• до {fmt_num(target)} 🏆 (вариант с лигой {league}) — {status}")
    for _, league, _ in variants:
        league_ok, league_note = league_check(league, rank_value)
        if league_ok is None:
            league_note = f"⚠️ проверить вручную (нужна {league})"
        lines.append(f"   лига {league}: {league_note}")
    lines.append("")
    lines.append(LEAGUE_REMINDER)
    return "\n".join(lines)
