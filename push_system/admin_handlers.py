"""Админ-настройки пуш-системы: перевод игроков, список целей с таймерами, минималки."""
from datetime import datetime, timedelta

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.markdown import html_decoration as hd

import config
from database import get_all_members, get_member, get_push_goals
from utils.keyboards import admin_push_keyboard, push_player_goal_keyboard, push_players_keyboard

from .common import (
    CLAN_SHORT,
    MINTOP_HINT,
    NORM_LABELS,
    PLAYERS_SETTINGS_TEXT,
    PushNormStates,
    _answer_long,
    _can_edit_norms,
    _can_manage_push,
    _clan_of,
    _force_set_goal,
    _goal_label,
    _is_push_player,
    _norms,
    _parse_chosen_at,
    _progress_suffix,
    _push_players,
)
from .control import (
    GOAL_LABELS,
    PUSH_CLANS,
    fmt_num,
    get_push_minimums,
    get_season_start,
    reset_push_norms,
    season_start_trophies,
    set_push_norm,
)

router = Router()


# ─── 1. НАСТРОЙКА ИГРОКОВ: ПЕРЕВОД МЕЖДУ ЛИГОЙ И ТРОФЕЯМИ ────────────────────

@router.message(F.text == "⚙️ Настройка игроков")
async def push_player_settings(message: Message):
    member = await get_member(message.from_user.id)
    if not _can_manage_push(member):
        await message.answer("⛔ У вас нет доступа к управлению пуш-сезоном.")
        return
    players = await _push_players()
    if not players:
        await message.answer("📭 Нет зарегистрированных игроков пуш-кланов.")
        return
    await message.answer(
        PLAYERS_SETTINGS_TEXT,
        parse_mode="HTML",
        reply_markup=push_players_keyboard(players),
    )


@router.callback_query(F.data == "pushset:list")
async def pushset_list(call: CallbackQuery):
    member = await get_member(call.from_user.id)
    if not _can_manage_push(member):
        await call.answer("⛔ Нет прав.", show_alert=True)
        return
    players = await _push_players()
    if not players:
        await call.message.edit_text("📭 Нет зарегистрированных игроков пуш-кланов.")
        await call.answer()
        return
    await call.message.edit_text(
        PLAYERS_SETTINGS_TEXT,
        parse_mode="HTML",
        reply_markup=push_players_keyboard(players),
    )
    await call.answer()


@router.callback_query(F.data.startswith("pushset:open:"))
async def pushset_open(call: CallbackQuery):
    member = await get_member(call.from_user.id)
    if not _can_manage_push(member):
        await call.answer("⛔ Нет прав.", show_alert=True)
        return
    try:
        target_id = int(call.data.rsplit(":", 1)[-1])
    except ValueError:
        await call.answer("Некорректный игрок", show_alert=True)
        return
    player = next((p for p in await _push_players() if p["user_id"] == target_id), None)
    if not player:
        await call.answer(
            "Игрок не найден среди зарегистрированных участников пуш-кланов",
            show_alert=True,
        )
        return
    await call.message.edit_text(
        f"👤 {hd.quote(player['nick'])} ({CLAN_SHORT.get(player['clan'], player['clan'])}) \n"
        f"Текущая цель: {_goal_label(player['goal'])}\n\n"
        "Куда перевести игрока? (2-дневный таймер на изменение перезапустится)",
        parse_mode="HTML",
        reply_markup=push_player_goal_keyboard(target_id),
    )
    await call.answer()


@router.callback_query(F.data.startswith("pushset:set:"))
async def pushset_set(call: CallbackQuery, bot: Bot):
    member = await get_member(call.from_user.id)
    if not _can_manage_push(member):
        await call.answer("⛔ Нет прав.", show_alert=True)
        return
    parts = call.data.split(":")
    if len(parts) != 4:
        await call.answer("Некорректная кнопка", show_alert=True)
        return
    try:
        target_id = int(parts[2])
    except ValueError:
        await call.answer("Некорректный игрок", show_alert=True)
        return
    goal = parts[3]
    if goal not in GOAL_LABELS:
        await call.answer("Неизвестная цель", show_alert=True)
        return
    if not any(p["user_id"] == target_id for p in await _push_players()):
        await call.answer(
            "Игрок больше не состоит среди зарегистрированных участников пуш-кланов",
            show_alert=True,
        )
        return
    if not await _force_set_goal(target_id, goal):
        await call.answer("Не удалось сохранить цель", show_alert=True)
        return
    try:
        await bot.send_message(
            target_id,
            f"🎯 Администрация изменила твою цель пуша на: {_goal_label(goal)} .\n"
            f"Изменить её можно в течение 2 дней.\n\n{MINTOP_HINT}",
            parse_mode="HTML",
        )
    except Exception:
        pass
    players = await _push_players()
    nick = next((p["nick"] for p in players if p["user_id"] == target_id), f"ID {target_id}")
    await call.message.edit_text(
        f"✅ {hd.quote(nick)} переведён на {_goal_label(goal)}.\n\n{PLAYERS_SETTINGS_TEXT}",
        parse_mode="HTML",
        reply_markup=push_players_keyboard(players),
    )
    await call.answer("Цель изменена")


@router.callback_query(F.data == "pushset:close")
async def pushset_close(call: CallbackQuery):
    try:
        await call.message.delete()
    except Exception:
        await call.message.edit_text("❌ Окно закрыто.")
    await call.answer()


# ─── 2. СПИСОК КТО ЧТО ПУШИТ С ТАЙМЕРАМИ ──────────────────────────────────────

@router.message(F.text == "📊 Список кто что пушит")
async def show_push_targets_list(message: Message):
    member = await get_member(message.from_user.id)
    if not member or member.get("role") == "member":
        await message.answer("⛔ Нет прав.")
        return

    deadline_days = getattr(config, "PUSH_CHANGE_DEADLINE_DAYS", 2)
    all_goals = await get_push_goals()
    sections = []
    for clan in PUSH_CLANS:
        clan_goals = [g for g in all_goals if g.get("clan") == clan]
        snapshot = await get_season_start(clan)
        if not clan_goals and not snapshot.get("players"):
            continue

        clan_members = {
            int(m["user_id"]): m
            for m in await get_all_members()
            if _is_push_player(m) and _clan_of(m) == clan and m.get("user_id")
        }
        trophies_map = {uid: int(m.get("trophies") or 0) for uid, m in clan_members.items()}
        nick_map = {
            uid: str(m.get("game_nick") or m.get("username") or uid)
            for uid, m in clan_members.items()
        }

        trophies_list, league_list = [], []
        decided_ids = set()
        for g in clan_goals:
            try:
                uid = int(g["user_id"])
            except (KeyError, TypeError, ValueError):
                continue
            decided_ids.add(uid)
            raw_nick = g.get("game_nick") or g.get("username") or nick_map.get(uid) or f"ID: {uid}"
            nick = hd.quote(str(raw_nick))
            timer_suffix = " (🔒)"
            chosen_time = _parse_chosen_at(g.get("chosen_at"))
            if chosen_time:
                end_time = chosen_time + timedelta(days=deadline_days)
                now = datetime.now()
                if end_time > now:
                    diff = end_time - now
                    hours, remainder = divmod(int(diff.total_seconds()), 3600)
                    minutes, _ = divmod(remainder, 60)
                    timer_suffix = f" (⌛ {hours}ч {minutes}м)"
            item_str = f"{nick}{timer_suffix}{_progress_suffix(uid, snapshot, trophies_map)}"
            if g["goal"] == "trophies":
                trophies_list.append(item_str)
            elif g["goal"] == "league":
                league_list.append(item_str)

        text = f" 📊 Цели пуша ({CLAN_SHORT.get(clan, clan)}) с таймерами: \n\n🏆 Пушат Трофеи: \n"
        text += "\n".join([f" {i}. {l}" for i, l in enumerate(trophies_list, 1)]) if trophies_list else " — нет игроков\n"
        text += "\n\n🏅 Пушат Лигу: \n"
        text += "\n".join([f" {i}. {l}" for i, l in enumerate(league_list, 1)]) if league_list else " — нет игроков\n"

        undecided_ids = [uid for uid in nick_map if uid not in decided_ids]
        if undecided_ids:
            lines = []
            for uid in sorted(undecided_ids, key=lambda i: nick_map[i].lower()):
                start = season_start_trophies(snapshot, uid)
                start_text = f" — старт {fmt_num(start)} 🏆" if start is not None else ""
                lines.append(f" • {hd.quote(nick_map[uid])}{start_text}")
            text += "\n\n❓ Без цели: \n" + "\n".join(lines)
        if snapshot.get("started_at"):
            text += f"\n\n🏁 Старт сезона: {hd.quote(str(snapshot['started_at']))}"
        sections.append(text)

    if not sections:
        await message.answer("📭 Пока никто не выбрал цель в этом сезоне.")
        return
    sections.append("\n 🔒 — выбор зафиксирован \n ⌛ — время на изменение решения ")
    await _answer_long(message, "\n\n━━━━━━━\n\n".join(sections), parse_mode="HTML")


# ─── 3. РЕДАКТИРОВАНИЕ МИНИМАЛОК ──────────────────────────────────────────────

def _norm_value_text(norms: dict, key: str) -> str:
    coef, league = norms.get(key, (0, "—"))
    return f"÷{float(coef):g} · {league}"


def _norm_card(clan: str, mins: dict) -> str:
    norms = _norms(clan)
    title = CLAN_SHORT.get(clan, clan)
    lines = [
        f"📏 <b>Минималки пуш-сезона ({title})</b>",
        f"👑 ТОП-1: {hd.quote(str(mins['top_nick']))} — {fmt_num(mins['top_trophies'])} 🏆",
        "",
    ]
    for key, label in NORM_LABELS.items():
        lines.append(f"• {label}: <b>{_norm_value_text(norms, key)}</b>")
    lines += [
        "",
        f"Порог трофеев = ТОП-1 ÷ коэффициент. Сейчас, например, "
        f"трофеи: {fmt_num(mins['trophies_main'])} / {fmt_num(mins['trophies_alt'])}.",
        "Нажми на норму, чтобы изменить коэффициент и лигу.",
    ]
    return "\n".join(lines)


def _norm_card_kb(clan: str) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=label, callback_data=f"push_norms:edit:{clan}:{key}")]
        for key, label in NORM_LABELS.items()
    ]
    rows.append([InlineKeyboardButton(text="♻️ Вернуть стандартные", callback_data=f"push_norms:reset:{clan}")])
    rows.append([InlineKeyboardButton(text="◀️ Назад", callback_data="push_norms:back")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(F.text == "📏 Минималки")
async def open_push_norms(message: Message):
    if not await _can_edit_norms(message.from_user.id):
        await message.answer("⛔ Нет прав на изменение минималок.")
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Основа", callback_data="push_norms:clan:squad")],
        [InlineKeyboardButton(text="Академия", callback_data="push_norms:clan:academy")],
    ])
    await message.answer("📏 Какой клан настраиваем?", reply_markup=kb)


@router.callback_query(F.data.startswith("push_norms:clan:"))
async def push_norms_open(call: CallbackQuery, state: FSMContext):
    await state.clear()
    if not await _can_edit_norms(call.from_user.id):
        await call.answer("⛔ Нет прав", show_alert=True)
        return
    clan = call.data.rsplit(":", 1)[-1]
    if clan not in PUSH_CLANS:
        await call.answer("Неизвестный клан", show_alert=True)
        return
    mins = await get_push_minimums(clan)
    await call.message.edit_text(_norm_card(clan, mins), parse_mode="HTML", reply_markup=_norm_card_kb(clan))
    await call.answer()


@router.callback_query(F.data.startswith("push_norms:edit:"))
async def push_norms_edit(call: CallbackQuery, state: FSMContext):
    if not await _can_edit_norms(call.from_user.id):
        await call.answer("⛔ Нет прав", show_alert=True)
        return
    try:
        _, _, clan, key = call.data.split(":")
    except ValueError:
        await call.answer("Некорректная кнопка", show_alert=True)
        return
    if clan not in PUSH_CLANS or key not in NORM_LABELS:
        await call.answer("Неизвестная норма", show_alert=True)
        return
    norms = _norms(clan)
    await state.set_state(PushNormStates.waiting_value)
    await state.update_data(norm_clan=clan, norm_key=key)
    await call.message.edit_text(
        f"✏️ <b>{NORM_LABELS[key]}</b> ({CLAN_SHORT.get(clan, clan)})\n\n"
        f"Сейчас: <b>{_norm_value_text(norms, key)}</b>\n\n"
        "Отправь новое значение в формате:\n"
        "<code>коэффициент|лига</code>\n"
        "Например: <code>1.45|Лега 3</code>\n\n"
        "Для отмены — /cancel.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="◀️ Отмена", callback_data=f"push_norms:clan:{clan}"),
        ]]),
    )
    await call.answer()


@router.message(PushNormStates.waiting_value, F.text.startswith("/"))
async def push_norms_guard(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Изменение минималки отменено.", reply_markup=admin_push_keyboard())


@router.message(PushNormStates.waiting_value)
async def push_norms_save(message: Message, state: FSMContext):
    data = await state.get_data()
    clan = data.get("norm_clan") or "squad"
    key = data.get("norm_key")
    if clan not in PUSH_CLANS or key not in NORM_LABELS:
        await state.clear()
        await message.answer("❌ Что-то пошло не так, начни заново.", reply_markup=admin_push_keyboard())
        return
    raw = (message.text or "").strip()
    if "|" not in raw:
        await message.answer(
            "❌ Нужен формат <code>коэффициент|лига</code>, например <code>1.45|Лега 3</code>.",
            parse_mode="HTML",
        )
        return
    coef_raw, league = raw.split("|", 1)
    try:
        coef = float(coef_raw.strip().replace(",", "."))
    except ValueError:
        await message.answer("❌ Коэффициент должен быть числом, например 1.45.")
        return
    league = league.strip()
    if coef <= 1 or coef > 5:
        await message.answer("❌ Коэффициент должен быть больше 1 и не больше 5.")
        return
    if not league or len(league) > 30:
        await message.answer("❌ Лига должна быть непустой строкой до 30 символов.")
        return
    await set_push_norm(clan, key, coef, league)
    await state.clear()
    mins = await get_push_minimums(clan)
    await message.answer(_norm_card(clan, mins), parse_mode="HTML", reply_markup=_norm_card_kb(clan))
    await message.answer("✅ Минималка обновлена.", reply_markup=admin_push_keyboard())


@router.callback_query(F.data.startswith("push_norms:reset:"))
async def push_norms_reset(call: CallbackQuery):
    if not await _can_edit_norms(call.from_user.id):
        await call.answer("⛔ Нет прав", show_alert=True)
        return
    clan = call.data.rsplit(":", 1)[-1]
    if clan not in PUSH_CLANS:
        await call.answer("Неизвестный клан", show_alert=True)
        return
    await reset_push_norms(clan)
    mins = await get_push_minimums(clan)
    await call.message.edit_text(_norm_card(clan, mins), parse_mode="HTML", reply_markup=_norm_card_kb(clan))
    await call.answer("♻️ Вернул стандартные значения")


@router.callback_query(F.data == "push_norms:back")
async def push_norms_back(call: CallbackQuery, state: FSMContext):
    await state.clear()
    try:
        await call.message.edit_text("📏 Настройка минималок закрыта.")
    except Exception:
        pass
    await call.message.answer(
        "📂 Управление пуш-сезоном\n\nВыбери действие:",
        reply_markup=admin_push_keyboard(),
    )
    await call.answer()
