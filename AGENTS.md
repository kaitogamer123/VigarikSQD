# AGENTS.md — Руководство по проекту VigarikBot для AI-агентов

> **VigarikBot (`@VGStatsBot`)** — Telegram-бот на Python 3 + `aiogram 3` + `aiosqlite` + `aiohttp` + `Pillow` + `APScheduler` для управления сетью кланов **ViGarik Squad** в Brawl Stars (регистрация по тегу, живые ростеры, личная статистика боёв, сезонные цели пуша, админка, турниры с PNG-сетками, составы/скримы/MMR и биржа LFT).

Этот файл — **точка входа**. Для глубоких деталей читай только нужный справочник из `docs/`, не загружая в контекст весь код.

---

## 1. Карта документации (`docs/`)

| Файл | Когда читать |
|---|---|
| [`docs/architecture.md`](docs/architecture.md) | Запуск (`main.py`), порядок роутеров/middleware, `config.py`, `utils/secrets.py`, Brawl Stars API, все фоновые задачи, карта `utils/*`, деплой (`update.sh`, `*.bat`) и бэкапы |
| [`docs/databases.md`](docs/databases.md) | Все SQLite-базы (`vigarik.db`, `player_stats.db`, `game_clans.db`, `league/league.db` + турниры), полные схемы таблиц, связи между БД, индексы и миграции |
| [`docs/handlers-and-push.md`](docs/handlers-and-push.md) | Пользовательские команды (`Commands/*`), общие хендлеры (`handlers/*.py`), регистрация, конфликты кланов, чат-события, предложки и вся система сезонного пуша (`push_system/*`) |
| [`docs/admin-and-tournaments.md`](docs/admin-and-tournaments.md) | Админ-панель (`handlers/admin_features/*`), модерация, твинки, управление кланами, системные команды, полный жизненный цикл турниров, `bracket.py`, `bracket_image.py` и `tournament_db.py` |
| [`docs/league-system.md`](docs/league-system.md) | Модуль `league/*`: составы (4 слота), верификация, заместители, заявки/приглашения, скримы и MMR, биржа LFT (`search.py`), `watchdog.py` и `league_db.py` |
| [`readme.md`](readme.md) | Пользовательская документация, список команд, запуск и деплой |
| [`BACKUP_GUIDE.md`](BACKUP_GUIDE.md) | Руководство по `backup_manager.py` / `backup_tool.py` |

---

## 2. Быстрая навигация: «что где искать»

| Задача | Основные файлы |
|---|---|
| Точка входа, роутеры, фоновые задачи, `/reload_config`, `/SetupBotVigarikThreads`, `get_id` | `main.py` |
| Конфиг кланов, чатов, топиков, ролей и секретов | `config.py`, `utils/secrets.py`, `utils/permissions.py` |
| Основная БД (`members`, `push_goals`, `roster_messages`, `system_settings`, твинки) | `database.py` (`vigarik.db`) |
| Накопительная история боёв и сборщик статистики | `player_stats_db.py` (`player_stats.db`), `utils/stats_collector.py` |
| Клиент Brawl Stars API | `services/api_service.py` |
| Автосинхронизация ростеров, кубков и уходов из клана | `utils/roster_sync.py`, `utils/clan_account_service.py`, `utils/composition_departure_monitor.py` |
| Старт, меню, регистрация, смена ника, предложки, конфликты кланов, события чатов | `handlers/start.py`, `registration.py`, `change_name.py`, `proposals.py`, `clan_conflicts.py`, `chat_events.py`, `clan_list.py` |
| Команды статистики (`/profileBS`, `/ProfileBSOther`, `/ClanTopPush`, `/inactive`) | `Commands/trophies_game.py`, `Commands/clan_stats.py`, `Commands/inactive.py` |
| Сезонный пуш (`/EventStarted`, `/MinTop`, `/PushReport`, `/start_season`, `/check_season`) | `push_system/handlers.py`, `services.py`, `control.py` |
| Админка (меню, модерация, `/whoisntRegistr`, твинки, объявления, системные) | `handlers/admin_features/panel.py`, `moderation.py`, `clan_management.py`, `twinks.py`, `announcements.py`, `system.py`, `membership.py` |
| Турниры (создание, регистрация, сетка, PNG-рендер, результаты, БД) | `handlers/admin_features/tournament_*.py`, `bracket.py`, `bracket_image.py` |
| Составы, замы, скримы, MMR, LFT-биржа, watchdog | `league/handlers.py`, `competitive.py`, `league_db.py`, `scrims.py`, `scrim_results.py`, `search.py`, `watchdog.py` |
| Деплой, бэкапы, консольная работа с БД | `update.sh`, `deploy_server.bat`, `backup_manager.py`, `db_manager_launcher.py` |

---

## 3. Критические инварианты (не нарушать при правках)

### Архитектура и роутеры
1. **Порядок подключения роутеров в `main.py` обязателен**:
   `clan_stats` → `competitive` → `start` → `admin_features` → `registration` → `league` → `proposals` → `push_system` → `clan_conflicts` → `change_name` → `trophies` → `inactive` → `clan_list` → `chat_events`.
   - `clan_stats` должен быть **первым** (regex `/clantoppush`).
   - `chat_events` должен быть **последним** (широкий групповой фильтр `~F.text.startswith("/")`).
2. **Дубли хендлеров и перекрытие**:
   - `main.py` регистрирует `/reload_config`, `/SetupBotVigarikThreads` и текстовый `get_id` **до роутеров** — они перекрывают одноимённые хендлеры в `handlers/admin_features/system.py`.
   - `twinks.py` перекрывает кнопку `👥 Управление участниками` раньше `panel.py`.
3. **FSM хранится в памяти** (`Dispatcher()` без persistent storage) — состояния не переживают рестарт. Любой новый FSM-ввод в турнирах должен иметь guard `F.text.startswith("/") | F.text.in_(TOURNAMENT_GUARD_TEXTS)`.
4. **`RegistrationState` объявлен в `handlers/start.py`**, а обрабатывается в `handlers/registration.py` — не разрывать импорт.
5. **Глобальный error handler** (`utils/error_handler.py`) возвращает `True` и глушит исключения — ошибки ищи в traceback/`bot_events.log`.
6. **Hot-reload `/reload_config` неполный**: модули с `from config import CLAN_TAGS/...` сохраняют старые значения до полного перезапуска.

### Базы данных
7. **Четыре активные БД**: `vigarik.db`, `player_stats.db`, `game_clans.db` (fallback), `league/league.db` (в ней же таблицы турниров). Все `*.db` в `.gitignore`.
8. **Разный формат тегов**: `vigarik.db` хранит `#TAG`, а `player_stats.db` — `TAG` (без `#`). Любое сопоставление обязано нормализовать через `REPLACE(UPPER(player_tag), '#', '')`.
9. **`vigarik.db.members` требует UNIQUE-индексов `idx_members_user_id` и `idx_members_player_tag`**: код делает `ON CONFLICT(user_id)`, хотя `CREATE TABLE` объявляет только `username TEXT UNIQUE`. Не пересоздавать `vigarik.db` без этих индексов.
10. **Разделение записи**: в `vigarik.db` писать только через `database.py`; в `league/league.db` — через `league/league_db.py` и `handlers/admin_features/tournament_db.py`.
11. **`db_manager.py` запускать только через `db_manager_launcher.py`**: напрямую он падает с `ImportError`, т.к. `config.BS_API_TOKEN` удалён.

### Бизнес-логика (пуш, составы, скримы, турниры)
12. **Сезонный пуш (`push_system`)**:
    - Работает для **обоих кланов** (`squad` и `academy`), у каждого свои коэффициенты и ключ снимка старта в `system_settings` (`push_season_start` и `push_season_start_academy`).
    - `launch_push_vote` вызывает `clear_old_push_data()`, **удаляя `push_goals` и `push_pending`** перед рассылкой.
    - Порог нормы = `int(топ-1 / coef)` по `members.trophies` среди `registered=1`; в `/check_season` ТОП-1 всегда автоматически выполняет норму.
13. **Составы (`league/`)**:
    - Состав = ровно **4 строки** `league_members`; лидер всегда в `slot_index=1` + `leagues.leader_id`.
    - Верификация требует ≥3 занятых слота **и** ≥3 участника в клане (`VERIFICATION_MIN_MEMBERS = 3`). После любого уменьшения состава обязателен `enforce_verification_requirement`.
    - Права замов проверяются только через `league_deputies` + `has_management_permission`; скримы/верификация/передача/роспуск — только лидер.
    - Скрытые тестеры (`hidden=1` в `leagues`, `leader_id < 0` в турнирах): им нельзя слать боевые ЛС.
14. **Скримы и LFT**:
    - MMR меняется **только** в `complete_scrim`, начисляется **за карту** (`normal: +10/-7`, `random: +15/-10`, `friendly: 0/0`).
    - Скрим завершается только при двух совпавших счётах и ≥1 скриншоте от каждой стороны; при расхождении результаты сбрасываются в `scheduled`.
    - Ограничение «не играть 2 раза подряд» — только для `random`.
    - Вступление игрока в состав всегда отключает его LFT-анкету.
15. **Турниры (`handlers/admin_features/tournament_*.py`)**:
    - Старт возможен только из `registration` (`set_tournament_status` атомарен).
    - Слоты плей-ина нумеруются подряд; следующий слот `(round+1, (slot+1)//2)`, нечёт → `team_a`, чёт → `team_b`.
    - `create_match(partial=True)` нельзя превращать в `bye`.
    - `_repost_bracket` через 48 ч пересоздаёт сообщение и обязан обновить `tournament_posts.message_id`.
    - Боевые анонсы требуют предварительной настройки топика через `/set_tournament_topic` (`config.TOURNAMENT_TOPICS` не существует).
16. **Защита от ложных киков при сбоях BS API**:
    - Удаление из клана срабатывает только после 2 подряд пустых ответов `club` (`NO_CLUB_CONFIRMATIONS = 2`).
    - У Brawl Stars API (`services/api_service.py`) нет встроенных ретраев и обработки `429` — соблюдай паузы между массовыми запросами.

---

## 4. Известные баги и технические долги (учитывай при правках)

- `push_system/handlers.py`: вызывается `admin_push_keyboard()` без импорта → `NameError` в 4 ветках (отмена/сохранение минималок, возврат).
- `handlers/admin_features/system.py`: `/SetupBotVigarikThreads` падает на `message.answer(report, report_type="HTML")` (опечатка вместо `parse_mode`), но перекрывается хендлером из `main.py`.
- `handlers/admin_features/moderation.py` и `panel.py`: в `run_username_check` и кнопке `🔄 Проверить юзернеймы` нет повторной проверки прав; в `appoint_receive_user` не перепроверяется `can_appoint_admins`. Права хранятся в двух местах (`vigarik.db` + `admins.txt`).
- `handlers/proposals.py`: callback `proposal:back` без обработчика.
- `main.py`: нет graceful shutdown (`@dp.shutdown`, остановки `scheduler` и отмены `asyncio.Task`).
- `requirements.txt`: отсутствует `aiohttp`; `Pillow` не ставится `.bat`-скриптами (при этом `update.sh` проверяет 5 критичных пакетов).
- `update.sh`: делает `git reset --hard origin/master` при живом боте и не бэкапит `*.db` (`-wal`/`-shm`).
- `push_to_git.bat`: использует `git add -A` — проверяй `git status` перед пушем.
- Дублирование `OWNER_IDS`: заданы в `config.py`, локально в `push_system`/`chat_events` и жёстко (`7899153362`) в `main.py`/`registration.py`.
- Мёртвый код: `utils/push_limiter.py`, `BotResponseLoggingMiddleware`, `is_dm_muted`, `choose_clan_keyboard`; кнопки `✏️ Изменить текущий ник` и `📊 Списки участников кланов` не выводятся ни одной клавиатурой.

---

## 5. Правила безопасности для агентов

1. **Никогда не читай, не логируй и не коммить** содержимое `.env`, `server_secrets.env`, `admins.txt` и `tg_id_finder.py` (в последнем есть зашитый токен, файл в `.gitignore`).
2. **Не трогай продакшн-файлы `*.db`** вручную без бэкапа (включая `-wal` и `-shm`). Для тестов используй `LEAGUE_DB_PATH` и `tools/seed_test_data.py`.
3. При добавлении/изменении команд, таблиц БД, callback-префиксов или правил пуша/MMR **синхронно обновляй** соответствующий файл в `docs/` и при необходимости `readme.md` / `AGENTS.md`.
