"""Отчёты пуш-сезона, /MinTop, /PushReport, /start_season, /check_season."""
from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import Message
from aiogram.utils.markdown import html_decoration as hd

from database import get_all_members, get_member, get_push_goals
from utils.formatting import ranked_rank_label

from .common import (
    CLAN_SHORT,
    OWNER_IDS,
    _answer_long,
    _can_edit_norms,
    _can_manage_push,
    _can_view_mintop,
    _clan_of,
    _goal_label,
    _is_push_player,
    _mintop_progress_text,
    _mintop_text,
    _norms,
    _player_trophies,
)
from .control import (
    GOAL_LABELS,
    PUSH_CLANS,
    check_season_results,
    fmt_num,
    get_push_minimums,
    get_season_start,
    league_check,
    season_start_trophies,
    start_new_push_season,
)

router = Router()


def _report_target(goal: str, current: int, mins: dict, norms: dict) -> tuple[int, str]:
    """Целевой порог трофеев и лига для выбранной цели (OR-варианты)."""
    if goal == "trophies":
        main, alt = mins["trophies_main"], mins["trophies_alt"]
        if current >= alt:
            return alt, norms["trophies_alt"][1]
        return main, norms["trophies_main"][1]
    main, alt = mins["league_main"], mins["league_alt"]
    if current >= main:
        return main, norms["league_main"][1]
    return alt, norms["league_alt"][1]


def _fmt_delta(value: int) -> str:
    return f"+{fmt_num(value)}" if value > 0 else fmt_num(value)


async def _push_report_clan(clan: str) -> str:
    """Текстовый отчёт по нормам: выбравшие цель и не выбравшие."""
    members = [
        m for m in await get_all_members()
        if _is_push_player(m) and _clan_of(m) == clan and m.get("user_id")
    ]
    all_goals = await get_push_goals()
    goals = {}
    for g in all_goals:
        if g.get("clan") != clan or not g.get("user_id"):
            continue
        try:
            goals[int(g["user_id"])] = g
        except (TypeError, ValueError):
            continue
    snapshot = await get_season_start(clan)
    mins = await get_push_minimums(clan)
    norms = _norms(clan)
    title = CLAN_SHORT.get(clan, clan)

    chosen, unvoted = [], []
    for m in members:
        uid = int(m["user_id"])
        current = int(m.get("trophies") or 0)
        nick = hd.quote(str(m.get("game_nick") or m.get("username") or uid))
        goal = (goals.get(uid) or {}).get("goal")
        if goal in GOAL_LABELS:
            target, league = _report_target(goal, current, mins, norms)
            start = season_start_trophies(snapshot, uid)
            left = target - current
            chosen.append({
                "nick": nick, "goal": goal, "current": current,
                "target": target, "league": league, "left": left, "start": start,
                "rank": m.get("ranked_season_max_rank") or m.get("ranked_rank_name"),
            })
        else:
            rank_label = ranked_rank_label(
                m.get("ranked_season_max_rank") or m.get("ranked_rank_name")
            )
            unvoted.append({"nick": nick, "current": current, "rank": rank_label})

    chosen.sort(key=lambda item: item["left"], reverse=True)
    unvoted.sort(key=lambda item: item["current"], reverse=True)

    lines = [
        f"📊 <b>Отчёт по минималкам ({title})</b>",
        f"👑 ТОП-1: {hd.quote(str(mins['top_nick']))} — {fmt_num(mins['top_trophies'])} 🏆",
        f"🏁 Старт сезона: {hd.quote(str(snapshot.get('started_at')))}"
        if snapshot.get("started_at") else "🏁 Старт сезона: не зафиксирован (/start_season)",
        "",
        f"✅ <b>Выбрали цель ({len(chosen)}):</b>",
    ]
    if not chosen:
        lines.append("— нет игроков")
    for i, item in enumerate(chosen, 1):
        lines.append(f"{i}. {item['nick']} — {_goal_label(item['goal'])}")
        if item["start"] is not None:
            done = item["current"] - item["start"]
            lines.append(
                f"   сделал: {_fmt_delta(done)} 🏆 "
                f"(старт {fmt_num(item['start'])} → {fmt_num(item['current'])})"
            )
        else:
            lines.append(f"   сделал: — (старт не зафиксирован), сейчас {fmt_num(item['current'])} 🏆")
        if item["left"] <= 0:
            lines.append(f"   цель: {fmt_num(item['target'])} 🏆 — ✅ выполнено")
        else:
            lines.append(
                f"   цель: {fmt_num(item['target'])} 🏆 ({item['league']}), "
                f"осталось {_fmt_delta(item['left'])} 🏆"
            )
        league_ok, league_note = league_check(item["league"], item["rank"])
        if league_ok is None:
            lines.append(f"   ⚠️ лига: проверить вручную (нужна {item['league']})")
        else:
            lines.append(f"   {league_note}")

    lines += ["", f"❓ <b>Не выбрали цель ({len(unvoted)}):</b>"]
    if not unvoted:
        lines.append("— нет игроков")
    for i, item in enumerate(unvoted, 1):
        rank_text = f"Ранкед: {item['rank']}" if item["rank"] else "Ранкед: —"
        lines.append(f"{i}. {item['nick']} — {fmt_num(item['current'])} 🏆 · {rank_text}")

    lines += [
        "",
        "ℹ️ Кубки — по последнему обновлению ростера; лига — по максимальному рангу за сезон.",
        "ℹ️ Ранкед: «—» — API не отдал данные, тогда лигу проверяет администрация вручную.",
    ]
    return "\n".join(lines)


@router.message(Command("PushReport", "pushreport", ignore_case=True))
async def cmd_push_report(message: Message):
    """Списки по обоим кланам: кто выбрал цель и сколько осталось, кто не выбрал."""
    if message.from_user.id not in OWNER_IDS:
        member = await get_member(message.from_user.id)
        if not _can_manage_push(member):
            await message.answer("⛔ Нет прав на отчёт по минималкам.")
            return
    await message.answer("⏳ Собираю отчёт по минималкам...")
    for clan in PUSH_CLANS:
        await _answer_long(message, await _push_report_clan(clan), parse_mode="HTML")


@router.message(F.text == "📋 Отчёт по минималкам")
async def cmd_push_report_button(message: Message):
    await cmd_push_report(message)


@router.message(F.text == "✅ Проверить нормы (оба клана)")
async def check_norms_both(message: Message, bot: Bot):
    """Проверка выполнения трофейных норм сразу по Основе и Академии."""
    if not await _can_edit_norms(message.from_user.id):
        await message.answer("⛔ Нет прав на проверку норм.")
        return
    await message.answer(
        "⏳ Проверяю нормы по Основе и Академии. Опрашиваю Brawl Stars API — "
        "это может занять до пары минут, подожди."
    )
    for clan in PUSH_CLANS:
        report = await check_season_results(bot, clan)
        await _answer_long(message, report, parse_mode="HTML")


@router.message(Command("MinTop", "mintop", ignore_case=True))
async def cmd_min_top(message: Message):
    """Текущие нормы по трофеям (от ТОП-1 своего клана) + минималки по лиге текстом."""
    user_id = message.from_user.id
    member = await get_member(user_id)
    if not await _can_view_mintop(user_id, member):
        await message.answer("⛔ Команда доступна только участникам Основы и Академии.")
        return
    clan = _clan_of(member) if _is_push_player(member) else "squad"
    mins = await get_push_minimums(clan)
    if mins["top_trophies"] <= 0:
        await message.answer("Пока нет данных по кубкам топ-1 клана — подожди обновление ростера.")
        return
    trophies, live, profile = await _player_trophies(member or {})
    goal = None
    for g in await get_push_goals():
        gw = g.get("user_id")
        if gw is None:
            continue
        try:
            if int(gw) == user_id:
                goal = g.get("goal")
                break
        except (TypeError, ValueError):
            continue
    text = _mintop_text(mins)
    rank_value = (
        (profile or {}).get("ranked_season_max_rank")
        or (profile or {}).get("ranked_rank_name")
    )
    text += "\n" + _mintop_progress_text(trophies, live, goal, mins, clan, rank_value)
    await message.answer(text, parse_mode="HTML")


@router.message(Command("start_season"))
async def cmd_start_season(message: Message):
    """Фиксирует текущие кубки кланов как стартовую точку сезона (без рассылки)."""
    if message.from_user.id not in OWNER_IDS:
        return
    await message.answer("⏳ Фиксирую стартовые трофеи сезона по основе и академии...")
    lines = []
    for clan in PUSH_CLANS:
        snapshot = await start_new_push_season(clan)
        lines.append(
            f"• {CLAN_SHORT.get(clan, clan)}: игроков {snapshot.get('total', 0)}, "
            f"из API {snapshot.get('from_api', 0)}, время {hd.quote(str(snapshot.get('started_at', '—')))}"
        )
    await message.answer(
        "🚀 Старт нового сезона пуша зафиксирован! \n" + "\n".join(lines),
        parse_mode="HTML",
    )


@router.message(Command("check_season"))
async def cmd_check_season(message: Message, bot: Bot):
    """Запрашивает API, проверяет трофейные нормы и выдает отчет по штрафникам."""
    if message.from_user.id not in OWNER_IDS:
        return
    await message.answer(
        "⏳ Запуск проверки выполнения норм сезона... \n"
        "Опрашиваю Brawl Stars API по каждому игроку основы и академии, пожалуйста подождите...",
        parse_mode="HTML",
    )
    for clan in PUSH_CLANS:
        report = await check_season_results(bot, clan)
        await _answer_long(message, report, parse_mode="HTML")
