# Архитектура VigarikBot

Справочник по ядру, конфигурации, фоновым задачам и инфраструктуре проекта.
Область: `main.py`, `config.py`, `database.py`, `player_stats_db.py`, `game_database.py`,
`services/*`, `utils/*`, `tools/*`, корневые `.bat`/`.sh` и DB-скрипты.
Домены `handlers/*`, `league/*`, `Commands/*`, `push_system/*` описаны только в части
подключения в `main.py` (их внутренняя логика — зона других документов).

---

## 1. Карта проекта

| Путь | Роль |
|---|---|
| `main.py` | точка входа: создание `Bot`/`Dispatcher`, роутеры, планировщик, фоновые задачи, polling |
| `config.py` | статические константы: кланы, чаты, топики, роли, LFT, `reload_config()` |
| `utils/secrets.py` | чтение `server_secrets.env` + переменных окружения, `require_*_token()` |
| `database.py` | основная БД `vigarik.db` (участники, предложки, пуш-цели, настройки) |
| `player_stats_db.py` | накопительная БД боёв `player_stats.db` |
| `game_database.py` | `game_clans.db`: таблица `clan_players` (клан-трекер кубков) |
| `services/api_service.py` | клиент Brawl Stars API (профиль, battlelog) |
| `utils/roster_sync.py` | закреплённые росторы + ежечасное/поминутное обновление кубков |
| `utils/stats_collector.py` | фоновый сбор battlelog в `player_stats.db` |
| `utils/username_monitor.py` | ежедневная сверка Telegram-тегов по `user_id` |
| `utils/composition_departure_monitor.py` | 24-часовой таймаут передачи лидерства состава |
| `utils/admin_logger.py` | логи админ-действий, трансляция ЛС, `reload_bot_config()` |
| `utils/chat_middleware.py` | `ChatLoggingMiddleware` (outer-middleware на message/callback) |
| `utils/error_handler.py` | `setup_logging_and_errors(dp)`: middleware + глобальный `@dp.errors()` |
| `utils/permissions.py` | иерархия ролей, `can_edit_list`, `can_appoint_admins`, чтение `admins.txt` |
| `utils/clan_account_service.py` | твинки (`member_twinks`) и конфликты входа (`clan_entry_conflicts`) |
| `utils/formatting.py`, `utils/list_format.py`, `utils/keyboards.py` | рендер текстов и клавиатур |
| `utils/command_menu.py` | `setup_bot_commands` — меню «/» по scope (обычные игроки / админы в ЛС / владельцы / `ADMIN_CHAT_ID`), `update_user_command_menu` |
| `utils/notify_settings.py`, `utils/push_limiter.py` | флаги ЛС-уведомлений, дедлайн смены пуш-цели |
| `utils/chat_check.py` | проверка членства в чатах кланов / админ-чате |
| `backup_manager.py`, `backup_tool.py` | файловые бэкапы `backups/` |
| `db_manager.py`, `db_admin.py`, `db_manager_launcher.py` | интерактивные CLI над `vigarik.db` |
| `clean_db.py`, `fix_db.py`, `tg_id_finder.py`, `test.py` | разовые утилиты (в `.gitignore`) |
| `tools/seed_test_data.py` | генерация тестовых турниров/скримов в отдельную БД |

---

## 2. Жизненный цикл запуска (`main.py`)

### 2.1. Импорт модуля (до `asyncio.run`)

1. `TOKEN = require_telegram_token()` — если токена нет или он без `:`, процесс падает **до** создания `Bot`.
2. `Bot(token=TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))` — весь бот работает в HTML-разметке.
3. `dp = Dispatcher()` — **без явной `storage`**: FSM-состояния (`handlers/admin_features/states.py`) живут только в памяти процесса и сбрасываются при рестарте.
4. `logging.basicConfig(level=logging.INFO)`.
5. `@dp.startup() on_startup` регистрируется декоратором.

### 2.2. `async def main()`

Порядок строго такой:

1. `setup_logging_and_errors(dp)` (`utils/error_handler.py`):
   - `dp.message.outer_middleware(ChatLoggingMiddleware())`
   - `dp.callback_query.outer_middleware(ChatLoggingMiddleware())`
   - `@dp.errors() global_error_handler` — пишет полный traceback в лог и краткое сообщение в админ-топик через `log_bot_event(...)`, **всегда возвращает `True`** (апдейт считается обработанным).
2. Прямые owner-хендлеры, объявленные внутри `main()` (регистрируются раньше роутеров):
   - `/reload_config` — hot-reload `config.py` (жёсткая проверка `message.from_user.id != 7899153362`);
   - `/SetupBotVigarikThreads` — создаёт 4 форум-топика в `LOGS_CHAT_ID` и сохраняет их ID в `system_settings` как `topic_id_main_admin|squad|academy|events` (та же проверка на один ID);
   - фильтр `F.text.contains("get_id")` — печатает `chat.id` и `message_thread_id` (без проверки прав).
3. Подключение роутеров (порядок = приоритет обработки):

| # | Роутер | Модуль |
|---|---|---|
| 1 | `clan_stats_router` | `Commands/clan_stats.py` |
| 2 | `competitive_router` | `league/competitive.py` |
| 3 | `start_router` | `handlers/start.py` |
| 4 | `admin_main_router` | `handlers/admin_features/__init__.py` |
| 5 | `reg_router` | `handlers/registration.py` |
| 6 | `league_router` | `league/handlers.py` |
| 7 | `proposals_router` | `handlers/proposals.py` |
| 8 | `push_system_router` | `push_system/__init__.py` |
| 9 | `clan_conflicts_router` | `handlers/clan_conflicts.py` |
| 10 | `change_name_router` | `handlers/change_name.py` |
| 11 | `trophies_router` | `Commands/trophies_game.py` |
| 12 | `inactive_router` | `Commands/inactive.py` |
| 13 | `clan_list_router` | `handlers/clan_list.py` |
| 14 | `chat_router` | `handlers/chat_events.py` |

   Инвариант: админские кнопки и ввод твинков (`admin_main_router`) идут **до** группового
   сборщика участников (`chat_events`), иначе текст из админ-панели съедается общим FSM/групповым хендлером.
4. `AsyncIOScheduler()` + одна задача `check_and_update_usernames`, `trigger="interval", days=1`,
   `id="daily_telegram_username_check"`, `coalesce=True`, `max_instances=1`,
   первый запуск `datetime.now() + 1 минута`. `scheduler.start()`.
5. `asyncio.create_task(...)` для шести долгоживущих циклов (см. §4).
6. Снятие вебхука: `bot.get_webhook_info()`; если `webhook.url` не пуст — `delete_webhook(drop_pending_updates=False)` (накопленные апдейты сохраняются, `getUpdates` несовместим с вебхуком).
7. `await setup_bot_commands(bot)` — меню команд по scope (в `/reload_config` вызывается повторно, т.к. роли могли измениться).
8. `await dp.start_polling(bot)` — здесь aiogram сам вызывает `on_startup`.

### 2.3. `on_startup`

```
await init_db()             # vigarik.db: схема + миграции + скрытые тестеры
await init_game_db()        # game_clans.db: clan_players
await init_player_stats_db()# player_stats.db: battles/players_tracked/stats_meta
await sync_all_rosters(bot) # первый рендер закрепов по ROSTER_TOPICS
```
`sync_all_rosters` обёрнут в `try/except` — падение Telegram-вызова не блокирует polling.
Инициализация выполняется **один раз**: повторный вызов `init_db()` при старте не делается
(комментарий в коде: `start_polling` вызывает `@dp.startup` сам).

### 2.4. Остановка (graceful shutdown)

**Graceful shutdown не реализован.** Нет `@dp.shutdown()`, нет `scheduler.shutdown()`,
фоновые `asyncio.Task` не отменяются, соединения `aiosqlite` открываются/закрываются
по вызову. `KeyboardInterrupt`/`SystemExit` только логируются: `"Bot stopped manually."`.
Практический вывод: перезапуск (`update.sh`, `screen -X quit`) обрывает фоновые проходы
в произвольной точке; незавершённый `save_battlelog` просто не доедет до `commit`.

---

## 3. Конфигурация и секреты

### 3.1. `utils/secrets.py`

- `SECRETS_PATH` = `$VIGARIK_SECRETS_FILE` или `<корень проекта>/server_secrets.env`.
- `_read_secrets_file()` — ручной парсер `KEY=VALUE` (без `python-dotenv`), поддерживает кавычки, `#`-комментарии.
- Приоритет: **файл важнее окружения** (защита от устаревших env-переменных).
- `TELEGRAM_TOKEN`, `BRAWL_API_TOKEN`, `get_secret(name, default)`, `require_telegram_token()`, `require_brawl_token()`.

Переменные/ключи (только имена):

| Имя | Где читается | Назначение |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | `utils/secrets.py` → `config.TOKEN` / `main.TOKEN` | токен бота |
| `BRAWL_API_TOKEN` | `utils/secrets.py` → `config.BRAWL_API_TOKEN` | токен Brawl Stars API |
| `HIDDEN_TESTER_IDS` | `config.HIDDEN_TESTER_IDS` | скрытые тестеры (полные права, не видны в списках) |
| `VIGARIK_SECRETS_FILE` | `utils/secrets.py` | альтернативный путь к файлу секретов |
| `LEAGUE_DB_PATH` | `league/*`, `tools/seed_test_data.py` | путь к БД лиги/турниров (для тестового прогона) |

`admins.txt` (в `.gitignore`, `config.PRESERVE_FILES` в `update.sh`) — строки `user_id:username:role:clan`,
`clan = None` → `None`. Разбирается в `config.load_initial_admins()` при импорте и при `reload_config()`.

### 3.2. `config.py` — ключевые константы

| Константа | Значение / смысл |
|---|---|
| `TOKEN` | `TELEGRAM_TOKEN` из `utils/secrets.py` (не из git) |
| `OWNER_IDS` | `{7899153362, 5281584435}` — кому показывать owner-команды в меню |
| `HIDDEN_TESTER_IDS`, `is_hidden_tester(user_id)` | скрытые тестеры; в БД принудительно `role='president', registered=1, hidden=1` |
| `LOGS_CHAT_ID` | форум-чат администрации для логов (`-1003900162237`) |
| `ADMIN_CHAT_ID` | второй админ-чат (`-1002225847319`), фоллбек для логов и проверки прав |
| `CLAN_TAGS` | `squad=#2UUQ0989V`, `academy=#2CL9LRVCL`, `events=#2CP8R2Q8U` |
| `CLAN_CHATS` | ключ клана → `{title, chat_id}` |
| `ADMIN_NEWS_TARGETS` | ключ клана → `{title, chat_id, thread_id}` (топик новостей) |
| `ROSTER_TOPICS` | ключ клана → `{chat_id, thread_id}` — целевой топик закреплённого ростера |
| `ROLES` | `president:0, grand_vice:1, vice:2, veteran:3, helper:4, member:5` (меньше — выше) |
| `ROLE_LABELS` | emoji-подписи ролей |
| `EDIT_LIST_MIN_ROLE` | `"vice"` — порог правки списков |
| `APPOINT_ADMIN_MIN_ROLE` | `"president"` — порог назначения модерации |
| `PUSH_CHANGE_DEADLINE_DAYS` | `2` (объявлена дважды, значение одно) |
| `CLAN_DISPLAY`, `CLAN_HEADER_EMOJI` | отображаемые имена и emoji-шапки |
| `LFT_TTL_DAYS=7`, `LFT_PAGE_SIZE=10`, `LFT_TOGGLE_COOLDOWN_SEC=60`, `LFT_COMMENT_MAX_LEN=200` | параметры поиска команды |
| `ADMINS_FILE_PATH="admins.txt"`, `INITIAL_ADMINS` | кэш `admins.txt` на момент импорта |
| `reload_config()` | `importlib.reload(config)` + повторный `load_initial_admins()` + `_apply_hidden_admins()` |

### 3.3. Hot-reload `/reload_config`

`main.cmd_reload_config_direct` → `utils.admin_logger.reload_bot_config()` → `config.reload_config()`.

Ограничения (важно для агентов):
- команду принимает **только ID `7899153362`** (не весь `OWNER_IDS`);
- перезагрузка обновляет объект модуля, но **не** пересчитывает константы, уже скопированные
  через `from config import CLAN_TAGS, ROSTER_TOPICS, CLAN_CHATS` в `roster_sync.py`,
  `username_monitor.py`, `composition_departure_monitor.py` и т.д. Изменения топиков/кланов
  там подхватятся лишь после рестарта процесса;
- `INITIAL_ADMINS` обновляется, но `utils/permissions.py` держит собственный импорт
  `load_initial_admins` — чтение `admins.txt` «на лету» идёт через неё.

---

## 4. Внешняя интеграция: Brawl Stars API (`services/api_service.py`)

- `BASE_URL = "https://api.brawlstars.com/v1"`, токен из `config.BRAWL_API_TOKEN` (фиксируется при импорте модуля).
- `clean_tag(tag)` → `strip().upper().replace("#","")` и префикс `%23` для URL; пустой тег → `None`/`[]`.
- `get_player_profile(player_tag)`:
  - новая `aiohttp.ClientSession` на каждый вызов, `ClientTimeout(total=12)`;
  - `200` → нормализованный dict: `name`, `tag`, `clan_tag`, `clan_name`, `trophies`, `highest_trophies`,
    `exp_level`, `solo_wins`, `duo_wins`, `trio_wins`, `ranked_elo` (`rankedElo`), `ranked_rank`,
    `ranked_rank_name`, `ranked_season_max_rank`, `ranked_season_max_elo`,
    `ranked_alltime_max_rank`, `ranked_alltime_max_elo`, `brawlers_count`;
  - `404` → `None` + warning (игрок не найден);
  - прочие коды и сетевые ошибки → лог + `None`.
- `get_player_battlelog(player_tag)`: `.../battlelog`, `Timeout(total=15)`, возвращает `items` (list) или `[]`.
- Чего **нет**: ретраев, backoff, общего пула сессий, дискового/памятного кэша, счётчика лимитов,
  обработки `429`. Троттлинг — только паузы в вызывающем коде: `0.5 с` (`roster_sync`),
  `0.6 с` (`stats_collector.collect_once`), `0.25 с` (`collect_active_once`).

Риск: каждый вызов = новый TCP/TLS-handshake; при лимите Brawl API (≈30 запросов/сек на ключ)
ни один модуль не ретраит, а просто пропускает игрока до следующего прохода.

---

## 5. Фоновые задачи и мониторинг

### 5.1. APScheduler (в `main.py`)

| job id | функция | интервал | старт | чтение → запись |
|---|---|---|---|---|
| `daily_telegram_username_check` | `utils.username_monitor.check_and_update_usernames` | 1 сутки | +1 минута | `get_all_members()` → `update_telegram_identity()` (`members.username/first_name/last_name`), ЛС президентам, `sync_roster_msg(force=True)` для затронутых кланов |

### 5.2. `asyncio.create_task` циклы

| Задача | Файл | Старт → интервал | Что читает | Что меняет |
|---|---|---|---|---|
| `auto_update_trophies_task` | `utils/roster_sync.py` | 10 с → 3600 с | `members` (`get_all_members`), Brawl API 1 запрос/игрок, `member_twinks` | `upsert_member` (ники, кубки, ранкед), `remove_member` + `ban/unban` в чате клана, `update_twink`, конфликты клана (`send_clan_conflict_prompt`), полный рендер ростеров |
| `auto_refresh_timer_task` | `utils/roster_sync.py` | 15 с → 60 с | `members` + `member_twinks` | только `edit_message_text` закрепа (таймер `NEXT_UPDATE_TIME`) |
| `auto_collect_stats_task` | `utils/stats_collector.py` | 40 с → 600 с | `members` (`registered=1`, есть `player_tag`), профиль + battlelog API | `battles`, `players_tracked`, `members.ranked_*` (`update_member_ranked`) |
| `auto_collect_active_task` | `utils/stats_collector.py` | 25 с → 60 с | `get_active_tags(45 мин, limit 30)`, профиль API; battlelog — только если изменились кубки/ELO | те же `battles` / `players_tracked` |
| `composition_departure_monitor_task` | `utils/composition_departure_monitor.py` | 60 с → 600 с | `league.league_db.get_due_departures()`, `get_chat_member` по `CLAN_CHATS`, профиль API | `cancel_pending_departure` / `finalize_pending_departure` (передача лидерства или роспуск), ЛС новому лидеру |
| `scrim_watchdog_task` | `league/competitive.py` | задаётся в модуле лиги | — | — |
| `lft_watchdog_task` | `main.py` (объявлена после `main()`) | 60 с → 3600 с | `league.league_db.lft_expire_stale(bot)` | скрывает истёкшие LFT-анкеты |

Инварианты этих циклов:
- каждый обёрнут в `try/except` и **не завершается** при ошибке — следующая итерация по расписанию;
- `auto_update_trophies_task` считает «выход из сети» только при **двух подряд** пустых `club`
  (`NO_CLUB_CONFIRMATIONS = 2`, словарь `_NO_CLUB_STRIKES`) и не чаще одного уведомления
  о переходе до рестарта (`_NOTIFIED_CLAN_MOVES`);
- переход между `squad`/`academy`/`events` **не** удаляет участника: отправляется панель конфликта,
  решение принимает администрация;
- `NEXT_UPDATE_TIME` — глобал модуля, его читает рендер таймера, поэтому импорт `roster_sync`
  в других модулях видит одно и то же значение.

### 5.3. Логи

- `logging.basicConfig(INFO)` в `main.py`;
- `admin_actions.log` — логгер `admin_actions` (`utils/admin_logger.py`), все `log_admin_action`;
- `bot_events.log` — логгер `bot_events` (`log_bot_event`), ошибки/успехи/предупреждения;
  в Telegram уходит только `error`/`success`/`warning` в топик `topic_id_bot_events`.
- В `.gitignore` исключены `*.log`.

---

## 6. Утилиты (`utils/*`) — карта ответственности

| Файл | Ответственность | Ключевые функции / классы |
|---|---|---|
| `secrets.py` | секреты из файла/env | `SECRETS_PATH`, `_read_secrets_file`, `get_secret`, `require_telegram_token`, `require_brawl_token` |
| `permissions.py` | иерархия ролей | `_normalize_role`, `_lvl`, `has_role`, `is_any_admin`, `is_top_admin`, `can_edit_list`, `can_appoint_admins`, `can_read_proposals`, `can_launch_push_goal`, `can_view_push_stats`, `can_notify_users`, `role_name`, `is_president`, `is_grand_vice`, `get_admin_rights_from_file` |
| `admin_logger.py` | логи админки и ЛС | `reload_bot_config`, `log_admin_action`, `get_or_create_admin_topic`, `get_or_create_chat_log_topic`, `log_user_chat`, `log_bot_event`, `_safe_int` |
| `chat_middleware.py` | трансляция ЛС в топик | `ChatLoggingMiddleware` (outer, только `chat.type == "private"`), `_describe_non_text`, `BotResponseLoggingMiddleware` (объявлен, **не подключён**) |
| `error_handler.py` | единая точка логирования/ошибок | `setup_logging_and_errors(dp)`, `global_error_handler` |
| `chat_check.py` | членство в чатах | `get_user_clans`, `is_chat_admin` |
| `clan_account_service.py` | твинки и конфликты входа | `init_clan_account_tables`, `create_or_get_conflict`, `get_conflict`, `resolve_conflict`, `add_twink`, `get_clan_twinks`, `get_all_twinks`, `get_twink_by_tag`, `set_twink_role`, `delete_twink`, `update_twink`, `move_main_account`, `assign_admin_role` |
| `roster_sync.py` | закрепы и кубки | `sync_roster_msg`, `sync_roster_after_member_change`, `sync_all_rosters`, `auto_update_trophies_task`, `auto_refresh_timer_task`, `_remember_target`, `_target_is_current` |
| `stats_collector.py` | сбор истории боёв | `collect_once`, `collect_active_once`, `auto_collect_stats_task`, `auto_collect_active_task` |
| `username_monitor.py` | сверка Telegram-идентичности | `check_and_update_usernames`, `update_telegram_identity`, `update_just_username`, `_get_current_user`, `_notify_presidents`, `_president_ids` |
| `composition_departure_monitor.py` | 24 ч таймаут лидерства | `process_due_composition_departures`, `composition_departure_monitor_task`, `_is_in_network_telegram`, `_is_in_network_game` |
| `formatting.py` | тексты и ростор | `format_roster`, `format_push_goal_list`, `welcome_text`, `ranked_rank_label`, `tg_link`, `build_push_goal_text`, `PUSH_GOAL_TEXTS`, `PUSH_GOAL_TEMPLATES` |
| `list_format.py` | альтернативный рендер списка | `format_clan_roster` |
| `keyboards.py` | Reply/Inline-клавиатуры | `main_menu`, `admin_panel_keyboard`, `admin_participants_keyboard`, `admin_scrims_keyboard`, `admin_members_keyboard`, `admin_push_keyboard`, `choose_clan_keyboard`, `push_goal_keyboard`, `confirm_push_goal_keyboard`, `launch_push_confirm_keyboard`, `proposals_list_keyboard`, `proposal_actions_keyboard`, `appoint_role_keyboard`, `notify_undecided_keyboard`, `confirm_notify_keyboard`, `push_players_keyboard`, `push_player_goal_keyboard` |
| `command_menu.py` | меню «/» по scope | `BASE_COMMANDS`, `PRIVATE_COMMANDS`, `ADMIN_PRIVATE_COMMANDS`, `OWNER_COMMANDS`, `ADMIN_CHAT_COMMANDS`, `ADMIN_ROLES`, `collect_admin_roles`, `update_user_command_menu`, `setup_bot_commands` (алиас `setup_command_menu`) |
| `notify_settings.py` | флаги ЛС-уведомлений | `is_muted`, `set_muted`, `mute_state`, `state_text`, `KINDS=("tournaments","scrims")`, `TOURNAMENT_MUTE_HINT`, `SCRIM_MUTE_HINT` |
| `push_limiter.py` | дедлайн смены пуш-цели | `is_locked`, `get_locked_users` |

Ключи `system_settings`, которые пишут утилиты (см. `docs/databases.md`):
`topic_id_*`, `admin_topic_{id}`, `topic_id_users_chat`, `topic_id_bot_events`,
`roster_target_chat_{clan}`, `roster_target_thread_{clan}`, `dm_mute*_{uid}`.

Отдельно: **антиспам-middleware в проекте отсутствует.** В `utils/` нет ни throttling, ни
flood-control; единственные outer-middleware — `ChatLoggingMiddleware` (логирование ЛС).

---

## 7. Инфраструктура, деплой, бэкапы

### 7.1. Зависимости

`requirements.txt`: `aiogram>=3.4.0`, `aiosqlite>=0.20.0`, `pydantic>=2.0`, `apscheduler>=3.10.0`, `Pillow>=10.0.0`.

Важно: `aiohttp` (используется в `services/api_service.py` и `db_manager.py`) в списке **нет** —
он приходит транзитивно с `aiogram`. `update.sh` считает критичными ровно пять пакетов
(`MODULES = {aiogram, aiosqlite, pydantic, apscheduler, pillow}`) и **отменяет перезапуск**,
если любого из них нет в `requirements.txt`.

### 7.2. Локальный запуск

| Файл | Поведение |
|---|---|
| `start.bat` | всегда пересоздаёт `venv` на Python 3.13, ставит `aiogram aiosqlite pydantic apscheduler` (без `aiohttp` и `Pillow`), запускает `main.py` без авто-перезапуска |
| `Strat2.bat` | создаёт `venv` только если его нет, ставит те же пакеты **плюс `aiohttp`**, запускает `main.py` в бесконечном цикле (`:LOOP`, пауза 3 с) |

Для отрисовки сеток турниров нужен `Pillow` (`handlers/admin_features/bracket_image.py`) —
ни один `.bat` его не ставит.

### 7.3. Деплой на сервер

`deploy_server.bat`:
1. `git push VigarikSQD master` (при ошибке — выход);
2. `ssh root@<server> "cd ~/VigarikSQD && chmod +x update.sh && ./update.sh"`;
3. опционально `ssh -t root@<server> "screen -r vigarik_bot"` для просмотра логов.

`update.sh` (`set -euo pipefail`):
1. требует наличия `server_secrets.env`, иначе `exit 1`;
2. сохраняет `PRESERVE_FILES = admins.txt, server_secrets.env, config_local.py` во временный каталог,
   `trap` возвращает их даже при падении; для секретов ставит `chmod 600`;
3. `git fetch origin` + `git reset --hard origin/master` (жёсткий сброс рабочего дерева);
4. проверка токенов через `utils.secrets.require_*`;
5. проверка `venv/bin/python`, восстановление `pip` при отсутствии, проверка непустого `requirements.txt`;
6. `pip install -r requirements.txt` до 3 попыток, затем `pip check` (не блокирует);
7. жёсткая проверка: каждый пакет из `requirements.txt` установлен **и импортируется**
   (`pillow → PIL`); при провале старый процесс продолжает работать, деплой стопится;
8. перезапуск: `screen -S vigarik_bot -X quit`, `screen -dmS vigarik_bot venv/bin/python main.py`,
   проверка `screen -list`, при неудаче — запуск в текущем терминале и `exit 1`.

Ограничение: шаг 3 выполняется при живом боте и **не** делает бэкап `.db`-файлов
(WAL-файлы `*.db-wal`/`*.db-shm` тоже не сохраняются).

`manage_database.bat` — `ssh -t root@<server> "cd /root/VigarikSQD && ./venv/bin/python db_manager.py"`
(интерактивная панель БД на сервере).

`push_to_git.bat` — `git status --short`, подтверждение, `git add -A` (добавляет **всё**, включая
случайные файлы), `git commit -m`, `git push VigarikSQD master`.

`add_member_squad.bat` — точечный сценарий: при отсутствии локального `vigarik.db` качает его
`scp` с сервера, делает `vigarik.db.backup_YYYYMMDD_HHMMSS`, генерирует временный python-скрипт
с UPSERT в `members`, по подтверждению загружает БД назад и перезапускает `screen`-сессию.
Внутри файла жёстко прошиты данные конкретного игрока и адрес сервера — это одноразовая утилита.

### 7.4. Бэкапы файлов

`backup_manager.py` (библиотека) + `backup_tool.py` (CLI):

| Функция | Назначение |
|---|---|
| `ensure_backup_dir()` | создаёт `backups/` |
| `create_backup(file_path)` | копия в `backups/<stem>_YYYYMMDD_HHMMSS<ext>` |
| `list_backups(file_name_filter)` | список с размером и mtime |
| `restore_backup(backup_path, restore_path)` | восстановление, перед этим бэкапит текущую версию |
| `cleanup_old_backups(keep_count=5)` | оставляет N последних версий на файл |
| `print_backups_info()` | таблица в консоль |

CLI: `python backup_tool.py status|backup <file>|restore <path> [dest]|cleanup [N]|help`.
`backups/` и `backup_*/` в `.gitignore`; `BACKUP_GUIDE.md` — пользовательская инструкция.
Бэкапятся **файлы, не базы**; `.db` в `backups/` не попадают.

### 7.5. Обслуживание БД и разовые скрипты

| Файл | Что делает | Нюанс |
|---|---|---|
| `db_manager.py` | меню: показать/найти/добавить/изменить/удалить участника, массовый импорт `Telegram_ID #TAG` | `from config import BS_API_TOKEN` — такого имени в `config.py` больше нет, запускать только через `db_manager_launcher.py`; синхронный `sqlite3` рядом с ботом → риск `database is locked` |
| `db_manager_launcher.py` | подставляет `config.BS_API_TOKEN = config.BRAWL_API_TOKEN` в памяти и делает `runpy.run_path("db_manager.py")` | падает с `RuntimeError`, если токен пуст |
| `db_admin.py` | упрощённое меню над `members` | поиск использует `strftime('%s', user_id)` — по `user_id` не находит |
| `fix_db.py` | `ALTER TABLE members ADD COLUMN ranked_elo` | в `init_db()` эта колонка уже есть в `CREATE TABLE`; скрипт остаётся идемпотентным через `except` |
| `clean_db.py` | удаляет дубликаты `league_invites` | путь к БД зашит абсолютным путём другой машины |
| `tg_id_finder.py` | отдельный мини-бот: список `@username` → Telegram ID | собственный хардкод-токен в исходнике (файл в `.gitignore`); токен считать скомпрометированным |
| `test.py` | быстрый `sqlite3.connect("vigarik.db")` для проверки файла | в `.gitignore` |
| `tools/seed_test_data.py` | 12 тестовых турниров (1v1/2v2/3v3/showdown × registration/running/finished) и 5 скримов; пишет в отдельную БД (`D:\Tmp\opencode\seed_tournaments.db`), `league/league.db` запрещена без `--force` | подменяет `LEAGUE_DB_PATH`, вызывает `league.league_db.init_league_db()` и `tournament_db.init_tournament_tables()`; запуск бота на тестовой БД — через ту же переменную |

---

## 8. Архитектурные инварианты и подводные камни

1. **Порядок роутеров критичен**: `admin_main_router` и `reg_router` — до `chat_events`;
   иначе админ-кнопки и ввод твинков перехватываются групповым сборщиком.
2. **Токены только из `server_secrets.env`/env.** `config.py` намеренно не хранит токенов;
   `utils/secrets.py` отдаёт приоритет файлу, а не окружению.
3. **`config.BS_API_TOKEN` не существует.** Любой старый скрипт с этим импортом должен идти
   через `db_manager_launcher.py`, иначе `ImportError`.
4. **`vigarik.db` требует UNIQUE-индексов на `members.user_id` и `members.player_tag`.**
   Код использует `ON CONFLICT(user_id)`, а `CREATE TABLE` в `database.py` объявляет только
   `username TEXT UNIQUE`; уникальные индексы `idx_members_user_id`, `idx_members_player_tag`
   существуют только в рабочей БД. Пересоздание базы «с нуля» по `init_db()` сломает upsert.
5. **HTML везде.** `parse_mode=HTML` задан на `Bot`; любой пользовательский текст обязан идти
   через `html_decoration.quote` (это делают `formatting.py`, `admin_logger.py`, `roster_sync.py`).
6. **Логирование ЛС не должно ломать обработку**: `ChatLoggingMiddleware` глушит свои исключения
   и всегда вызывает `handler`.
7. **`global_error_handler` возвращает `True`** — ошибки не всплывают, апдейт считается закрытым;
   отладка только по traceback в логе и `bot_events.log`.
8. **Нет graceful shutdown** — фоновые задачи и WAL-запись обрываются рестартом.
9. **Brawl API без ретраев и кэша**; при сбое API `auto_update_trophies_task` не удаляет игрока
   (защита: два подряд `no club` + `NO_CLUB_CONFIRMATIONS`), а `composition_departure_monitor`
   откладывает передачу лидерства, если API вернул `None`.
10. **Hot-reload конфигурации неполный**: модули с `from config import ...` держат старые значения
    до рестарта; `/reload_config` доступна только ID `7899153362`, хотя `OWNER_IDS` содержит два.
11. **Пути к БД относительны** (`vigarik.db`, `player_stats.db`, `game_clans.db`) — бот должен
    запускаться из корня проекта, иначе создаст пустые базы рядом с текущим каталогом.
12. **`aiohttp` не в `requirements.txt`**, `Pillow` не ставится `.bat`-файлами — при переносе
    на чистую машину проверяйте оба пакета.
13. **`git reset --hard origin/master` в `update.sh`** стирает локальные правки на сервере;
    сохраняются только `admins.txt`, `server_secrets.env`, `config_local.py`.
14. **`push_to_git.bat` делает `git add -A`** — перед запуском проверяйте `git status`, чтобы
    не отправить в репозиторий лишние файлы.
15. **`tools/seed_test_data.py` защищён**: писать в `league/league.db` можно только с `--force`.
