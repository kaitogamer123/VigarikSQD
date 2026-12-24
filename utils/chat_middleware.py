"""
Мидлвари для автоматического логирования и трансляции диалогов ЛС в топик администрации.
Защищены от пропусков сообщений и блокировок Telegram API.

ВОССТАНОВЛЕНО: полноценная "слежка" за ВСЕМИ сообщениями пользователей боту в ЛС
(текст, команды, фото/видео/стикеры/голосовые и т.д.), а также нажатия инлайн-кнопок.
"""

import asyncio
import logging
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.client.session.middlewares.base import BaseRequestMiddleware, NextRequestMiddlewareType
from aiogram.methods import SendAnimation, SendMessage, SendPhoto, TelegramMethod
from aiogram.types import Message, CallbackQuery, TelegramObject

import config
from utils.admin_logger import log_user_chat
from utils.chat_history import record_incoming_message, save_chat_message

logger = logging.getLogger(__name__)


def _tracked_group_ids() -> set[int]:
    ids: set[int] = set()
    for info in (getattr(config, "CLAN_CHATS", None) or {}).values():
        cid = info.get("chat_id")
        if cid:
            ids.add(int(cid))
    admin_cid = getattr(config, "ADMIN_CHAT_ID", None)
    if admin_cid:
        ids.add(int(admin_cid))
    return ids


def _describe_non_text(message: Message) -> str:
    """Возвращает человекочитаемое описание не-текстового сообщения для лога."""
    if message.photo:
        base = "🖼 [Фото]"
    elif message.video:
        base = "🎬 [Видео]"
    elif message.video_note:
        base = "⭕ [Видео-кружок]"
    elif message.voice:
        base = "🎤 [Голосовое сообщение]"
    elif message.audio:
        base = "🎵 [Аудио]"
    elif message.document:
        base = "📎 [Документ]"
    elif message.sticker:
        base = f"🩹 [Стикер {message.sticker.emoji or ''}]"
    elif message.animation:
        base = "🎞 [GIF]"
    elif message.contact:
        base = "📞 [Контакт]"
    elif message.location:
        base = "📍 [Геолокация]"
    elif message.poll:
        base = "📊 [Опрос]"
    else:
        base = "📦 [Вложение]"

    caption = message.caption
    if caption:
        return f"{base} {caption.strip()}"
    return base


class ChatLoggingMiddleware(BaseMiddleware):
    """
    Входящая мидлварь: перехватывает ВСЕ сообщения и колбэки от игроков в ЛС.
    Регистрируется как dp.message.outer_middleware() и dp.callback_query.outer_middleware()
    """

    async def __call__(
            self,
            handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
            event: TelegramObject,
            data: Dict[str, Any],
    ) -> Any:
        # Логирование обёрнуто в собственный try/except, чтобы сбой логгера
        # НИКОГДА не ломал обработку самого сообщения пользователем.
        try:
            await self._safe_log(event)
        except Exception as e:
            logger.error(f"[ChatLoggingMiddleware] Сбой логирования события: {e}")

        # Передаём управление хэндлеру бота в любом случае
        return await handler(event, data)

    async def _safe_log(self, event: TelegramObject) -> None:
        # ─── ОБЫЧНЫЕ СООБЩЕНИЯ В ЛС И ОТСЛЕЖИВАЕМЫХ ГРУППАХ ──────
        if isinstance(event, Message):
            user = event.from_user
            if user is None:
                return
            tracked_groups = _tracked_group_ids()
            is_private = event.chat.type == "private"
            is_tracked_group = event.chat.id in tracked_groups
            if not is_private and not is_tracked_group:
                return

            # Сохраняем входящее сообщение и медиа (фото/гиф/стикеры) в chat_history.db + chat_media/
            asyncio.create_task(self._safe_record_incoming(event, tracked_groups))

            if not is_private:
                return

            # Текст, подпись к медиа или описание вложения — логируем ВСЁ
            if event.text:
                message_text = event.text
            elif event.caption:
                message_text = _describe_non_text(event)
            else:
                message_text = _describe_non_text(event)

            await log_user_chat(
                bot=event.bot,
                user_id=user.id,
                username=user.username,
                first_name=user.first_name,
                message_text=message_text,
                is_bot_reply=False,
            )
            return

        # ─── НАЖАТИЯ ИНЛАЙН-КНОПОК В ЛС ─────────────────────────
        if isinstance(event, CallbackQuery):
            user = event.from_user
            if user is None:
                return
            msg = event.message
            # Логируем только если кнопка нажата в личке
            if msg is None or getattr(msg.chat, "type", None) != "private":
                return

            asyncio.create_task(self._safe_record_callback(user, str(event.data or "")))

            await log_user_chat(
                bot=event.bot,
                user_id=user.id,
                username=user.username,
                first_name=user.first_name,
                message_text=f"🔘 [Нажал кнопку] {event.data}",
                is_bot_reply=False,
            )
            return

    async def _safe_record_incoming(self, event: Message, tracked_groups: set[int]) -> None:
        try:
            await record_incoming_message(event, tracked_group_ids=tracked_groups)
        except Exception as exc:
            logger.warning("[ChatLoggingMiddleware] Ошибка сохранения входящего сообщения: %s", exc)

    async def _safe_record_callback(self, user, cb_data: str) -> None:
        try:
            await save_chat_message(
                user_id=user.id,
                direction="in",
                text=f"🔘 {cb_data}",
                msg_type="callback",
                username=user.username or "",
                first_name=user.first_name or "",
            )
        except Exception as exc:
            logger.warning("[ChatLoggingMiddleware] Ошибка сохранения callback: %s", exc)


class BotOutgoingSessionMiddleware(BaseRequestMiddleware):
    """Перехватывает все исходящие SendMessage и SendPhoto бота в ЛС (chat_id > 0)
    и сохраняет их в chat_history.db, чтобы в дашборде был полный диалог."""

    async def __call__(
        self,
        make_request: NextRequestMiddlewareType[Any],
        bot,
        method: TelegramMethod[Any],
    ) -> Any:
        result = await make_request(bot, method)
        try:
            if isinstance(method, (SendMessage, SendPhoto, SendAnimation)):
                raw_chat_id = method.chat_id
                chat_id = int(raw_chat_id) if isinstance(raw_chat_id, (int, str)) and str(raw_chat_id).lstrip("-").isdigit() else 0
                if chat_id > 0 or chat_id in _tracked_group_ids():
                    if isinstance(method, SendMessage):
                        text = str(method.text or "")
                        msg_type = "text"
                    elif isinstance(method, SendAnimation):
                        text = str(method.caption or "[GIF от бота]")
                        msg_type = "animation"
                    else:
                        text = str(method.caption or "[Фото от бота]")
                        msg_type = "photo"
                    tg_msg_id = getattr(result, "message_id", None)
                    out_file_id = ""
                    out_mime = ""
                    if getattr(result, "photo", None):
                        out_file_id = result.photo[-1].file_id
                        out_mime = "image/jpeg"
                    elif getattr(result, "animation", None):
                        out_file_id = result.animation.file_id
                        out_mime = result.animation.mime_type or "video/mp4"
                    out_thread_id = getattr(method, "message_thread_id", None) or 0
                    asyncio.create_task(
                        save_chat_message(
                            user_id=chat_id,
                            direction="out",
                            text=text,
                            msg_type=msg_type,
                            media_file_id=out_file_id,
                            media_mime=out_mime,
                            tg_message_id=tg_msg_id,
                            thread_id=out_thread_id,
                        )
                    )
        except Exception as exc:
            logger.debug("[BotOutgoingSessionMiddleware] Ошибка логирования ответа бота: %s", exc)
        return result


class BotResponseLoggingMiddleware(BaseMiddleware):
    """
    Исходящая мидлварь-заглушка. Оставлена для совместимости.
    Логирование ответов бота выполняется точечно через log_user_chat(is_bot_reply=True)
    в местах, где боту важно зафиксировать ответ.
    """

    async def __call__(
            self,
            handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
            event: TelegramObject,
            data: Dict[str, Any],
    ) -> Any:
        return await handler(event, data)
