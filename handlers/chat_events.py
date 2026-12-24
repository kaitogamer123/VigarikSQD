"""Обработчик событий в клановых чатах (вход, выход, сбор участников).

Архив ушедших (`old_memb.db`), чистка призраков и восстановление профилей
вынесены в `handlers/chat_archive.py` и ре-экспортируются отсюда.
"""
import logging

import aiosqlite
from aiogram import Bot, F, Router
from aiogram.types import ChatMemberUpdated, Message, User
from aiogram.utils.markdown import html_decoration as hd

from config import CLAN_CHATS, CLAN_DISPLAY, CLAN_TAGS
from database import DB_PATH, add_push_pending, get_member, upsert_member
from handlers.chat_archive import (
    OLD_MEMB_DB,
    _in_chat,
    _presence_in_network,
    archive_old_member,
    delete_old_member,
    drop_departed_member,
    get_old_member,
    old_members_daily_task,
    purge_ghost_members,
    router as archive_router,
    run_departed_cleanup,
    try_restore_old_member,
)
from handlers.clan_conflicts import send_clan_conflict_prompt
from league.league_db import cancel_pending_departure, handle_clan_departure
from services.api_service import get_player_profile
from utils.roster_sync import sync_roster_msg

logger = logging.getLogger(__name__)
router = Router()
router.include_router(archive_router)


def detect_clan_by_chat(chat_id: int):
    for clan, data in CLAN_CHATS.items():
        if data["chat_id"] == chat_id:
            return clan
    return None


def build_user_link(user: User) -> str:
    """Генерирует кликабельную ссылку на игрока. Защищено от спецсимволов и смены юзернейма."""
    uid = user.id
    uname = user.username
    raw_name = user.first_name or uname or "Игрок"
    nick = hd.quote(str(raw_name))
    if uid and int(uid) > 0:
        return f'<a href="tg://user?id={uid}">{nick}</a>'
    if uname:
        return f"@{hd.quote(str(uname))}"
    return nick


@router.chat_member()
async def on_chat_member_update(event: ChatMemberUpdated, bot: Bot):
    chat_id = event.chat.id
    clan = detect_clan_by_chat(chat_id)
    if not clan:
        return

    user = event.new_chat_member.user
    user_id = user.id
    old_status = event.old_chat_member.status
    new_status = event.new_chat_member.status

    # ─── ВХОД В КЛАН (TELEGRAM) ─────────────────────────────
    if new_status in ("member", "administrator") and old_status in ("left", "kicked", "left_chat_member"):
        cancel_pending_departure(user_id)
        member = await get_member(user_id)

        if not member or not member.get("player_tag"):
            if await try_restore_old_member(bot, user, clan):
                try:
                    await bot.send_message(
                        chat_id=chat_id,
                        text=(
                            f"👋 С возвращением в {CLAN_DISPLAY.get(clan, clan).upper()}, {build_user_link(user)}!\n"
                            f"Подтверди свой аккаунт в личных сообщениях с ботом."
                        ),
                        parse_mode="HTML",
                    )
                except Exception as e:
                    logger.warning(f"welcome-back msg failed: {e}")
                try:
                    await sync_roster_msg(bot, clan)
                except Exception as e:
                    logger.error(f"Roster sync error on member return: {e}")
                return

        if (
            member
            and member.get("player_tag")
            and member.get("game_nick")
            and member.get("clan")
            and member.get("clan") != clan
        ):
            await upsert_member(
                user_id=user_id,
                username=user.username,
                first_name=user.first_name,
                last_name=user.last_name,
            )
            await send_clan_conflict_prompt(bot, user, member, clan)
            try:
                await bot.send_message(
                    user_id,
                    f"ℹ️ Ты вошёл в чат {CLAN_DISPLAY.get(clan, clan)}, но твой профиль "
                    f"уже привязан к {CLAN_DISPLAY.get(member.get('clan'), member.get('clan'))}. "
                    "Администрация получила запрос и выберет нужное действие.",
                )
            except Exception:
                pass
            logger.info(f"Создан конфликт кланов для ID {user_id}: {member.get('clan')} -> {clan}")
            return

        if not member:
            await upsert_member(
                user_id=user_id,
                username=user.username,
                first_name=user.first_name,
                last_name=user.last_name,
                clan=clan,
                registered=0,
            )
        else:
            await upsert_member(
                user_id=user_id,
                clan=clan,
                username=user.username,
                first_name=user.first_name,
                last_name=user.last_name,
            )

        try:
            await bot.send_message(
                chat_id=chat_id,
                text=(
                    f"👋 Добро пожаловать в {CLAN_DISPLAY.get(clan, clan).upper()}, {build_user_link(user)}!\n"
                    f"Пройди регистрацию в боте через ЛС, чтобы попасть в автоматический список участников."
                ),
                parse_mode="HTML",
            )
        except Exception as e:
            logger.warning(f"welcome msg failed: {e}")

        try:
            await bot.send_message(
                chat_id=user_id,
                text=(
                    f"👋 Ты вступил в клан {CLAN_DISPLAY.get(clan, clan).upper()}.\n\n"
                    f"Обязательно пройди регистрацию в боте через команду /start, указав свой тег аккаунта Brawl Stars."
                ),
                parse_mode="HTML",
            )
        except Exception:
            pass

        if not member or member.get("registered") != 1:
            await add_push_pending(user_id)

        try:
            await sync_roster_msg(bot, clan)
        except Exception as e:
            logger.error(f"Roster sync error on member join: {e}")

    # ─── ВЫХОД ИЗ КЛАНА (TELEGRAM) ─────────────────────────
    elif new_status in ("left", "kicked"):
        member = await get_member(user_id)

        moved_to_network_clan = None
        if member and member.get("player_tag"):
            try:
                profile = await get_player_profile(member.get("player_tag"))
                current_club = str((profile or {}).get("clan_tag") or "").upper().replace("#", "")
                for key, configured_tag in (CLAN_TAGS or {}).items():
                    if current_club and current_club == str(configured_tag or "").upper().replace("#", ""):
                        if key != clan:
                            moved_to_network_clan = key
                            break
            except Exception as e:
                logger.debug(f"Не удалось проверить перевод ID {user_id} через Brawl Stars: {e}")

        if moved_to_network_clan:
            cancel_pending_departure(user_id)
            logger.info(
                f"ID {user_id} переводится {clan} -> {moved_to_network_clan}; "
                "регистрация и состав сохранены до решения администрации"
            )
            try:
                await sync_roster_msg(bot, clan)
            except Exception:
                pass
            return

        composition_result = handle_clan_departure(
            user_id,
            reason="telegram",
            old_clan=clan,
            player_tag=member.get("player_tag") if member else None,
        )
        if composition_result.get("action") == "leadership_pending":
            try:
                await bot.send_message(
                    user_id,
                    f"⏳ Ты вышел из чата клана. Лидерство составом "
                    f"{composition_result['league_name']} сохранено за тобой на 24 часа.\n"
                    "Если ты появишься в любом чате или клубе сети, ожидание отменится автоматически.",
                )
            except Exception:
                pass
            logger.info(
                f"Передача лидерства {composition_result['league_name']} отложена до "
                f"{composition_result.get('check_after')}"
            )
        elif composition_result.get("action") == "member_removed" and composition_result.get("revoked"):
            try:
                await bot.send_message(
                    composition_result["leader_id"],
                    f"⚠️ Состав «{composition_result['league_name']}» потерял верификацию: "
                    f"осталось {composition_result['remaining']}/4 участников (нужно минимум 3). "
                    f"Добейте состав и подайте заявку заново.",
                )
            except Exception:
                pass
            logger.info(
                f"Состав {composition_result['league_name']} потерял верификацию "
                f"после выхода ID {user_id}: осталось {composition_result['remaining']}"
            )

        if member:
            if composition_result.get("action") != "leadership_pending":
                still_in_network = await _presence_in_network(bot, user_id, exclude_chat_id=chat_id)
                if still_in_network is True:
                    await upsert_member(user_id=user_id, clan=None, registered=0)
                else:
                    try:
                        outcome = await drop_departed_member(member, reason="left_chat")
                        logger.info(f"Выход ID {user_id} из {clan}: {outcome}")
                    except Exception:
                        logger.exception(f"Не удалось архивировать вышедшего ID {user_id}")
                        await upsert_member(user_id=user_id, clan=None, registered=0)

        twinks_in_clan = []
        async with aiosqlite.connect(DB_PATH) as db_conn:
            db_conn.row_factory = aiosqlite.Row
            async with db_conn.execute(
                "SELECT game_nick, player_tag FROM members WHERE user_id = ? AND clan = ?",
                (user_id, clan),
            ) as cursor:
                rows = await cursor.fetchall()
                for r in rows:
                    twinks_in_clan.append(f"• {hd.quote(str(r['game_nick']))} ({r['player_tag']})")

        if twinks_in_clan:
            from utils.admin_logger import log_admin_action
            twinks_str = "\n".join(twinks_in_clan)
            tg_user = f"@{event.from_user.username}" if (event.from_user and event.from_user.username) else f"ID: {user_id}"
            alert_text = (
                f"⚠️ ВНИМАНИЕ РУКОВОДСТВУ! УЧАСТНИК ВЫШЕЛ ИЗ ЧАТА\n\n"
                f"👤 Игрок в TG: {tg_user}\n"
                f"🏰 Клан: {CLAN_DISPLAY.get(clan, clan).upper()}\n\n"
                f"❗ У этого пользователя в данном клане остались привязанные аккаунты/твинки:\n{twinks_str}\n\n"
                f"👉 Пожалуйста, исключите эти аккаунты из клуба внутри игры Brawl Stars!"
            )
            try:
                await log_admin_action(
                    bot=bot,
                    admin_id=user_id,
                    admin_name="Система Контроля",
                    action_text=alert_text,
                    clan_key=clan,
                )
            except Exception as e:
                logger.error(f"Не удалось отправить уведомление о твинках в логи админов: {e}")

        try:
            await sync_roster_msg(bot, clan)
        except Exception as e:
            logger.error(f"Roster sync error on member leave: {e}")


# ─── ПЕРЕХВАТ СООБЩЕНИЙ ДЛЯ СБОРА УЧАСТНИКОВ ───────────────────────────────────
@router.message(F.chat.type.in_({"group", "supergroup"}), ~F.text.startswith("/"))
async def on_group_message_collect_user(message: Message, bot: Bot):
    chat_id = message.chat.id
    clan = detect_clan_by_chat(chat_id)
    if not clan:
        return

    if message.from_user is None:
        return

    user_id = message.from_user.id
    if message.from_user.is_bot:
        return

    member = await get_member(user_id)

    if not member or not member.get("player_tag"):
        try:
            if await try_restore_old_member(bot, message.from_user, clan):
                return
        except Exception:
            logger.exception("old_memb: ошибка восстановления из группового сообщения")

    if member and member.get("registered") == 1:
        return

    if member and member.get("clan") == clan:
        return

    if not member or not member.get("game_nick"):
        await upsert_member(
            user_id=user_id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
            last_name=message.from_user.last_name,
            clan=clan,
            registered=0,
        )
        await add_push_pending(user_id)
        logger.info(f"Игрок {user_id} актуализирован по сообщению в чате {clan} и удержан в списке без ников.")


__all__ = [
    "router",
    "OLD_MEMB_DB",
    "detect_clan_by_chat",
    "build_user_link",
    "purge_ghost_members",
    "drop_departed_member",
    "run_departed_cleanup",
    "try_restore_old_member",
    "get_old_member",
    "archive_old_member",
    "delete_old_member",
    "old_members_daily_task",
    "_in_chat",
    "_presence_in_network",
]
