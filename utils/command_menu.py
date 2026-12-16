"""Меню команд Telegram: подсказки при вводе «/» в личке и чатах.

Набор команд зависит от scope:
* ``BotCommandScopeDefault`` / ``AllPrivateChats`` / ``AllGroupChats`` — обычные
  игроки (роль ``member``). Админских команд здесь нет.
* ``BotCommandScopeChat(ADMIN_CHAT_ID)`` — «базар админов»: базовые команды +
  ``whoisntregistr``.
* ``BotCommandScopeChat(uid)`` для каждого админа (``helper``..``president``) —
  команды ЛС участника + ``whoisntregistr``.
* ``BotCommandScopeChat(uid)`` для владельцев (``config.OWNER_IDS``) — полный
  набор админских команд.

Внимание: Telegram требует, чтобы ``BotCommand.command`` был строго в нижнем
регистре и без «/» (иначе ``BadRequest: BOT_COMMAND_INVALID``).
"""
import logging

from aiogram import Bot
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllChatAdministrators,
    BotCommandScopeAllGroupChats,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
    BotCommandScopeDefault,
)

import config
from database import get_all_members

logger = logging.getLogger(__name__)

# Команды для всех участников (личка и группы).
BASE_COMMANDS = [
    BotCommand(command="profilebs", description="Профиль Brawl Stars и статистика"),
    BotCommand(command="profilebsother", description="Профиль другого игрока"),
    BotCommand(command="inactive", description="Список неактивных участников"),
    BotCommand(command="mintop", description="Минималки и сколько осталось до нормы"),
    BotCommand(command="pushreport", description="Отчёт по минималкам обоих кланов"),
]

# Личка обычных участников: только личные команды.
PRIVATE_COMMANDS = BASE_COMMANDS + [
    BotCommand(command="start", description="Главное меню"),
    BotCommand(command="notify_on", description="Включить уведомления"),
    BotCommand(command="notify_off", description="Выключить уведомления"),
]

# Личка администрации (helper..president): команды участника + проверка незарегистрированных.
ADMIN_PRIVATE_COMMANDS = PRIVATE_COMMANDS + [
    BotCommand(command="whoisntregistr", description="Кто в чатах, но не зарегистрирован"),
]

# Личка владельцев: плюс админские команды.
OWNER_COMMANDS = ADMIN_PRIVATE_COMMANDS + [
    BotCommand(command="eventstarted", description="Запустить выбор цели пуша"),
    BotCommand(command="start_season", description="Зафиксировать старт пуш-сезона"),
    BotCommand(command="check_season", description="Проверить итоги сезона"),
    BotCommand(command="set_tournament_topic", description="Настроить топик турниров"),
]

# Чат администрации («базар админов»): базовые команды + проверка незарегистрированных.
ADMIN_CHAT_COMMANDS = BASE_COMMANDS + [
    BotCommand(command="whoisntregistr", description="Кто в чатах, но не зарегистрирован"),
]

# Роли выше обычного участника.
ADMIN_ROLES = frozenset({"helper", "veteran", "vice", "grand_vice", "president"})


# ─── Служебные функции нормализации ───────────────────────────────────────────

def normalize_role(role) -> str:
    """Приводит любые варианты написания роли к ключу из ``config.ROLES``."""
    if not role:
        return "member"
    role_clean = str(role).strip().lower()
    if role_clean in ("grand_vice_president", "grand_vice"):
        return "grand_vice"
    if role_clean in ("vice_president", "vice"):
        return "vice"
    return role_clean


def is_admin_role(role) -> bool:
    """True, если роль выше ``member`` (helper, veteran, vice, grand_vice, president)."""
    return normalize_role(role) in ADMIN_ROLES


def _role_rank(role) -> int:
    """Числовой вес роли: чем меньше, тем выше (как в ``config.ROLES``)."""
    try:
        return int(config.ROLES.get(normalize_role(role), 999))
    except (TypeError, ValueError):
        return 999


def _as_int(value):
    """Безопасное приведение ID к int (None при ошибке)."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _owner_ids() -> set:
    """Актуальный набор владельцев (читается из config на момент вызова)."""
    ids = set()
    for raw_id in getattr(config, "OWNER_IDS", frozenset()) or ():
        uid = _as_int(raw_id)
        if uid is not None:
            ids.add(uid)
    return ids


def _merge_role(target: dict, user_id, role) -> None:
    """Добавляет админа в ``target``, оставляя самую высокую из встреченных ролей."""
    uid = _as_int(user_id)
    role_norm = normalize_role(role)
    if uid is None or not is_admin_role(role_norm):
        return
    previous = target.get(uid)
    if previous is None or _role_rank(role_norm) < _role_rank(previous):
        target[uid] = role_norm


# ─── Сбор списка администрации ────────────────────────────────────────────────

async def collect_admin_roles() -> dict:
    """Собирает ``{user_id: role}`` для всей администрации сети.

    Источники: ``OWNER_IDS``, ``HIDDEN_TESTER_IDS``, ``admins.txt``
    (``config.INITIAL_ADMINS`` + свежее чтение файла) и ``vigarik.db.members``
    (участники с ролью выше ``member``).
    """
    admins: dict = {}

    for uid in _owner_ids():
        admins[uid] = "president"

    for raw_id in getattr(config, "HIDDEN_TESTER_IDS", frozenset()) or ():
        uid = _as_int(raw_id)
        if uid is not None:
            admins.setdefault(uid, "president")

    # admins.txt: сначала кэш из config, затем актуальный файл (мог измениться).
    file_sources = [getattr(config, "INITIAL_ADMINS", {}) or {}]
    try:
        loader = getattr(config, "load_initial_admins", None)
        if callable(loader):
            file_sources.append(loader() or {})
    except Exception as e:
        logger.warning(f"Не удалось перечитать admins.txt для меню команд: {e}")

    for source in file_sources:
        if not isinstance(source, dict):
            continue
        for uid, info in source.items():
            role = info.get("role") if isinstance(info, dict) else info
            _merge_role(admins, uid, role)

    # Роли, выставленные в базе данных.
    try:
        members = await get_all_members()
    except Exception as e:
        logger.warning(f"Не удалось получить участников из БД для меню команд: {e}")
        members = []

    for member in members or ():
        try:
            _merge_role(admins, member.get("user_id"), member.get("role"))
        except AttributeError:
            continue

    # Владельцы всегда с максимальной ролью.
    for uid in _owner_ids():
        admins[uid] = "president"

    return admins


# ─── Точечное обновление меню в ЛС ────────────────────────────────────────────

def _private_commands_for(user_id, role) -> list:
    """Набор команд ЛС для конкретного пользователя и роли."""
    if _as_int(user_id) in _owner_ids():
        return OWNER_COMMANDS
    if is_admin_role(role):
        return ADMIN_PRIVATE_COMMANDS
    return PRIVATE_COMMANDS


async def _set_private_menu(bot: Bot, user_id, role) -> bool:
    """Пытается выставить персональное меню ЛС; ошибки не пробрасывает наружу."""
    uid = _as_int(user_id)
    if uid is None:
        return False
    commands = _private_commands_for(uid, role)
    try:
        await bot.set_my_commands(
            commands=commands,
            scope=BotCommandScopeChat(chat_id=uid),
        )
        return True
    except Exception as e:
        # Частый случай: админ ещё ни разу не писал боту в ЛС (chat not found).
        logger.warning(
            f"Не удалось обновить меню команд ЛС пользователя {uid} "
            f"(роль {normalize_role(role)}): {e}"
        )
        return False


async def update_user_command_menu(bot: Bot, user_id, role: str = "member") -> bool:
    """Обновляет меню «/» в ЛС одного пользователя после смены его роли.

    * владельцы (``OWNER_IDS``) получают полный набор команд;
    * админы ``helper``..``president`` — команды ЛС участника + ``whoisntregistr``;
    * остальные (в т.ч. разжалованные) — персональный scope снимается, работает
      обычное меню участника из ``BotCommandScopeAllPrivateChats``.
    """
    uid = _as_int(user_id)
    if uid is None:
        logger.warning(f"update_user_command_menu: некорректный user_id={user_id!r}")
        return False

    if not is_admin_role(role) and uid not in _owner_ids():
        try:
            await bot.delete_my_commands(scope=BotCommandScopeChat(chat_id=uid))
            return True
        except Exception as e:
            logger.warning(
                f"Не удалось сбросить меню команд ЛС пользователя {uid} "
                f"(роль member): {e}"
            )
            return False

    return await _set_private_menu(bot, uid, role)


# ─── Полная расстановка меню ──────────────────────────────────────────────────

async def setup_bot_commands(bot: Bot) -> None:
    """Регистрирует команды по scope, чтобы клиент Telegram предлагал их при «/»."""
    scopes = [
        (BotCommandScopeDefault(), BASE_COMMANDS),
        (BotCommandScopeAllPrivateChats(), PRIVATE_COMMANDS),
        (BotCommandScopeAllGroupChats(), BASE_COMMANDS),
    ]
    for scope, commands in scopes:
        try:
            await bot.set_my_commands(commands=commands, scope=scope)
        except Exception as e:
            logger.warning(f"Не удалось обновить меню команд ({type(scope).__name__}): {e}")

    # «Базар админов»: базовые команды + whoisntregistr.
    admin_chat_id = _as_int(getattr(config, "ADMIN_CHAT_ID", None))
    if admin_chat_id is not None:
        try:
            await bot.set_my_commands(
                commands=ADMIN_CHAT_COMMANDS,
                scope=BotCommandScopeChat(chat_id=admin_chat_id),
            )
        except Exception as e:
            logger.warning(
                f"Не удалось обновить меню команд чата администрации {admin_chat_id}: {e}"
            )

    # ЛС каждого админа и владельца.
    admins = await collect_admin_roles()
    updated = 0
    for uid, role in sorted(admins.items()):
        if await _set_private_menu(bot, uid, role):
            updated += 1
    logger.info(
        f"Меню команд: обновлено {updated} из {len(admins)} личных scope администрации"
    )

    # Убираем старый общий админский набор, если он был выставлен раньше.
    try:
        await bot.delete_my_commands(scope=BotCommandScopeAllChatAdministrators())
    except Exception as e:
        logger.warning(f"Не удалось очистить меню команд админов чатов: {e}")

    logger.info("Меню команд Telegram обновлено")


# Обратная совместимость со старым именем функции.
setup_command_menu = setup_bot_commands
