"""
Главный файл запуска Telegram-бота ViGarik Squad.
Полная исправленная версия с ежечасным обновлением трофеев и таймером.
ИСПРАВЛЕНО: восстановлена слежка за всеми сообщениями + глобальный error-handler.
"""
import asyncio
import logging
import os
from datetime import datetime, timedelta

from aiogram import Bot, Dispatcher, F
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties
from aiogram.types import Message
from apscheduler.schedulers.asyncio import AsyncIOScheduler

import config
from utils.username_monitor import check_and_update_usernames
from utils.violations_report import send_daily_violations_report
from utils.secrets import require_telegram_token

# Токен берётся только из server_secrets.env или переменной окружения.
# Значение из отслеживаемого Git-файла config.py намеренно не используется.
TOKEN = require_telegram_token()
from database import init_db

# Импортируем правильную утилиту синхронизации и фоновые задачи
from utils.roster_sync import sync_all_rosters, auto_update_trophies_task, auto_refresh_timer_task
from utils.composition_departure_monitor import composition_departure_monitor_task

# Хэндлеры базовой системы
from handlers.change_name import router as change_name_router
from handlers.start import router as start_router
from handlers.registration import router as reg_router
from handlers.proposals import router as proposals_router
from push_system import push_system_router
from handlers.chat_events import router as chat_router
from handlers.clan_conflicts import router as clan_conflicts_router
from handlers.clan_list import router as clan_list_router
from league.handlers import router as league_router
from league.league_db import lft_expire_stale
from league.competitive import router as competitive_router
from league.competitive import scrim_watchdog_task
from game_database import init_game_db
from player_stats_db import init_player_stats_db
from utils.stats_collector import auto_collect_active_task, auto_collect_stats_task
from utils.command_menu import setup_bot_commands
from Commands.trophies_game import router as trophies_router
from Commands.inactive import router as inactive_router
from Commands.clan_stats import router as clan_stats_router

# Модульный админ-роутер
from handlers.admin_features import admin_main_router

# ИСПРАВЛЕНО: единая точка подключения слежки + error-handler
from utils.error_handler import setup_logging_and_errors
from utils.chat_history import init_chat_history_db
from utils.chat_middleware import BotOutgoingSessionMiddleware

logging.basicConfig(level=logging.INFO)

bot = Bot(
    token=TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)
bot.session.middleware(BotOutgoingSessionMiddleware())
dp = Dispatcher()


@dp.startup()
async def on_startup():
    """Выполняет технические задачи при старте сервера."""
    await init_db()
    await init_game_db()
    await init_player_stats_db()
    init_chat_history_db()
    logging.info("Database initialized successfully.")
    try:
        await sync_all_rosters(bot)
        logging.info("Initial roster sync done")
    except Exception as e:
        logging.error(f"Failed to sync rosters on startup: {e}")


async def main():
    # ─── СЛЕЖКА ЗА ВСЕМИ СООБЩЕНИЯМИ + ГЛОБАЛЬНЫЙ ПЕРЕХВАТ ОШИБОК ───
    setup_logging_and_errors(dp)

    # ─── БЛОК СИСТЕМНЫХ КОМАНД СТРОГО ДЛЯ ВЛАДЕЛЬЦЕВ (config.OWNER_IDS) ──────
    @dp.message(F.text.in_({"/reload_config", "reload_config", "/reload_config@Vigarik_Sqd_bot"}))
    async def cmd_reload_config_direct(message: Message):
        if message.from_user.id not in config.OWNER_IDS and not config.is_hidden_tester(message.from_user.id):
            return
        try:
            from utils.admin_logger import reload_bot_config, log_admin_action
            reload_bot_config()
            await message.answer(
                "🔄 Конфигурация бота успешно обновлена! \nНовые роли и настройки топиков вступили в силу.",
                parse_mode="HTML")
            # Пересобираем меню «/»: роли в admins.txt/БД могли поменяться.
            try:
                await setup_bot_commands(message.bot)
            except Exception as menu_error:
                logging.warning(f"Не удалось обновить меню команд после /reload_config: {menu_error}")
            await log_admin_action(
                bot=message.bot,
                admin_id=message.from_user.id,
                admin_name=message.from_user.username or "Ka1D3en",
                action_text="⚙️ Выполнил принудительную перезагрузку файла конфигурации (config.py) на лету."
            )
        except Exception as e:
            await message.answer(f"❌ Ошибка при перезагрузке файла конфигурации: {e}")

    @dp.message(F.text.in_({"/SetupBotVigarikThreads", "SetupBotVigarikThreads",
                            "/SetupBotVigarikThreads@Vigarik_Sqd_bot"}))
    async def cmd_setup_threads_direct(message: Message, bot: Bot):
        if message.from_user.id not in config.OWNER_IDS and not config.is_hidden_tester(message.from_user.id):
            return
        from database import set_setting
        chat_id = config.LOGS_CHAT_ID or config.ADMIN_CHAT_ID
        if not chat_id:
            await message.answer("❌ Сначала пропиши ID чата in LOGS_CHAT_ID внутри config.py !", parse_mode="HTML")
            return
        await message.answer("⏳ Запуск развертывания системы... \nСоздаю топики логов в административном чате...",
                             parse_mode="HTML")
        topics_config = {
            "main_admin": ("👔 Общие логи админки", 0x6FB9F0),
            "squad": ("👑 Логи Основы (Squad)", 0xFFD700),
            "academy": ("🎓 Логи Академии", 0x1CB0F6),
            "events": ("🎉 Логи Ивентов", 0xFF8500)
        }
        results = []
        for key, (name, color) in topics_config.items():
            try:
                topic = await bot.create_forum_topic(chat_id=chat_id, name=name, icon_color=color)
                await set_setting(f"topic_id_{key}", str(topic.message_thread_id))
                await bot.send_message(
                    chat_id=chat_id,
                    message_thread_id=topic.message_thread_id,
                    text=f"📌 Топик успешно инициализирован. Сюда будут поступать логи категории: {name} .",
                    parse_mode="HTML"
                )
                results.append(f"✅ {name} — ID темы: {topic.message_thread_id} ")
            except Exception as e:
                await message.answer(
                    f"❌ Ошибка при создании топика {name} : {e}\nУбедись, что бот админ в группе с правом управления темами!",
                    parse_mode="HTML")
                return
        from utils.admin_logger import log_admin_action
        await log_admin_action(
            bot=bot,
            admin_id=message.from_user.id,
            admin_name=message.from_user.username or "Ka1D3en",
            action_text="🚀 Успешно выполнил автоматическое развертывание топиков логов системы.",
            clan_key="main_admin"
        )
        report = "🚀 Система логирования успешно настроена! \n\nВсе топики созданы и привязаны к базе данных:\n" + "\n".join(
            results)
        await message.answer(report, parse_mode="HTML")

    @dp.message(F.text.contains("get_id"))
    async def cmd_get_chat_id_direct(message: Message):
        thread_id = message.message_thread_id
        thread_info = f" {thread_id} " if thread_id else " (Общий чат / General) "
        await message.answer(
            f"🆔 ДАННЫЕ ЭТОГО ЧАТА: \n\n"
            f"1️⃣ ID группы (LOGS_CHAT_ID): {message.chat.id} \n"
            f"2️⃣ ID текущего топика: {thread_info}\n\n"
            f"👉 Скопируй ID группы с минусом и вставь в config.py в поле LOGS_CHAT_ID",
            parse_mode="HTML"
        )

    # ─── РЕГИСТРАЦИЯ ВСЕХ РОУТЕРОВ В ДИСПЕТЧЕРЕ ────────────────────────────────
    # Админские кнопки и ввод твинка должны обрабатываться до группового
    # сборщика участников и общих FSM-обработчиков текстовых сообщений.
    dp.include_router(clan_stats_router)
    dp.include_router(competitive_router)
    dp.include_router(start_router)
    dp.include_router(admin_main_router)
    dp.include_router(reg_router)
    dp.include_router(league_router)
    dp.include_router(proposals_router)
    dp.include_router(push_system_router)
    dp.include_router(clan_conflicts_router)
    dp.include_router(change_name_router)
    dp.include_router(trophies_router)
    dp.include_router(inactive_router)
    dp.include_router(clan_list_router)
    dp.include_router(chat_router)

    # ─── НАСТРОЙКА ПЛАНИРОВЩИКА ЗАДАЧ (APScheduler) ───────────────────────────
    scheduler = AsyncIOScheduler()
    scheduler.add_job(
        check_and_update_usernames,
        trigger="interval",
        days=1,
        args=[bot],
        id="daily_telegram_username_check",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        # После деплоя первая проверка пройдёт через минуту, дальше раз в сутки.
        next_run_time=datetime.now() + timedelta(minutes=1),
    )
    scheduler.add_job(
        send_daily_violations_report,
        trigger="cron",
        hour=12,
        minute=0,
        args=[bot],
        id="daily_violations_report",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
    )
    scheduler.start()

    # ─── ЗАПУСК ФОНОВЫХ ЗАДАЧ ОБНОВЛЕНИЯ КУБКОВ, СТАТИСТИКИ И МОНИТОРИНГА ────
    background_tasks = [
        asyncio.create_task(auto_update_trophies_task(bot), name="auto_update_trophies"),
        asyncio.create_task(auto_refresh_timer_task(bot), name="auto_refresh_timer"),
        asyncio.create_task(auto_collect_stats_task(bot), name="auto_collect_stats"),
        asyncio.create_task(auto_collect_active_task(bot), name="auto_collect_active"),
        asyncio.create_task(composition_departure_monitor_task(bot), name="composition_departure_monitor"),
        asyncio.create_task(scrim_watchdog_task(bot), name="scrim_watchdog"),
        asyncio.create_task(lft_watchdog_task(bot), name="lft_watchdog"),
    ]

    # getUpdates is incompatible with an active Telegram webhook. Keep any
    # queued updates when switching this bot back to polling.
    webhook = await bot.get_webhook_info()
    if webhook.url:
        logging.warning("Active webhook detected; removing it before polling.")
        await bot.delete_webhook(drop_pending_updates=False)
        logging.info("Webhook removed; pending updates preserved.")

    # Подсказки команд при вводе «/» в личке и группах.
    await setup_bot_commands(bot)

    # start_polling invokes @dp.startup automatically; don't initialize twice.
    logging.info("Starting bot polling.")
    try:
        await dp.start_polling(bot)
    finally:
        logging.info("Shutting down scheduler and background tasks...")
        try:
            scheduler.shutdown(wait=False)
        except Exception as exc:
            logging.warning(f"Scheduler shutdown warning: {exc}")
        for task in background_tasks:
            task.cancel()
        await asyncio.gather(*background_tasks, return_exceptions=True)
        try:
            await bot.session.close()
        except Exception as exc:
            logging.warning(f"Bot session close warning: {exc}")
        logging.info("Graceful shutdown complete.")


async def lft_watchdog_task(bot: Bot) -> None:
    """Раз в час прячет истёкшие анкеты поиска команды."""
    await asyncio.sleep(60)
    while True:
        try:
            hidden = await lft_expire_stale(bot)
            if hidden:
                logging.info(f"LFT: скрыто истёкших анкет — {hidden}")
        except Exception as e:
            logging.error(f"LFT watchdog error: {e}")
        await asyncio.sleep(3600)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logging.info("Bot stopped manually.")
