# Базы данных VigarikBot

Справочник по SQLite-базам проекта: карта файлов, схемы таблиц, связи, миграции.
Источник истины — `database.py`, `player_stats_db.py`, `game_database.py`,
`utils/clan_account_service.py`, `utils/username_monitor.py`,
а также фактическая схема рабочей `vigarik.db` (`sqlite_master`).

Движок: SQLite через `aiosqlite` (в `db_manager.py`, `db_admin.py`, `fix_db.py`, `clean_db.py`,
`add_member_squad.bat`, `test.py` — синхронный `sqlite3`).

---

## 1. Карта баз

| Файл | Константа | Статус | Кто открывает | Назначение |
|---|---|---|---|---|
| `vigarik.db` | `database.DB_PATH` | **рабочая** | `database.py`, `utils/username_monitor.py`, `utils/push_limiter.py`, `utils/clan_account_service.py`, `db_manager.py`, `db_admin.py`, `fix_db.py`, `add_member_squad.bat`, `test.py` | участники, предложки, пуш-цели, твинки, конфликты входа, кэш ID сообщений и настроек |
| `player_stats.db` | `player_stats_db.STATS_DB_PATH` | **рабочая** | `player_stats_db.py`, `utils/stats_collector.py`, `Commands/trophies_game.py` | накопительная история боёв и база отсчёта кубков/ELO |
| `game_clans.db` | `game_database.GAME_DB_PATH`, дубль в `Commands/trophies_game.py` | **полу-legacy** | `game_database.init_game_db()` (создание), `Commands/trophies_game._game_db_stats()` (чтение) | клан-трекер кубков (`clan_players`); писателей в репозитории нет, таблица остаётся пустой |
| `league/league.db` (или `$LEAGUE_DB_PATH`) | `league.league_db.DB_PATH` | **рабочая** | `league/*`, `handlers/admin_features/tournament_db.py`, `clean_db.py`, `tools/seed_test_data.py` | лиги, составы, скримы, заявки, ожидания выхода лидеров + турниры (см. §5–6) |
| `club_bot.db`, `_saved_dbs/*.db`, `_saved_dbs/*.bak-*`, `vigarik.db.backup_*` | — | **legacy/снапшоты** | никто в коде | старые копии и ручные дампы (`_saved_dbs/vigarik.db`, `league.db`, `club_bot.db`, `vigarik_from_bot.db`, `vigarik_from_db_dir.db`) |

Все `*.db` исключены из git (`.gitignore`), поэтому рабочая схема на сервере может отличаться
от «свежей», построенной по коду (см. §4.1).

---

## 2. `vigarik.db`

Открытие: `database.py` использует `DB_PATH = "vigarik.db"` (относительно рабочего каталога).
`init_db()` ставит `PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;`.

### 2.1. `members` — участники сети кланов

| Колонка | Тип / default | Смысл |
|---|---|---|
| `user_id` | `INTEGER` | Telegram ID; **UPSERT-ключ** (`ON CONFLICT(user_id)`) |
| `username` | `TEXT UNIQUE` | Telegram-тег без `@`; NULL, если тега нет |
| `first_name` | `TEXT` | имя из Telegram |
| `last_name` | `TEXT` | фамилия из Telegram |
| `game_nick` | `TEXT` | ник в Brawl Stars (приходит из API) |
| `player_tag` | `TEXT` | тег BS **с `#` и в верхнем регистре** (`upsert_member` делает `strip().upper()`) |
| `trophies` | `INTEGER DEFAULT 0` | текущие кубки |
| `ranked_elo` | `INTEGER DEFAULT 0` | `rankedElo` из API |
| `ranked_rank_name` | `TEXT DEFAULT ''` | название ранга |
| `ranked_season_max_rank` | `TEXT DEFAULT ''` | лучший ранг сезона |
| `ranked_season_max_elo` | `INTEGER DEFAULT 0` | лучший ELO сезона |
| `clan` | `TEXT` | ключ клана: `squad` / `academy` / `events` / NULL |
| `role` | `TEXT DEFAULT 'member'` | роль из `config.ROLES` |
| `registered` | `INTEGER DEFAULT 0` | 1 — попадает в списки |
| `hidden` | `INTEGER DEFAULT 0` | 1 — скрытый тестер |
| `joined_at` | `TEXT DEFAULT (datetime('now'))` | дата первой регистрации |
| `clan_joined_at` | `TEXT` | дата входа в текущий клан (для статистики «с момента входа») |
| `updated_at` | `TEXT DEFAULT (datetime('now'))` | последнее обновление строки |

Индексы, существующие в рабочей БД (созданы вне `database.py`, вручную):
`idx_members_user_id` — `UNIQUE(user_id)`, `idx_members_player_tag` — `UNIQUE(player_tag)`.

Чтение/запись (`database.py`):

| Функция | Поведение |
|---|---|
| `get_member(user_id)` | `SELECT *` по `user_id`, `dict` или `None` |
| `upsert_member(...)` | атомарный UPSERT по `user_id`; пустые (`None`) поля не затирают старые (`CASE WHEN ? IS NOT NULL`); `player_tag` → upper, `username` → без `@`; при смене клана пишет `clan_joined_at`; скрытому тестеру принудительно `role='president', registered=1, clan=NULL` |
| `update_member_ranked(...)` | точечно `ranked_elo / ranked_rank_name / ranked_season_max_rank / ranked_season_max_elo` (`COALESCE`-семантика через `CASE`), обновляет `updated_at` |
| `get_clan_members(clan)` | `registered=1 AND COALESCE(hidden,0)=0`, сортировка роль → кубки DESC → `joined_at` |
| `get_all_members()` | все, кроме `hidden`, `ORDER BY clan, role` |
| `get_unregistered_members(clan=None)` | `game_nick IS NULL OR ''` (без hidden) |
| `remove_member(user_id)` | `DELETE` строки |

Обходят `database.py` и пишут напрямую:
`utils/username_monitor.update_telegram_identity` (сначала обнуляет `username` у прежнего владельца
из-за `UNIQUE(username)`, затем пишет `username/first_name/last_name`),
`utils/clan_account_service.move_main_account` (`clan`, `registered=1`, `joined_at`, `clan_joined_at`),
`utils/clan_account_service.assign_admin_role` (`role`), `db_manager.py` (полный UPSERT + массовый импорт).

### 2.2. `proposals` — предложения игроков

| Колонка | Тип / default |
|---|---|
| `id` | `INTEGER PRIMARY KEY AUTOINCREMENT` |
| `from_id` | `INTEGER NOT NULL` (Telegram ID автора) |
| `text` | `TEXT` |
| `media_json` | `TEXT` — JSON-массив вложений |
| `sent_at` | `TEXT DEFAULT (datetime('now'))` |
| `status` | `TEXT DEFAULT 'pending'` |

Функции: `add_proposal` (возвращает `lastrowid`), `get_proposals(status="pending")`
(распаковывает `media_json` в список), `get_proposal(id)`, `update_proposal_status(id, status)`.

### 2.3. `push_goals` — цель сезона

| Колонка | Тип / default |
|---|---|
| `user_id` | `INTEGER PRIMARY KEY` |
| `goal` | `TEXT` (`trophies` / `league`) |
| `chosen_at` | `TEXT DEFAULT (datetime('now'))` |
| `season_id` | `TEXT DEFAULT 'current'` |

Функции: `save_push_goal(user_id, goal, season_id)` — проверяет дедлайн
`config.PUSH_CHANGE_DEADLINE_DAYS` (2 дня) по `chosen_at` и возвращает `False`, если менять уже нельзя;
UPSERT по `user_id`. `get_push_goal(user_id)`; `get_push_goals()` — `LEFT JOIN members`
(`user_id, username, game_nick, clan, trophies, goal, chosen_at, season_id`);
`clear_old_push_data()` — `DELETE` из `push_goals` и `push_pending` перед новым сезоном.

### 2.4. `push_pending` — очередь опроса цели

| Колонка | Тип / default |
|---|---|
| `user_id` | `INTEGER PRIMARY KEY` |
| `season_id` | `TEXT DEFAULT 'current'` |

Функции: `add_push_pending` (`INSERT OR IGNORE`), `clear_old_push_data`.

### 2.5. `roster_messages` — ID закреплённого сообщения ростера

| Колонка | Тип |
|---|---|
| `clan` | `TEXT PRIMARY KEY` |
| `message_id` | `INTEGER` |

Функции: `save_roster_message_id(clan, message_id)` (UPSERT), `get_roster_message_id(clan)`.
Целевой чат/топик в этой таблице **не** хранится — он в `system_settings`
(`roster_target_chat_{clan}`, `roster_target_thread_{clan}`), см. `utils/roster_sync._remember_target`.

### 2.6. `system_settings` — динамические настройки

| Колонка | Тип |
|---|---|
| `key` | `TEXT PRIMARY KEY` |
| `value` | `TEXT` |

Функции: `set_setting(key, value)` (UPSERT, `str(value)`), `get_setting(key)`.

Известные ключи:

| Ключ | Пишет | Смысл |
|---|---|---|
| `topic_id_main_admin`, `topic_id_squad`, `topic_id_academy`, `topic_id_events` | `main.cmd_setup_threads_direct`, `admin_logger` | топики логов админки по категориям |
| `topic_id_users_chat` | `admin_logger.get_or_create_chat_log_topic` | топик трансляции ЛС |
| `topic_id_bot_events` | `admin_logger.log_bot_event` | топик системных событий/ошибок |
| `admin_topic_{admin_id}` | `admin_logger.get_or_create_admin_topic` | персональный топик админа |
| `roster_target_chat_{clan}`, `roster_target_thread_{clan}` | `roster_sync._remember_target` | фактический чат/топик закрепа |
| `dm_mute_{uid}` | `notify_settings.set_muted` | «выключить все уведомления» |
| `dm_mute_tournaments_{uid}` | `notify_settings.set_muted` | мьют турниров |
| `dm_mute_scrims_{uid}` | `notify_settings.set_muted` | мьют скримов |

При `TelegramBadRequest: thread not found` логгеры очищают соответствующий ключ (`set_setting(..., "")`).

### 2.7. `member_twinks` — твинки (создаётся в `utils/clan_account_service.init_clan_account_tables`)

| Колонка | Тип / default |
|---|---|
| `id` | `INTEGER PRIMARY KEY AUTOINCREMENT` |
| `owner_user_id` | `INTEGER NOT NULL` — владелец (FK-связи нет, логически → `members.user_id`) |
| `player_tag` | `TEXT NOT NULL UNIQUE` — тег **с `#`** |
| `game_nick` | `TEXT NOT NULL` |
| `trophies` | `INTEGER DEFAULT 0` |
| `clan` | `TEXT NOT NULL` |
| `role` | `TEXT NOT NULL DEFAULT 'member'` (добавлена миграцией `ALTER TABLE`) |
| `created_at` | `TEXT DEFAULT (datetime('now'))` |
| `updated_at` | `TEXT DEFAULT (datetime('now'))` |

Индекс: `idx_member_twinks_clan ON member_twinks(clan, trophies DESC)`.

Функции: `add_twink` (в `BEGIN IMMEDIATE`; запрещает тег, уже занятый основным аккаунтом
в `members`, и тег другого владельца), `get_clan_twinks(clan)` (`LEFT JOIN members` по
`owner_user_id`), `get_all_twinks`, `get_twink_by_tag` (нормализация `#`/регистр),
`set_twink_role` (роль отображения, не права в Telegram), `delete_twink`,
`update_twink(player_tag, game_nick, trophies, clan=None)`.

### 2.8. `clan_entry_conflicts` — конфликты входа в чат другого клана

| Колонка | Тип / default |
|---|---|
| `id` | `INTEGER PRIMARY KEY AUTOINCREMENT` |
| `user_id` | `INTEGER NOT NULL` |
| `old_clan` | `TEXT` |
| `new_clan` | `TEXT NOT NULL` |
| `username` | `TEXT` |
| `status` | `TEXT DEFAULT 'pending'` |
| `resolution` | `TEXT` |
| `resolved_by` | `INTEGER` (Telegram ID админа) |
| `created_at` | `TEXT DEFAULT (datetime('now'))` |
| `resolved_at` | `TEXT` |

Индекс: `idx_clan_entry_conflicts_pending ON (user_id, new_clan, status)`.
Функции: `create_or_get_conflict` (переиспользует `pending`), `get_conflict`, `resolve_conflict`.

---

## 3. `player_stats.db`

Открытие: `STATS_DB_PATH = "player_stats.db"`, `init_player_stats_db(force=False)` идемпотентна
(флаг `_INITIALIZED`), ставит `WAL` + `synchronous=NORMAL`.
Все рабочие запросы идут с `timeout=20.0`.

### 3.1. `battles`

| Колонка | Тип / default | Смысл |
|---|---|---|
| `id` | `INTEGER PRIMARY KEY AUTOINCREMENT` | |
| `player_tag` | `TEXT NOT NULL` | тег **без `#`**, upper (`norm_tag`) |
| `battle_time` | `TEXT NOT NULL` | UTC `YYYY-MM-DD HH:MM:SS` (`_battle_time_iso`) |
| `mode` | `TEXT` | `event.mode` / `battle.mode` / `unknown` |
| `map` | `TEXT` | `event.map` / `Unknown map` |
| `battle_type` | `TEXT` | `battle.type` как есть (`ranked`, `soloRanked`, `teamRanked`, …) |
| `result` | `TEXT` | `victory`/`defeat`/`draw`/`''` |
| `rank` | `INTEGER` | место в Столкновении/дуэлях |
| `duration` | `INTEGER` | секунды |
| `trophy_change` | `INTEGER DEFAULT 0` | изменение кубков (может быть вычислено по дельте профиля) |
| `ranked_elo_change` | `INTEGER` | изменение ранкед-очков (только solo/teamRanked) |
| `brawler` | `TEXT DEFAULT ''` | бравлер игрока (миграция) |
| `star_player` | `INTEGER DEFAULT 0` | 1 — звезда матча (миграция) |

Ограничения/индексы: `UNIQUE(player_tag, battle_time, mode, map)`, `idx_battles_tag_time(player_tag, battle_time)`.

### 3.2. `players_tracked`

| Колонка | Тип / default |
|---|---|
| `player_tag` | `TEXT PRIMARY KEY` (без `#`) |
| `game_nick` | `TEXT` |
| `first_seen` | `TEXT DEFAULT (datetime('now'))` |
| `start_trophies` | `INTEGER DEFAULT 0` |
| `last_ranked_elo` | `INTEGER DEFAULT 0` (миграция) |
| `last_trophies` | `INTEGER DEFAULT 0` (миграция) |

Назначение: «база отсчёта» для расчёта дельт кубков/ELO между проходами сборщика.

### 3.3. `stats_meta`

| Колонка | Тип |
|---|---|
| `key` | `TEXT PRIMARY KEY` |
| `value` | `TEXT` |

Используется для одноразовых правок данных. Известный ключ: `ranked_trophy_fix` (см. §4.3).

### 3.4. Функции и семантика

| Функция | Поведение |
|---|---|
| `norm_tag(tag)` | `strip().upper().replace("#","")` |
| `is_ranked_battle(type)` | `True` только для `soloranked` / `teamranked` (тип `ranked` — это бои на кубки) |
| `_OUTCOME_SQL` | SQL-выражение итога: `result`, иначе по `rank` (solo ≤4 — победа, duo ≤2, trio ≤1), иначе `other` |
| `save_battlelog(tag, items, current_ranked_elo, current_trophies)` | дедуп по `UNIQUE`, UPSERT с `COALESCE`; возвращает число новых боёв |
| `ensure_player_tracked(tag, nick, trophies)` | `INSERT OR IGNORE` + заполнение пустого `game_nick` |
| `get_tracked_player(tag)` | строка `players_tracked` |
| `get_window_summary(tag, hours/days/since)` | сводка: `count/wins/losses/draws/other/trophies/elo/ranked/stars` + `top_brawler`, `top_brawler_games`; приоритет фильтров `since → hours → days` |
| `get_active_tags(minutes=45, limit=30)` | теги с боем за окно (для быстрого дозора) |
| `get_recent_battles(tag, limit=15)` | последние бои |
| `get_total_battles_count(tag)` | счётчик |
| `get_players_window_stats(tags, hours/days)` | сводка по списку тегов → `{norm_tag: {count, wins, losses, draws, trophies, elo, last_time}}` |

Алгоритм дельт в `save_battlelog` (важно при правках):
1. по каждому бою берётся `trophyChange`; для `solo/teamRanked` он трактуется как `ranked_elo_change`, иначе — как `trophy_change`;
2. если API не дал значение, бой попадает в `trophy_candidate_times` / `ranked_candidate_times`;
3. после вставки дельта профиля (`current - last_*` минус уже известные суммы) вешается
   **на самый свежий новый бой**, с ограничениями `|delta| <= 300` (кубки) и `|delta| <= 400` (ELO);
4. `players_tracked.last_*` обновляется **только если реально сохранились новые бои** —
   иначе дельта потерялась бы при обновлении профиля раньше battlelog.

---

## 4. Связи, транзакции, миграции

### 4.1. Межбазовые связи (FK-констрейнтов нет нигде)

```
members.user_id ──┬── member_twinks.owner_user_id      (LEFT JOIN в get_clan_twinks)
                  ├── clan_entry_conflicts.user_id
                  ├── push_goals.user_id
                  ├── push_pending.user_id
                  └── league_members.user_id / composition_departures.user_id  (league.db)

members.player_tag ── battles.player_tag               (join по нормализованному тегу)
                   └─ players_tracked.player_tag
member_twinks.player_tag ── / (уникален, не пересекается с members.player_tag — проверка в add_twink)
members.clan ── roster_messages.clan ── ключи config.CLAN_TAGS / CLAN_CHATS / ROSTER_TOPICS
```

Главная ловушка: **теги хранятся по-разному.** В `vigarik.db` (`members`, `member_twinks`)
тег лежит с `#` (`#ABC123`), в `player_stats.db` — без `#` (`ABC123`). Любой join между базами
обязан нормализовать: `REPLACE(UPPER(player_tag), '#', '')` (так делает
`Commands/trophies_game._game_db_stats` при чтении `game_clans.db`).

### 4.2. Транзакции

- Каждая функция открывает **своё** соединение (`async with aiosqlite.connect(...)`), делает
  одну-две операции и `commit()`. Долгих транзакций нет.
- `timeout=20.0` у `vigarik.db` и `player_stats.db` (в `push_limiter` — дефолтные 5 с;
  в `trophies_game` для `game_clans.db` — 10 с).
- Явный `BEGIN IMMEDIATE` + `rollback()` есть только в `clan_account_service.add_twink`.
- `save_battlelog` целиком в `try/except`: при исключении `commit` не вызывается, соединение
  закрывается → изменения откатываются неявно, функция возвращает `0`.
- `WAL` включён в `init_db`, `init_game_db`, `init_player_stats_db`, а также точечно
  в `upsert_member`, `update_telegram_identity`, `add_member_squad.bat`.
  Следствие: рядом с базой живут `*.db-wal` и `*.db-shm`; копирование только `.db` без WAL
  может потерять последние записи.

### 4.3. Миграции (`CREATE TABLE IF NOT EXISTS` + `ALTER TABLE`)

`CREATE TABLE IF NOT EXISTS` не меняет существующую таблицу, поэтому все новые колонки
добавляются отдельными блоками `PRAGMA table_info(...)` → `ALTER TABLE ... ADD COLUMN`:

| БД | Таблица | Колонки, добавляемые миграцией |
|---|---|---|
| `vigarik.db` | `members` | `hidden`, `ranked_rank_name`, `ranked_season_max_rank`, `ranked_season_max_elo`, `clan_joined_at` |
| `vigarik.db` | `member_twinks` | `role` |
| `player_stats.db` | `battles` | `ranked_elo_change`, `brawler`, `star_player` |
| `player_stats.db` | `players_tracked` | `last_ranked_elo`, `last_trophies` |

Дополнительные шаги `init_db()`:
- бэкфилл `UPDATE members SET clan_joined_at = joined_at WHERE clan_joined_at IS NULL AND clan IS NOT NULL`;
- «подъём» скрытых тестеров из `config.HIDDEN_TESTER_IDS`: существующая строка получает
  `hidden=1, role='president', registered=1`, отсутствующая — `INSERT` (`first_name='Тестер'`, `clan=NULL`).

Дополнительный шаг `init_player_stats_db()`:
- одноразовая правка (`stats_meta.key = 'ranked_trophy_fix'`): у боёв с `battle_type='ranked'`
  значение `ranked_elo_change` переносится в `trophy_change`, затем обнуляется.

Известный дрейф схемы: в лежащей в репозитории копии `vigarik.db` таблица `members`
не содержит `hidden`, `ranked_rank_name`, `ranked_season_max_rank`, `ranked_season_max_elo`,
`clan_joined_at` и не имеет `roster_target_*`-настроек — они появятся при первом `init_db()`.
Уникальные индексы `idx_members_user_id` / `idx_members_player_tag` в DDL отсутствуют,
но без них UPSERT `ON CONFLICT(user_id)` не сработает. **Не пересоздавайте `vigarik.db` «с нуля»
без воссоздания этих индексов.**

---

## 5. `game_clans.db`

`init_game_db()` создаёт единственную таблицу; писателей в проекте нет.

`clan_players`:

| Колонка | Тип / default |
|---|---|
| `player_tag` | `TEXT PRIMARY KEY` |
| `game_nick` | `TEXT NOT NULL` |
| `clan_type` | `TEXT NOT NULL` |
| `trophies` | `INTEGER DEFAULT 0` |
| `trophies_hour_start` | `INTEGER DEFAULT 0` |
| `trophies_hour_diff` | `INTEGER DEFAULT 0` |
| `trophies_day_start` | `INTEGER DEFAULT 0` |
| `trophies_current_check` | `INTEGER DEFAULT 0` |
| `trophies_day_diff` | `INTEGER DEFAULT 0` |
| `trophies_yesterday_diff` | `INTEGER DEFAULT 0` |
| `trophies_week_start` | `INTEGER DEFAULT 0` |
| `trophies_week_end` | `INTEGER DEFAULT 0` |
| `trophies_week_diff` | `INTEGER DEFAULT 0` |
| `trophies_month_start` | `INTEGER DEFAULT 0` |
| `trophies_month_diff` | `INTEGER DEFAULT 0` |
| `last_played_at` | `TEXT DEFAULT (datetime('now'))` |

Чтение: `Commands/trophies_game._game_db_stats()` — `trophies_hour_diff`, `trophies_day_diff`,
`trophies_week_diff`, `trophies_month_diff` по нормализованному тегу; ошибки глушатся,
поэтому отсутствие файла не ломает профиль игрока.

---

## 6. `league/league.db` — связи с остальными базами

Детальные схемы — в §7–8 (заполняются координатором).

Фактически существующие таблицы: `leagues`, `league_members`, `league_invites`,
`league_applications`, `league_verify_requests`, `league_deputies`, `composition_departures`,
`scrims`, `sqlite_sequence`.

Точки соприкосновения с остальными БД:
- `league_members.user_id`, `composition_departures.user_id` ↔ `members.user_id`;
- `utils/roster_sync.py` при выходе игрока из клуба вызывает
  `league.league_db.handle_clan_departure(...)` и `cancel_pending_departure(...)`;
- `utils/composition_departure_monitor.py` работает через `get_due_departures()`,
  `cancel_pending_departure()`, `finalize_pending_departure()`;
- `main.lft_watchdog_task` → `league.league_db.lft_expire_stale(bot)`;
- `clean_db.py` чистит дубликаты `league_invites` (путь зашит абсолютным путём другой машины);
- `tools/seed_test_data.py` подменяет `LEAGUE_DB_PATH` и наполняет `leagues`, `league_members`,
  `scrims` и турнирные таблицы.

---

## 7. База турниров (`tournament_db`, физически в `league/league.db`)

Инициализируется и мигрируется через `handlers/admin_features/tournament_db.py::init_tournament_tables()`. Использует тот же файл `league/league.db` (`league.league_db.DB_PATH` / env `LEAGUE_DB_PATH`) с `PRAGMA foreign_keys = ON`.

| Таблица | Ключевые колонки и ограничения | Назначение |
|---|---|---|
| `tournaments` | `id` PK, `t_type` (`1v1\|2v2\|3v3\|showdown`), `t_format` (`BO3\|BO5\|NULL`), `team_limit` (`NULL` = ∞), `starts_at` (`ДД.ММ.ГГГГ ЧЧ:ММ`), `status` (`registration\|running\|finished\|cancelled`), `created_by`, `created_at`, `is_test` | Паспорт турнира и жизненный цикл. Смена статуса атомарна (`WHERE status != ?`). |
| `tournament_teams` | `id` PK, `tournament_id` FK→`tournaments` (CASCADE), `league_id` (`NULL` для соло), `leader_id` (`< 0` для тест-ботов), `name`, `tag`, `seed`, `registered_at`; `UNIQUE(tournament_id, leader_id)` | Зарегистрированные команды/игроки и посев. |
| `tournament_matches` | `id` PK, `tournament_id` FK (CASCADE), `round_no`, `slot_no`, `bracket` (`main\|third`), `team_a_id`, `team_b_id`, `winner_team_id`, `loser_team_id`, `status` (`pending\|bye\|done`), `score_text`, `created_at`, `finished_at`, `notified`; `UNIQUE(tournament_id, bracket, round_no, slot_no)` | Матчи сетки (включая плей-ин и матч за 3-е место). `notified` защищает от дублей ЛС. |
| `tournament_results` | `id` PK, `match_id` FK→`tournament_matches` (CASCADE), `tournament_id`, `reporter_id`, `reporter_team_id`, `text_note`, `photos` (JSON `file_id`), `status` (`pending\|accepted\|rejected`), `decided_by`, `decided_at`, `created_at` | Заявки игроков на фиксацию результата (`/result`). |
| `tournament_posts` | `id` PK, `tournament_id` FK (CASCADE), `clan_key`, `chat_id`, `thread_id`, `message_id` | Опубликованные посты/сетки (при `_repost_bracket` через 48 ч `message_id` обновляется). |

Смежные настройки в `vigarik.db.system_settings`:
- `tournament_topic_<clan>` — JSON `{"chat_id": ..., "thread_id": ...}` (задаётся командой `/set_tournament_topic`).

Подробности жизненного цикла и инвариантов — в [`docs/admin-and-tournaments.md`](admin-and-tournaments.md).

---

## 8. База лиги (`league/league.db`, модуль `league/league_db.py`)

Файл: `league/league.db` (переопределяется env `LEAGUE_DB_PATH`).

| Таблица | Ключевые колонки и ограничения | Назначение |
|---|---|---|
| `leagues` | `id` PK, `name`, `tag`, `leader_id`, `is_open`, `is_verified`, `mmr`, `notify_lft`, `hidden`, `created_at`, `record_league` (legacy) | Составы (команды). `hidden=1` используется для скрытых тестеров. |
| `league_members` | `id` PK, `league_id` FK→`leagues` (CASCADE), `slot_index` (`1..4`), `user_id` (`NULL` = свободный слот), `game_nick`, `player_tag`, `username`, `role` (лидер/заместитель/участник), `trophies_record`, `joined_at`; `UNIQUE(league_id, user_id) WHERE user_id IS NOT NULL` | Всегда ровно **4 строки** на состав; лидер занимает `slot_index=1`. |
| `league_deputies` | `id` PK, `league_id` FK, `user_id`, `appointed_at`, `can_review_apps`, `can_invite`, `can_kick`, `can_toggle_open`; `UNIQUE(league_id, user_id)` | Заместители состава и их гранулярные права. |
| `league_applications` | `id` PK, `league_id` FK, `user_id`, `text_reason`, `sent_at` | Входящие заявки игроков на вступление в состав. |
| `league_invites` | `id` PK, `league_id` FK, `inviter_id`, `invitee_id`; `UNIQUE(league_id, invitee_id)` | Приглашения игрокам от лидера/заместителя. |
| `league_verify_requests` | `id` PK, `league_id` FK, `leader_id`, `status` (`pending\|accepted\|rejected`), `created_at`, `decided_at`, `decided_by` | Заявки на верификацию состава (требуется ≥3 занятых слота и ≥3 игрока в клане). |
| `composition_departures` | `user_id` PK, `league_id` FK, `reason` (`telegram\|brawl_stars`), `old_clan`, `player_tag`, `left_at`, `check_after` (`+1 day`) | Отложенная проверка выхода участника/лидера из клана (24 ч). |
| `scrims` | `id` PK, `scrim_type` (`normal\|random\|friendly`), `format` (`BO3\|BO5`), `challenger_league_id`, `opponent_league_id`, `challenger_leader_id`, `opponent_leader_id`, `*_name/tag`, `scheduled_text`, `status`, `invite_expires_at`, `*_score_a/b`, `*_shots` (JSON `file_id`), `mmr_challenger`, `mmr_opponent`, `completed_at` | Скримы, результаты, скриншоты и дельты MMR. |
| `lft_searches` | `user_id` PK, `comment`, `is_active`, `created_at`, `updated_at`, `expires_at` | Анкеты биржи игроков «Я ищу команду» (TTL 7 дней). |

Индексы: `idx_unique_league_member`, `idx_league_members_joined`, `idx_unique_invite`, `idx_deputies_order`, `idx_composition_departures_due`, `idx_scrims_status`, `idx_scrims_leagues`, `idx_lft_active`.

> **Примечание о миграциях:** существующий локальный файл `league/league.db` может отставать от схемы (например, без `lft_searches`, `leagues.notify_lft`, `leagues.hidden`) — недостающие таблицы и колонки добавляются миграциями при старте.

Подробности механик составов, скримов, MMR и LFT — в [`docs/league-system.md`](league-system.md).
