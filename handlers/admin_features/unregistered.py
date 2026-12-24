"""Отчёты по незарегистрированным участникам («👤 Участники без ников» и /whoisntRegistr)."""
import html as html_lib
import logging
import re

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import Message
from aiogram.utils.markdown import html_decoration as hd

from config import (
    ADMIN_CHAT_ID,
    CLAN_DISPLAY,
    CLAN_HEADER_EMOJI,
    OWNER_IDS,
    is_hidden_tester,
)
from database import get_all_members, get_member, get_unregistered_members
from utils.permissions import get_admin_rights_from_file, is_any_admin, is_top_admin

logger = logging.getLogger(__name__)
router = Router()

_PLAIN_TAG_RE = re.compile(r"<[^>]+>")


def _file_rights(user_id: int) -> dict:
    """Права из admins.txt; строка с ролью `member` админом не считается."""
    rights = get_admin_rights_from_file(user_id) or {}
    role = str(rights.get("role") or "").strip().lower()
    return rights if role and role != "member" else {}


def _is_owner(user_id: int) -> bool:
    try:
        return int(user_id) in (OWNER_IDS or ())
    except (TypeError, ValueError):
        return False


async def _is_any_admin_user(user_id: int) -> bool:
    """Админ = владелец, скрытый тестер, запись в admins.txt (не member) или роль в БД."""
    if _is_owner(user_id) or is_hidden_tester(user_id):
        return True
    if _file_rights(user_id):
        return True
    member = await get_member(user_id)
    return bool(member and is_any_admin(member))


async def _admin_scope(user_id: int) -> tuple[bool, str | None]:
    """(видит все кланы, свой клан) — роль берётся и из БД, и из admins.txt."""
    member = await get_member(user_id) or {}
    rights = _file_rights(user_id)
    broad = (
        _is_owner(user_id)
        or is_hidden_tester(user_id)
        or is_top_admin(member)
        or is_top_admin(rights)
    )
    return broad, (member.get("clan") or rights.get("clan"))


def _strip_html(text: str) -> str:
    """Аварийный plain-text вариант, если Telegram отверг HTML-разметку."""
    return html_lib.unescape(_PLAIN_TAG_RE.sub("", str(text or "")))


def _format_unregistered_line(m: dict) -> str:
    raw_name = m.get("first_name") or m.get("username") or "Игрок"
    uname = m.get("username")
    uname_part = f" (@{hd.quote(str(uname))})" if uname else ""
    try:
        uid = int(m.get("user_id"))
    except (TypeError, ValueError):
        uid = 0
    if uid <= 0:
        return f"• {hd.quote(str(raw_name))}{uname_part} — <code>ID неизвестен</code>"
    link = f'<a href="tg://user?id={uid}">{hd.quote(str(raw_name))}</a>'
    return f"• {link}{uname_part} — <code>{uid}</code>"


async def _send_html_chunks(message: Message, lines: list[str], header_cont: str) -> None:
    chunks = []
    current = ""
    for line in lines:
        addition = ("\n" if current else "") + line
        if current and len(current) + len(addition) > 3800:
            chunks.append(current)
            current = f"{header_cont}\n{line}"
        else:
            current += addition
    if current:
        chunks.append(current)
    for chunk in chunks:
        try:
            await message.answer(chunk, parse_mode="HTML", disable_web_page_preview=True)
        except TelegramBadRequest:
            logger.exception("Не удалось отправить HTML-чанк, отправляю как текст")
            await message.answer(_strip_html(chunk)[:4000], disable_web_page_preview=True)
        except Exception:
            logger.exception("Не удалось отправить чанк отчёта")


@router.message(F.text == "👤 Участники без ников")
async def unregistered_list(message: Message, bot: Bot):
    if not message.from_user or not await _is_any_admin_user(message.from_user.id):
        await message.answer("⛔ Нет прав.")
        return
    broad, own_clan = await _admin_scope(message.from_user.id)
    clan_to_search = None if broad else own_clan
    purge_note = ""
    try:
        from handlers.chat_events import purge_ghost_members
        purged = await purge_ghost_members(bot, clan_to_search)
        if purged.get("removed") or purged.get("moved"):
            purge_note = (
                f"🧹 Убрано призраков: {len(purged.get('removed') or [])}"
                + (f"; уточнён клан: {len(purged.get('moved') or [])}" if purged.get("moved") else "")
                + "\n"
            )
    except Exception as e:
        logger.error(f"purge_ghost_members error in unregistered_list: {e}")
        purge_note = "⚠️ Чистка призраков не удалась, список может быть неполным.\n"
    members = await get_unregistered_members(clan_to_search)
    if not members:
        await message.answer(f"{purge_note}✅ Все участники в чатах зарегистрированы!".strip())
        return
    clan_title = CLAN_DISPLAY.get(clan_to_search, "Все кланы") if clan_to_search else "Все кланы"
    lines = [f"<b>Участники без игрового ника ({hd.quote(str(clan_title))}):</b>\n"]
    if purge_note:
        lines.append(purge_note.rstrip())
    for m in members:
        captured_clan = CLAN_DISPLAY.get(m.get("clan"), "Не определен")
        lines.append(f"{_format_unregistered_line(m)} — {hd.quote(str(captured_clan))}")
    await _send_html_chunks(message, lines, "<i>Участники без игрового ника (продолжение):</i>")


def _is_admin_chat(chat_id) -> bool:
    """True — сообщение пришло в чат администрации (ADMIN_CHAT_ID)."""
    if not ADMIN_CHAT_ID:
        return False
    try:
        return int(chat_id) == int(ADMIN_CHAT_ID)
    except (TypeError, ValueError):
        return False


def _is_registered_row(m: dict) -> bool:
    """Зарегистрирован = флаг registered=1 И есть игровой ник."""
    try:
        flag = int(m.get("registered") or 0)
    except (TypeError, ValueError):
        flag = 0
    return flag == 1 and bool(str(m.get("game_nick") or "").strip())


@router.message(Command(commands=["whoisntRegistr", "whoisntregistr", "who_isnt_registr"], ignore_case=True))
async def cmd_who_isnt_registr(message: Message, bot: Bot):
    """Список участников, которые реально есть в чатах сети, но не зарегистрированы в боте."""
    if not message.from_user:
        return
    is_private = message.chat.type == "private"
    is_admin_chat = _is_admin_chat(message.chat.id)
    if not is_private and not is_admin_chat:
        return

    if not await _is_any_admin_user(message.from_user.id):
        if is_private:
            await message.answer("⛔ Команда доступна только администрации.")
        return

    status_msg = await message.answer("⏳ Проверяю чаты сети и чищу лишних из базы...")

    purge_failed = False
    purged = {"removed": [], "moved": [], "unknown": 0}
    try:
        from handlers.chat_events import purge_ghost_members
        purged = await purge_ghost_members(bot, clan=None) or purged
    except Exception:
        logger.exception("/whoisntRegistr: purge_ghost_members error")
        purge_failed = True

    try:
        all_db = await get_all_members()
    except Exception:
        logger.exception("/whoisntRegistr: не удалось прочитать members")
        all_db = None
    finally:
        try:
            await status_msg.delete()
        except Exception:
            pass

    if all_db is None:
        await message.answer("⚠️ Не удалось прочитать базу участников. Попробуй ещё раз позже.")
        return

    unregistered = [m for m in all_db if m.get("user_id") and not _is_registered_row(m)]

    lines = ["<b>📋 Есть в чатах, но не зарегистрированы в боте</b>"]
    if purge_failed:
        lines.append("⚠️ Чистка призраков не удалась — в списке могут быть уже вышедшие.")
    note_parts = []
    if purged.get("removed"):
        note_parts.append(f"удалено лишних (нет в чатах): {len(purged['removed'])}")
    if purged.get("moved"):
        note_parts.append(f"уточнён клан: {len(purged['moved'])}")
    if note_parts:
        lines.append(f"🧹 {', '.join(note_parts)}")
    if purged.get("unknown"):
        lines.append(f"⚠️ Не удалось проверить в Telegram: {purged['unknown']}")
    lines.append("")

    if not unregistered:
        lines.append("✅ Все участники, находящиеся в чатах кланов, зарегистрированы!")
        await _send_html_chunks(message, lines, lines[0])
        return

    by_clan: dict[str, list[dict]] = {}
    for m in unregistered:
        key = m.get("clan") or "_other"
        by_clan.setdefault(key, []).append(m)

    ordered_keys = [k for k in ("squad", "academy", "events") if k in by_clan]
    for k in by_clan:
        if k not in ordered_keys:
            ordered_keys.append(k)

    for key in ordered_keys:
        group = sorted(
            by_clan[key],
            key=lambda m: str(m.get("first_name") or m.get("username") or "").lower(),
        )
        if key in CLAN_DISPLAY:
            emoji = (CLAN_HEADER_EMOJI or {}).get(key, "🏰")
            title = f"{emoji} {CLAN_DISPLAY[key]}"
        else:
            title = "❓ Клан не определён"
        lines.append(f"<b>{hd.quote(str(title))} ({len(group)}):</b>")
        for m in group:
            lines.append(_format_unregistered_line(m))
        lines.append("")

    lines.append(f"Всего незарегистрированных в чатах: <b>{len(unregistered)}</b>")
    await _send_html_chunks(message, lines, "<i>Незарегистрированные участники (продолжение):</i>")
