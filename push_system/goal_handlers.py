"""Выбор цели пуша игроками, запуск опроса и оповещение не определившихся."""
from datetime import datetime, timedelta

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message
from aiogram.utils.markdown import html_decoration as hd

import config
from database import get_member, get_push_goals, save_push_goal
from utils.formatting import build_push_goal_text
from utils.keyboards import (
    change_push_goal_keyboard,
    confirm_notify_keyboard,
    confirm_push_goal_keyboard,
    launch_push_confirm_keyboard,
    notify_undecided_keyboard,
    push_goal_keyboard,
)
from utils.permissions import can_launch_push_goal

from .common import (
    CLAN_SHORT,
    MINTOP_HINT,
    _clan_of,
    _goal_label,
    _is_push_player,
    _launch_lock,
    _norms,
    _parse_chosen_at,
    _target_hint,
)
from .control import GOAL_LABELS, PUSH_CLANS, fmt_num, get_push_minimums, get_season_start
from .services import (
    get_undecided_members,
    launch_push_vote,
    notify_clan_news,
    notify_undecided_users,
)

router = Router()


# ─── 1. ТЕКСТОВАЯ КНОПКА МЕНЮ: ВЫБОР ЦЕЛИ ИЛИ АДМИН-ОПРОС ─────────────────────

@router.message(F.text == "🎯 Выбрать цель пуша")
async def start_push_goal(message: Message):
    user_id = message.from_user.id
    member = await get_member(user_id)

    if member and can_launch_push_goal(member):
        await message.answer(
            "⚠️ Ты авторизован как администратор.\n"
            "Хочешь запустить выбор цели сезона для Основы и Академии?",
            reply_markup=launch_push_confirm_keyboard(),
        )
        return

    if not _is_push_player(member):
        await message.answer("⛔ Данная функция доступна только для участников Основы и Академии.")
        return

    clan = _clan_of(member)
    mins = await get_push_minimums(clan)
    X = mins["top_trophies"]

    goals = await get_push_goals()
    user_vote = next((g for g in goals if int(g["user_id"]) == user_id), None)

    if not user_vote:
        await message.answer(
            build_push_goal_text(clan, _norms(clan)),
            parse_mode="HTML",
            reply_markup=push_goal_keyboard(),
        )
        return

    deadline_days = getattr(config, "PUSH_CHANGE_DEADLINE_DAYS", 2)
    current_goal_str = "🏆 Трофеи" if user_vote["goal"] == "trophies" else "🏅 Лига"
    target_hint = _target_hint(clan, user_vote["goal"], mins)

    chosen_time = _parse_chosen_at(user_vote.get("chosen_at"))
    if chosen_time:
        end_time = chosen_time + timedelta(days=deadline_days)
        now = datetime.now()
        if end_time > now:
            diff = end_time - now
            hours, remainder = divmod(int(diff.total_seconds()), 3600)
            minutes, _ = divmod(remainder, 60)
            await message.answer(
                f"📊 Ваш выбор: {current_goal_str} \n"
                f"🎯 Твоя норма на сезон (при текущем ТОП-1 = {fmt_num(X)} 🏆): \n{target_hint}\n\n"
                f"⏱ До фиксации цели осталось: ⌛ {hours}ч {minutes}м \n"
                f"{MINTOP_HINT}\n"
                f"Вы можете изменить решение, если передумали 👇",
                parse_mode="HTML",
                reply_markup=change_push_goal_keyboard(),
            )
        else:
            await message.answer(
                f"🔒 Ваш выбор окончательно зафиксирован! \n"
                f"Выбранная цель: {current_goal_str} \n"
                f"🎯 Твоя норма на сезон (при текущем ТОП-1 = {fmt_num(X)} 🏆): \n{target_hint}\n\n"
                f"{MINTOP_HINT}\n"
                f" Лимит времени исчерпан. Удачи в пуше! ",
                parse_mode="HTML",
            )
    else:
        await message.answer(
            f"✅ Ваш выбор уже сохранен: {current_goal_str} \n{MINTOP_HINT}",
            parse_mode="HTML",
        )


# ─── 2. ИНЛАЙН-КНОПКИ ГОЛОСОВАНИЯ ИГРОКА ──────────────────────────────────────

@router.callback_query(F.data.startswith("push_goal:") & (F.data != "push_goal:back"))
async def choose_goal(call: CallbackQuery):
    goal = call.data.split(":")[1]
    if goal not in GOAL_LABELS:
        await call.answer("Неизвестная цель", show_alert=True)
        return
    await call.message.edit_text(
        f"Ты выбрал: {_goal_label(goal)} \n\nПодтверди выбор:",
        parse_mode="HTML",
        reply_markup=confirm_push_goal_keyboard(goal),
    )
    await call.answer()


@router.callback_query(F.data.startswith("push_confirm:"))
async def confirm_goal(call: CallbackQuery):
    goal = call.data.split(":")[1]
    if goal not in GOAL_LABELS:
        await call.answer("Неизвестная цель", show_alert=True)
        return
    member = await get_member(call.from_user.id)
    if not _is_push_player(member):
        await call.answer(
            "⛔ Опрос доступен только зарегистрированным игрокам Основы и Академии.",
            show_alert=True,
        )
        return
    ok = await save_push_goal(call.from_user.id, goal)
    if not ok:
        await call.answer(
            "⛔ Время вышло! Ты уже не можешь изменить выбор (прошло 48 часов).",
            show_alert=True,
        )
        return
    await call.message.edit_text(
        f"✅ Твой выбор сохранён: {_goal_label(goal)} \n\n"
        "Изменить его можно в любой момент в течение 2 дней (48 часов).\n\n"
        f"{MINTOP_HINT}",
        parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data == "push_goal:back")
async def back_to_goal(call: CallbackQuery):
    member = await get_member(call.from_user.id)
    clan = _clan_of(member) if _is_push_player(member) else "squad"
    await call.message.edit_text(
        build_push_goal_text(clan, _norms(clan)),
        parse_mode="HTML",
        reply_markup=push_goal_keyboard(),
    )
    await call.answer()


# ─── 3. АДМИН-ОПОВЕЩЕНИЯ И ЗАПУСКИ ────────────────────────────────────────────

@router.message(F.text == "🎯 Запустить определение цели")
@router.message(Command("EventStarted", "eventstarted", ignore_case=True))
async def ask_launch_push(message: Message):
    """Подтверждение запуска опроса (кнопка папки или команда /EventStarted)."""
    member = await get_member(message.from_user.id)
    if not member or not can_launch_push_goal(member):
        await message.answer("⛔ Нет прав.")
        return
    await message.answer(
        "⚠️ Ты авторизован как администратор.\n"
        "Хочешь запустить выбор цели сезона для Основы и Академии?",
        reply_markup=launch_push_confirm_keyboard(),
    )


@router.callback_query(F.data == "launch_push:yes")
async def launch_push_yes(call: CallbackQuery, bot: Bot):
    member = await get_member(call.from_user.id)
    if not member or not can_launch_push_goal(member):
        await call.answer("⛔ Нет прав.", show_alert=True)
        return
    if _launch_lock.locked():
        await call.answer("⏳ Рассылка уже идёт, подожди.", show_alert=True)
        return
    async with _launch_lock:
        await call.answer("🚀 Запускаю...")
        try:
            await call.message.edit_text(
                "⏳ Рассылаю анкеты игрокам Основы и Академии и фиксирую стартовые трофеи сезона...\n"
                "Это может занять до минуты."
            )
        except Exception:
            pass

        sent = await launch_push_vote(bot)
        season_blocks = []
        for clan in PUSH_CLANS:
            snapshot = await get_season_start(clan)
            fresh = False
            try:
                fresh = datetime.now() - datetime.fromisoformat(str(snapshot.get("started_iso"))) < timedelta(minutes=2)
            except Exception:
                fresh = False
            if fresh:
                season_blocks.append(
                    f"✅ Старт зафиксирован ({CLAN_SHORT.get(clan, clan)}): "
                    f"{hd.quote(str(snapshot.get('started_at')))} , "
                    f"игроков записано: {snapshot.get('total', 0)}, из API: {snapshot.get('from_api', 0)}"
                )
            else:
                season_blocks.append(
                    f"⚠️ Старт ({CLAN_SHORT.get(clan, clan)}) зафиксировать не удалось — "
                    f"проверь логи и запусти /start_season."
                )
        sent_line = " · ".join(
            f"{CLAN_SHORT.get(clan, clan)}: {sent.get(clan, 0)}" for clan in PUSH_CLANS
        )
        await call.message.edit_text(
            f"📢 Голосование запущено: анкета доставлена — {sent_line}.\n\n"
            + "\n".join(season_blocks)
            + "\n\nПрогресс — в «📊 Список кто что пушит», нормы — /MinTop.",
            parse_mode="HTML",
        )


@router.callback_query(F.data == "launch_push:no")
async def launch_push_no(call: CallbackQuery):
    await call.message.edit_text("❌ Отменено.")
    await call.answer()


@router.message(F.text == "❓ Кто не определился с пушем")
async def undecided_list(message: Message):
    member = await get_member(message.from_user.id)
    if not member or not can_launch_push_goal(member):
        await message.answer("⛔ Нет прав.")
        return
    undecided = await get_undecided_members()
    if not undecided:
        await message.answer("✅ Все игроки основы и академии успешно выбрали цели!")
        return
    by_clan: dict[str, list] = {}
    for u in undecided:
        by_clan.setdefault(u.get("clan") or "squad", []).append(u)
    chunks = []
    for clan in PUSH_CLANS:
        clan_members = by_clan.get(clan)
        if not clan_members:
            continue
        text = f" ❗ Не определились ({CLAN_SHORT.get(clan, clan)}): \n\n"
        for u in clan_members:
            raw_nick = u.get("game_nick") or u.get("username") or str(u["user_id"])
            text += f"• {hd.quote(str(raw_nick))}\n"
        chunks.append(text)
    await message.answer("\n".join(chunks), reply_markup=notify_undecided_keyboard())


@router.callback_query(F.data == "undecided:notify")
async def undecided_notify_confirm(call: CallbackQuery):
    member = await get_member(call.from_user.id)
    if not member or member.get("role") == "member":
        await call.answer("⛔ Нет прав.", show_alert=True)
        return
    await call.message.edit_text(
        "⚠️ Вы уверены, что хотите отправить список должников в новостные топики кланов?",
        reply_markup=confirm_notify_keyboard(),
    )
    await call.answer()


@router.callback_query(F.data == "notify:confirm")
async def notify_send(call: CallbackQuery, bot: Bot):
    member = await get_member(call.from_user.id)
    if not member or member.get("role") == "member":
        await call.answer("⛔ Нет прав.", show_alert=True)
        return
    await call.answer()
    await call.message.edit_text("⏳ Отправка уведомлений...")
    await notify_undecided_users(bot)
    await notify_clan_news(bot)
    await call.message.edit_text("📢 Оповещение успешно отправлено в ЛС и новости кланов.")


@router.callback_query(F.data == "notify:cancel")
async def notify_cancel(call: CallbackQuery):
    await call.message.edit_text("❌ Отменено.")
    await call.answer()


@router.callback_query(F.data == "undecided:back")
async def undecided_back(call: CallbackQuery):
    try:
        await call.message.delete()
    except Exception:
        await call.message.edit_text("❌ Окно закрыто.")
    await call.answer()
