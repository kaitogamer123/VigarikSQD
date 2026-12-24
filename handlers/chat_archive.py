"""Архив ушедших участников (old_memb.db), чистка призраков и восстановление профилей."""
import asyncio
import logging
import time
from datetime import datetime, timedelta

import aiosqlite
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, User
from aiogram.utils.markdown import html_decoration as hd

from config import CLAN_CHATS, OWNER_IDS
from database import DB_PATH, add_push_pending, get_all_members, get_member, remove_member, upsert_member
from league.league_db import get_user_league, handle_clan_departure
from services.api_service import get_player_profile
from utils.permissions import get_admin_rights_from_file
from utils.roster_sync import sync_roster_msg

logger = logging.getLogger(__name__)
router = Router()

OLD_MEMB_DB = "old_memb.db"
PROTECTED_ROLES = {"president", "grand_vice", "grand_vice_president", "vice", "vice_president"}
CLEANUP_EVERY = timedelta(hours=23)
MAX_DEPARTED_SHARE = 0.4
MAX_UNKNOWN_SHARE = 0.3

_old_db_ready = False
_dm_failed_at: dict = {}
_bg_tasks: set = set()


# ─── old_memb.db — хранилище (идемпотентные миграции) ─────────────────────────

async def _connect_old() -> aiosqlite.Connection:
    global _old_db_ready
    db = await aiosqlite.connect(OLD_MEMB_DB, timeout=20.0)
    db.row_factory = aiosqlite.Row
    if not _old_db_ready:
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS old_members (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                last_name TEXT,
                game_nick TEXT,
                player_tag TEXT,
                trophies INTEGER DEFAULT 0,
                clan TEXT,
                role TEXT,
                left_at TEXT DEFAULT (datetime('now')),
                left_reason TEXT
            )
            """
        )
        await db.execute(
            "CREATE TABLE IF NOT EXISTS old_memb_meta (key TEXT PRIMARY KEY, value TEXT)"
        )
        async with db.execute("PRAGMA table_info(old_members)") as cur:
            cols = {r["name"] for r in await cur.fetchall()}
        for col, ddl in (
            ("restored_clan", "ALTER TABLE old_members ADD COLUMN restored_clan TEXT"),
            ("pending_confirm", "ALTER TABLE old_members ADD COLUMN pending_confirm INTEGER DEFAULT 0"),
        ):
            if col not in cols:
                await db.execute(ddl)
        await db.commit()
        _old_db_ready = True
    return db


async def get_old_member(user_id: int) -> dict | None:
    db = await _connect_old()
    try:
        async with db.execute("SELECT * FROM old_members WHERE user_id = ?", (user_id,)) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None
    finally:
        await db.close()


async def archive_old_member(member: dict, reason: str) -> None:
    db = await _connect_old()
    try:
        await db.execute(
            """
            INSERT OR REPLACE INTO old_members
                (user_id, username, first_name, last_name, game_nick, player_tag,
                 trophies, clan, role, left_at, left_reason, restored_clan, pending_confirm)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), ?, NULL, 0)
            """,
            (
                member.get("user_id"), member.get("username"), member.get("first_name"),
                member.get("last_name"), member.get("game_nick"), member.get("player_tag"),
                member.get("trophies") or 0, member.get("clan"), member.get("role"), reason,
            ),
        )
        await db.commit()
    finally:
        await db.close()


async def delete_old_member(user_id: int) -> None:
    db = await _connect_old()
    try:
        await db.execute("DELETE FROM old_members WHERE user_id = ?", (user_id,))
        await db.commit()
    finally:
        await db.close()


async def _mark_old_pending(user_id: int, clan: str) -> None:
    db = await _connect_old()
    try:
        await db.execute(
            "UPDATE old_members SET pending_confirm = 1, restored_clan = ? WHERE user_id = ?",
            (clan, user_id),
        )
        await db.commit()
    finally:
        await db.close()


async def _meta_get(key: str) -> str | None:
    db = await _connect_old()
    try:
        async with db.execute("SELECT value FROM old_memb_meta WHERE key = ?", (key,)) as cur:
            row = await cur.fetchone()
            return row["value"] if row else None
    finally:
        await db.close()


async def _meta_set(key: str, value: str) -> None:
    db = await _connect_old()
    try:
        await db.execute("INSERT OR REPLACE INTO old_memb_meta (key, value) VALUES (?, ?)", (key, value))
        await db.commit()
    finally:
        await db.close()


# ─── Архивация / удаление и проверка присутствия ──────────────────────────────

def _is_registered(member: dict) -> bool:
    if not member or not member.get("player_tag"):
        return False
    return member.get("registered") == 1 or bool(member.get("game_nick"))


async def drop_departed_member(member: dict, reason: str) -> str:
    """Незарегистрированного удаляет, зарегистрированного переносит в old_memb."""
    user_id = int(member["user_id"])
    if _is_registered(member):
        await archive_old_member(member, reason)
        await remove_member(user_id)
        return "archived"
    await remove_member(user_id)
    return "deleted"


def _is_protected(member: dict) -> bool:
    try:
        uid = int(member.get("user_id") or 0)
    except (TypeError, ValueError):
        return True
    if uid <= 0 or uid in OWNER_IDS:
        return True
    try:
        if get_admin_rights_from_file(uid) is not None:
            return True
    except Exception:
        return True
    return str(member.get("role") or "").strip().lower() in PROTECTED_ROLES


async def _in_chat(bot: Bot, chat_id: int, user_id: int):
    """True — в чате, False — нет, None — Telegram не смог ответить."""
    try:
        cm = await bot.get_chat_member(chat_id, user_id)
    except TelegramBadRequest as e:
        text = str(e).lower()
        if (
            "user not found" in text
            or "member not found" in text
            or "participant_id_invalid" in text
            or "user_not_participant" in text
        ):
            return False
        return None
    except Exception:
        return None
    status = getattr(cm, "status", "")
    if status in ("creator", "administrator", "member"):
        return True
    if status == "restricted":
        return bool(getattr(cm, "is_member", True))
    return False


async def _presence_in_network(bot: Bot, user_id: int, home_clan: str = None, exclude_chat_id: int = None):
    chats = []
    if home_clan and home_clan in CLAN_CHATS:
        chats.append(CLAN_CHATS[home_clan]["chat_id"])
    for data in CLAN_CHATS.values():
        if data["chat_id"] not in chats:
            chats.append(data["chat_id"])
    unknown = False
    for chat_id in chats:
        if exclude_chat_id is not None and chat_id == exclude_chat_id:
            continue
        res = await _in_chat(bot, chat_id, user_id)
        if res is True:
            return True
        if res is None:
            unknown = True
    return None if unknown else False


# ─── Чистка призраков ─────────────────────────────────────────────────────────

async def purge_ghost_members(bot: Bot, clan: str = None) -> dict:
    """Чистит базу от незарегистрированных, которых нет в чатах сети."""
    result = {"removed": [], "moved": [], "unknown": 0}
    try:
        members = await get_all_members()
    except Exception:
        logger.exception("ghost purge: не удалось прочитать members")
        return result

    for m in members:
        if not m.get("user_id") or m.get("registered") == 1 or _is_protected(m):
            continue
        if clan is not None and m.get("clan") != clan:
            continue
        uid = int(m["user_id"])
        try:
            present = await _presence_in_network(bot, uid, home_clan=m.get("clan"))
            if present is None:
                result["unknown"] += 1
            elif present is False:
                await remove_member(uid)
                result["removed"].append(m)
            else:
                home = m.get("clan")
                home_chat = (CLAN_CHATS.get(home) or {}).get("chat_id") if home else None
                if home_chat is not None and await _in_chat(bot, home_chat, uid) is False:
                    for key, data in CLAN_CHATS.items():
                        if await _in_chat(bot, data["chat_id"], uid) is True:
                            await upsert_member(user_id=uid, clan=key, registered=0)
                            result["moved"].append(m)
                            break
        except Exception:
            logger.exception(f"ghost purge: ошибка на ID {uid}")
        await asyncio.sleep(0.1)

    if result["removed"] or result["moved"]:
        logger.info(
            f"ghost purge ({clan or 'все кланы'}): удалено {len(result['removed'])}, "
            f"перенесено {len(result['moved'])}, без ответа {result['unknown']}"
        )
    return result


# ─── Восстановление из old_memb ───────────────────────────────────────────────

def _restored_role(role: str) -> str:
    r = str(role or "member").strip().lower()
    return r if r in ("veteran", "helper") else "member"


def _fmt_tag(tag: str) -> str:
    clean = str(tag or "").strip().upper().replace("#", "")
    return f"#{clean}" if clean else "—"


async def try_restore_old_member(bot: Bot, user: User, clan: str) -> bool:
    """Если игрок есть в old_memb — восстанавливает профиль и просит подтвердить."""
    old = await get_old_member(user.id)
    if not old or not old.get("player_tag"):
        return False

    last_fail = _dm_failed_at.get(user.id)
    if last_fail and time.time() - last_fail < 3600:
        return False

    profile = await get_player_profile(old["player_tag"])
    if profile:
        nick = profile.get("name") or old.get("game_nick") or "Игрок"
        trophies = int(profile.get("trophies") or 0)
        note = ""
    else:
        nick = old.get("game_nick") or "Игрок"
        trophies = int(old.get("trophies") or 0)
        note = "\n\n⚠️ Brawl Stars API сейчас недоступен — показан последний известный ник."

    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Да", callback_data=f"oldm:yes:{user.id}"),
        InlineKeyboardButton(text="❌ Нет", callback_data=f"oldm:no:{user.id}"),
    ]])
    text = (
        "👋 Давно не виделись, подтверди пожалуйста что это твой аккаунт :)\n\n"
        f"🎮 Ник: {hd.bold(hd.quote(str(nick)))}\n"
        f"🏷 Тег: {hd.code(hd.quote(_fmt_tag(old['player_tag'])))}"
        f"{note}"
    )
    try:
        await bot.send_message(user.id, text, parse_mode="HTML", reply_markup=kb)
    except Exception as e:
        _dm_failed_at[user.id] = time.time()
        logger.info(f"old_memb: не удалось написать в ЛС {user.id}: {e}")
        return False
    _dm_failed_at.pop(user.id, None)

    fields = dict(
        user_id=user.id,
        first_name=user.first_name,
        last_name=user.last_name,
        game_nick=nick,
        player_tag=str(old["player_tag"]).strip().upper(),
        trophies=trophies,
        clan=clan,
        role=_restored_role(old.get("role")),
        registered=1,
    )
    try:
        await upsert_member(username=user.username, **fields)
    except Exception as e:
        logger.warning(f"old_memb: restore {user.id} с username упал ({e}), повтор без username")
        try:
            await upsert_member(username=None, **fields)
        except Exception:
            logger.exception(f"old_memb: не удалось восстановить {user.id}")
            return True

    try:
        await _mark_old_pending(user.id, clan)
    except Exception:
        logger.exception("old_memb: не удалось пометить ожидание подтверждения")
    logger.info(f"old_memb: профиль {user.id} восстановлен, ждём подтверждения ({nick} {old['player_tag']})")
    return True


async def _reset_member_to_unregistered(user_id: int) -> None:
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        await db.execute(
            "UPDATE members SET game_nick = NULL, player_tag = NULL, trophies = 0, "
            "registered = 0, role = 'member', updated_at = datetime('now') WHERE user_id = ?",
            (user_id,),
        )
        await db.commit()


@router.callback_query(F.data.startswith("oldm:"))
async def on_old_member_answer(call: CallbackQuery, bot: Bot):
    try:
        _, action, uid_raw = call.data.split(":")
        uid = int(uid_raw)
    except ValueError:
        await call.answer("Некорректная кнопка", show_alert=True)
        return
    if call.from_user.id != uid:
        await call.answer("Эта кнопка не для тебя", show_alert=True)
        return

    old = await get_old_member(uid)
    if not old:
        await call.answer("Уже обработано")
        try:
            await call.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        return

    member = await get_member(uid)
    clan = (member or {}).get("clan") or old.get("restored_clan") or old.get("clan")

    if action == "yes":
        if not member or not member.get("player_tag"):
            try:
                await upsert_member(
                    user_id=uid, username=call.from_user.username,
                    first_name=call.from_user.first_name, last_name=call.from_user.last_name,
                    game_nick=old.get("game_nick"), player_tag=old.get("player_tag"),
                    trophies=old.get("trophies") or 0, clan=clan,
                    role=_restored_role(old.get("role")), registered=1,
                )
            except Exception:
                logger.exception(f"old_memb: не удалось досоздать профиль {uid}")
                await call.answer("Не удалось восстановить профиль, напиши /start", show_alert=True)
                return
        await delete_old_member(uid)
        await call.answer("Подтверждено ✅")
        try:
            await call.message.edit_text(
                "✅ Спасибо, аккаунт подтверждён! С возвращением 🎉\nНапиши /start, чтобы открыть меню.",
                reply_markup=None,
            )
        except Exception:
            pass
    elif action == "no":
        await delete_old_member(uid)
        if member:
            await _reset_member_to_unregistered(uid)
            try:
                await add_push_pending(uid)
            except Exception:
                pass
        await call.answer("Старая запись удалена")
        try:
            await call.message.edit_text(
                "🗑 Понял, старая запись удалена.\n\n"
                "Пройди регистрацию заново: нажми /start и введи свой игровой тег Brawl Stars.",
                reply_markup=None,
            )
        except Exception:
            pass
    else:
        await call.answer("Неизвестное действие", show_alert=True)
        return

    if clan:
        try:
            await sync_roster_msg(bot, clan)
        except Exception as e:
            logger.error(f"Roster sync error after old_memb answer: {e}")


# ─── Ежедневная сверка ушедших ────────────────────────────────────────────────

async def run_departed_cleanup(bot: Bot) -> dict:
    """Сверяет members с чатами сети: ушедших удаляет / переносит в old_memb."""
    stats = {"checked": 0, "deleted": 0, "archived": 0, "skipped": 0, "aborted": False}
    members = await get_all_members()

    candidates = [m for m in members if m.get("user_id") and not _is_protected(m)]
    departed, unknown = [], 0
    for m in candidates:
        res = await _presence_in_network(bot, int(m["user_id"]), home_clan=m.get("clan"))
        stats["checked"] += 1
        if res is False:
            departed.append(m)
        elif res is None:
            unknown += 1
        await asyncio.sleep(0.1)

    checked = stats["checked"]
    reg_checked = sum(1 for m in candidates if _is_registered(m))
    reg_departed = [m for m in departed if _is_registered(m)]
    if checked >= 10 and unknown > checked * MAX_UNKNOWN_SHARE:
        stats["aborted"] = True
        logger.error(f"old_memb cleanup ОТМЕНЁН: Telegram не ответил по {unknown} из {checked}")
        return stats
    if reg_checked >= 10 and len(reg_departed) > reg_checked * MAX_DEPARTED_SHARE:
        stats["aborted"] = True
        logger.error(
            f"old_memb cleanup (зарегистрированные) ОТМЕНЁН: проверено {reg_checked}, "
            f"ушедших {len(reg_departed)}, неизвестно {unknown}"
        )
        try:
            from utils.admin_logger import log_admin_action
            await log_admin_action(
                bot=bot, admin_id=0, admin_name="Система Контроля",
                action_text=(
                    f"⚠️ Ежедневная чистка зарегистрированных ОТМЕНЕНА как подозрительная: "
                    f"проверено {reg_checked}, «ушедших» {len(reg_departed)}, без ответа Telegram {unknown}. "
                    f"Проверь, что бот админ во всех чатах сети."
                ),
                clan_key="main_admin",
            )
        except Exception:
            pass
        departed = [m for m in departed if not _is_registered(m)]

    touched_clans, archived_names = set(), []
    for m in departed:
        uid = int(m["user_id"])
        try:
            composition = get_user_league(uid)
            if composition:
                if int(composition["leader_id"]) == uid:
                    stats["skipped"] += 1
                    continue
                result = handle_clan_departure(
                    uid, reason="telegram", old_clan=m.get("clan"), player_tag=m.get("player_tag")
                )
                if result.get("action") == "leadership_pending":
                    stats["skipped"] += 1
                    continue
                if result.get("action") == "member_removed" and result.get("revoked"):
                    try:
                        await bot.send_message(
                            result["leader_id"],
                            f"⚠️ Состав «{result['league_name']}» потерял верификацию: "
                            f"осталось {result['remaining']}/4 участников (нужно минимум 3). "
                            f"Добейте состав и подайте заявку заново.",
                        )
                    except Exception:
                        pass
            outcome = await drop_departed_member(m, reason="daily_check")
            stats["archived" if outcome == "archived" else "deleted"] += 1
            if outcome == "archived":
                archived_names.append(f"{m.get('game_nick') or '?'} ({m.get('player_tag')})")
            if m.get("clan"):
                touched_clans.add(m["clan"])
        except Exception:
            logger.exception(f"old_memb cleanup: ошибка на ID {uid}")
            stats["skipped"] += 1

    for clan in touched_clans:
        try:
            await sync_roster_msg(bot, clan)
        except Exception as e:
            logger.error(f"Roster sync error after cleanup ({clan}): {e}")

    if stats["archived"] or stats["deleted"]:
        lines = [
            "🧹 Ежедневная чистка участников:",
            f"• удалено незарегистрированных: {stats['deleted']}",
            f"• перенесено в old_memb: {stats['archived']}",
        ]
        if archived_names:
            shown = archived_names[:15]
            lines.append(
                "В old_memb: "
                + ", ".join(hd.quote(n) for n in shown)
                + (f" и ещё {len(archived_names) - len(shown)}" if len(archived_names) > len(shown) else "")
            )
        try:
            from utils.admin_logger import log_admin_action
            await log_admin_action(
                bot=bot, admin_id=0, admin_name="Система Контроля",
                action_text="\n".join(lines), clan_key="main_admin",
            )
        except Exception:
            pass
    logger.info(f"old_memb cleanup: {stats}")
    return stats


async def old_members_daily_task(bot: Bot) -> None:
    """Раз в сутки (с учётом перезапусков бота — время хранится в old_memb.db)."""
    await asyncio.sleep(90)
    while True:
        try:
            last_raw = await _meta_get("last_cleanup")
            due = True
            if last_raw:
                try:
                    due = datetime.now() - datetime.fromisoformat(last_raw) >= CLEANUP_EVERY
                except ValueError:
                    due = True
            if due:
                await run_departed_cleanup(bot)
                await _meta_set("last_cleanup", datetime.now().isoformat(timespec="seconds"))
        except Exception:
            logger.exception("old_memb daily task error")
        await asyncio.sleep(3600)


@router.startup()
async def _launch_old_members_task(bot: Bot):
    """Запуск суточной задачи вместе с ботом."""
    task = asyncio.create_task(old_members_daily_task(bot))
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)
