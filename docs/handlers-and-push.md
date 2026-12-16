# Пользовательские хендлеры и система сезонного пуша

Справочник по коду: `Commands/*`, `handlers/*` (кроме `handlers/admin_features/*`), `push_system/*`.
Все имена роутеров, команд, состояний, callback-префиксов и таблиц — из реального кода.

## 0. Контекст: порядок роутеров (`main.py`)

```
clan_stats → competitive → start → admin_main (admin_features/*) → registration
→ league → proposals → push_system → clan_conflicts → change_name
→ trophies_game → inactive → clan_list → chat_events
```

Инварианты порядка:
- `Commands/clan_stats.py` подключён **первым**: его regex-фильтр `/clantoppush` ловит команду раньше всех.
- `handlers/chat_events.py` подключён **последним**: его сборщик сообщений в группах (`~F.text.startswith("/")`) не перехватывает команды и кнопки других модулей.
- `handlers/start.py` объявляет `RegistrationState`; `handlers/registration.py` импортирует его оттуда (`from handlers.start import RegistrationState`) — переименование класса ломает регистрацию.
- `handlers/chat_events.py` импортирует `send_clan_conflict_prompt` из `handlers/clan_conflicts.py` (циклической зависимости нет: конфликты не импортируют chat_events).
- `push_system/__init__.py` экспортирует `push_system_router = push_system.handlers.router`.
- Внутри `push_system/handlers.py` используются **относительные** импорты (`from .control import ...`), поэтому модуль нельзя импортировать как `push_system.handlers` вне пакета «как есть».

---

## 1. Сводная таблица команд

### 1.1. Slash-команды

| Команда (+алиасы) | Файл | Кто вызывает | Где | Что делает |
|---|---|---|---|---|
| `/start` | `handlers/start.py` | любой | только ЛС (`F.chat.type == "private"`) | Проверка доступа по чатам кланов, главное меню, запуск регистрации |
| `/notify_off [tournaments\|scrims]` | `handlers/start.py` | любой | только ЛС | Выключает массовые ЛС-уведомления (всё / раздел) |
| `/notify_on [tournaments\|scrims]` | `handlers/start.py` | любой | только ЛС | Включает уведомления обратно |
| `/profileBS`, `/profilebs`, `/profile_bs` | `Commands/trophies_game.py` | зарегистрированный игрок | ЛС и группы | Личный профиль BS + статистика по периодам/история |
| `/ProfileBSOther`, `/profilebsother`, `/profile_bs_other` | `Commands/trophies_game.py` | любой **зарегистрированный** | ЛС и группы | Профиль другого игрока; в группе обязателен аргумент |
| `/ClanTopPush` (regex `/clantoppush[@bot]`) | `Commands/clan_stats.py` | любой | ЛС и группы | Топ прироста кубков по клану и периоду |
| `/inactive`, `/InActive`, `/in_active` | `Commands/inactive.py` | все в чате клана; в ЛС — игрок; в чужой группе — только роль не `member` | ЛС и группы | Активность клана по последнему бою |
| `/done` | `handlers/proposals.py` | автор предложения | ЛС | Завершить сбор предложения (только в `ProposalStates.collecting`) |
| `/cancel` | `handlers/proposals.py` | автор предложения | ЛС | Отменить сбор предложения |
| `/cancel` | `Commands/trophies_game.py` | ищущий профиль | ЛС | Выйти из `OtherProfileState.waiting_for_player` |
| `/cancel` | `handlers/clan_conflicts.py` | админ | ЛС/группа | Выйти из `ClanConflictState.waiting_twink_tag` |
| `/EventStarted`, `/eventstarted` | `push_system/handlers.py` | только `president` (`can_launch_push_goal`) | любая | Подтверждение запуска опроса цели сезона |
| `/MinTop`, `/mintop` | `push_system/handlers.py` | игроки `squad`/`academy`, любой админ, `admins.txt`, владельцы | любая | Нормы сезона + личный прогресс |
| `/PushReport`, `/pushreport` | `push_system/handlers.py` | владельцы или роль не `member`/`helper` | любая | Отчёт по минималкам обоих кланов |
| `/start_season` | `push_system/handlers.py` | **только** `OWNER_IDS` (иначе молча `return`) | любая | Снимок стартовых кубков обоих кланов |
| `/check_season` | `push_system/handlers.py` | **только** `OWNER_IDS` | любая | Проверка норм по API + список штрафников |

`OWNER_IDS` в `push_system/handlers.py` и `handlers/chat_events.py` — локальные константы `{7899153362, 5281584435}` (дублируют `config.OWNER_IDS`).

### 1.2. Текстовые кнопки (ReplyKeyboard), которые обслуживает зона

| Текст кнопки | Файл | Права | Действие |
|---|---|---|---|
| `✏️ Изменить текущий ник` | `handlers/change_name.py` | зарегистрированный | FSM-смена игрового ника |
| `📊 Списки участников кланов` | `handlers/clan_list.py` | зарегистрированный | Инлайн-меню ростеров |
| `💡 Отправить предложение` | `handlers/proposals.py` | зарегистрированный | FSM-сбор предложения |
| `📬 Прочитать предложки` | `handlers/proposals.py` | `president`, `grand_vice` (`can_read_proposals`) | Список pending-предложений |
| `🎯 Выбрать цель пуша` | `push_system/handlers.py` | игроки `squad`/`academy`; `president` → запуск опроса | Анкета/таймер/фиксация цели |
| `🎯 Запустить определение цели` | `push_system/handlers.py` | `president` | То же, что `/EventStarted` |
| `❓ Кто не определился с пушем` | `push_system/handlers.py` | `president` | Список должников + кнопка рассылки |
| `⚙️ Настройка игроков` | `push_system/handlers.py` | роль не `member`/`helper` | Принудительная смена цели игрока |
| `📊 Список кто что пушит` | `push_system/handlers.py` | роль не `member` | Цели с таймерами и прогрессом |
| `📏 Минималки` | `push_system/handlers.py` | владельцы или роль не `member`/`helper` | Редактор коэффициентов/лиг |
| `✅ Проверить нормы (оба клана)` | `push_system/handlers.py` | то же | `check_season_results` по двум кланам |
| `📋 Отчёт по минималкам` | `push_system/handlers.py` | как `/PushReport` | Алиас `/PushReport` |
| `🎯 Управление пуш-сезоном`, `👔 Для админов` и папки | `handlers/admin_features/panel.py` (вне зоны) | роль не `member`/`helper` | Открывают клавиатуру `admin_push_keyboard()` |

> `✏️ Изменить текущий ник` и `📊 Списки участников кланов` сейчас **не выводятся ни одной клавиатурой** (`utils/keyboards.py`): хендлеры срабатывают только если игрок введёт текст вручную. См. раздел 6.

---

## 2. Пользовательские хендлеры (`handlers/*.py`)

### 2.1. `handlers/start.py` — роутер `start_router`

**Ключевые объекты:** `RegistrationState(entering_nick)`, команды `/start`, `/notify_on`, `/notify_off`.

Сценарий `/start` (только ЛС):
1. `state.clear()`; собирается диагностика: `INITIAL_ADMINS` (из `admins.txt`), `is_chat_admin()` (`utils/chat_check.py`).
2. Роль: `admins.txt` → его роль; иначе админ админ-чата → `vice`; иначе `member`.
3. `get_user_clans(bot, user_id)` — по `CLAN_CHATS` (`academy`, `squad`, `events`).
4. **Нет ни одного клана** → в `ADMIN_CHAT_ID` уходит диагностический отчёт `log_bot_event(event_type="warning")`, пользователю — «Доступ заблокирован» + `ReplyKeyboardRemove`.
5. Есть клан и `members.registered == 1`:
   - `hidden == 1` → сообщение «Тестовый доступ активирован» + `main_menu`;
   - иначе приветствие с названием клана + `main_menu(member)`.
6. Не зарегистрирован и **не** админ из `admins.txt` → `try_restore_old_member(bot, user, clan)` (`handlers/chat_events.py`): если нашёлся в `old_memb.db`, отправляется «Давно не виделись…» и регистрация не запускается.
7. Иначе: запрос игрового тега, `state.update_data(role=current_role)`, `state.set_state(RegistrationState.entering_nick)`.

`/notify_off` / `/notify_on`:
- алиасы аргументов: `tournaments|tournament|tour|турниры|турнир|турнирах`, `scrims|scrim|скримы|скрим|скримах`; без аргумента — «всё»; неизвестный — подсказка.
- реализация — `utils/notify_settings.py`: ключи `system_settings` `dm_mute_{uid}`, `dm_mute_tournaments_{uid}`, `dm_mute_scrims_{uid}`.
- `/notify_on` без аргумента снимает все три флага.
- флаги читают рассылки скримов (`league/scrims.py`, `scrim_results.py`, `watchdog.py`, `handlers/admin_features/scrims.py`) и турниров (`handlers/admin_features/tournament_cards.py`) через `utils.notify_settings.is_muted(uid, "scrims"|"tournaments")`; сервисные ответы не глушатся.
- обёртки `dm_mute_key()` / `is_dm_muted()` в `start.py` **никем не используются** (мёртвый код).

### 2.2. `handlers/registration.py` — роутер `reg_router`

**Ключевые объекты:** `process_player_tag_registration` (FSM `RegistrationState.entering_nick`), callback `user_confirm_reg`, `user_wrong_account`, префикс `v3:`.

Пошагово:
1. Тег нормализуется: `text.strip().upper().replace("#", "")`. `CANCEL` / `ОТМЕНА` / `/CANCEL` → сброс.
2. `get_player_profile(raw_tag)` (`services/api_service.py`). `None` → «игрок не найден», состояние сохраняется.
3. Клан определяется сравнением `player_data["clan_tag"]` с `config.CLAN_TAGS` (без `#`, upper). Не найдено → отказ, состояние сохраняется.
4. В FSM пишутся `raw_tag`, `game_nick`, `trophies`, `detected_clan`, `tg_username`, `tg_firstname`, `tg_lastname`.
5. **Авто-одобрение админов:** `user_id == 7899153362` (жёстко зашит) **или** `get_admin_rights_from_file(user_id) is not None` → FSM очищается, `upsert_member(registered=1)` с ролью из файла (`file_rights["role"]`), клан может быть переопределён `file_rights["clan"]`; `sync_roster_msg`; выводится `main_menu`.
6. **Обычный игрок:** FSM **не** очищается, показывается карточка «Это вы?» с кнопками:
   - `user_confirm_reg` — отправить заявку;
   - `user_wrong_account` — вернуться к вводу тега (снова `entering_nick`).
7. `user_confirm_reg`: `state.clear()`, карточка уходит в `ADMIN_CHAT_ID`, топик — `system_settings.topic_id_<clan>`, иначе `topic_id_main_admin`. Кнопки:
   - `v3:ap:{uid}:{TAG}:init` — «Принять»;
   - `v3:dc:{uid}:{TAG}:init` — «Отклонить».
   В `system_settings` пишутся `reg_msg_user_{uid}`, `reg_msg_log_{uid}`, `reg_log_chat_{uid}` (**нигде не читаются** — карточки у других админов не удаляются).
8. `v3:` (обработчик `process_admin_verification_v3`) — двухшаговое подтверждение:
   - `init` → перезапрос профиля + кнопки `…:yes` / `…:no`;
   - `no` → возврат к исходным кнопкам;
   - `yes` + `ap` → повторный `get_player_profile`, клан по `CLAN_TAGS`, роль `member` (или роль из `admins.txt`), `upsert_member(registered=1)` с реальными `username/first_name/last_name` из БД (если есть), текст «принят {админ}», ЛС игроку с `main_menu`, `sync_roster_msg`;
   - `yes` + `dc` → текст «отклонена», ЛС игроку с предложением повторить `/start`.
- Права на `v3:` отдельно **не** проверяются: доступ определяется тем, что кнопка пришла из админ-чата.
- При ошибке API на шаге `yes` — `call.answer("❌ Ошибка Brawl Stars API", show_alert=True)`.

### 2.3. `handlers/change_name.py` — роутер `change_name_router`

- `ProfileEditState.changing_nick`.
- Кнопка `✏️ Изменить текущий ник` (только зарегистрированные) → запрос нового ника.
- Ввод: длина 2–15 символов, иначе повтор. Далее `state.clear()`, `upsert_member` с новым `game_nick` (остальные поля берутся из текущей записи), `main_menu(updated)`, `sync_roster_msg(bot, clan)`.
- Меняется **только** `game_nick`; `player_tag`/клан/роль не трогаются.

### 2.4. `handlers/clan_list.py` — роутер `clan_list_router`

- Кнопка `📊 Списки участников кланов` → инлайн-меню: `view_roster:squad`, `view_roster:academy`, `view_roster:events`.
- `view_roster:<clan>`: проверка `registered`, `get_clan_members(clan)` (сортировка в SQL: роль по возрастанию приоритета → кубки DESC), `format_roster()` (медали 🥇🥈🥉, экранирование HTML), кнопка `view_roster_back`.
- Пустой клан → «список пуст» + назад. Права: любой зарегистрированный.

### 2.5. `handlers/clan_conflicts.py` — роутер `clan_conflicts_router`

**Ключевые объекты:** `ClanConflictState.waiting_twink_tag`, `send_clan_conflict_prompt()`, префикс `clconf:`.

- `send_clan_conflict_prompt(bot, user, member, new_clan)` вызывается из `chat_events` при входе в чат чужого клана: `create_or_get_conflict(user_id, old_clan, new_clan, username)` → запись в `clan_entry_conflicts` (`utils/clan_account_service.py`), пост в `ADMIN_CHAT_ID` с 4 действиями.
- Проверка прав во всех callback: `is_any_admin(member)` **или** запись в `admins.txt`; иначе `show_alert="Нет прав"`.
- Все действия проверяют `conflict["status"] == "pending"` — повторный клик даёт «уже обработано».

| callback | Действие |
|---|---|
| `clconf:admin:{id}` | Меню ролей (все `ROLE_LABELS`, кроме `member`) + «Назад» |
| `clconf:role:{id}:{role}` | `assign_admin_role` + `resolve_conflict("admin:{role}")` + `cancel_pending_departure` + `sync_roster_msg(old_clan, force=True)`, ЛС игроку |
| `clconf:twink:{id}` | Переход в FSM `waiting_twink_tag` |
| `clconf:twink_back:{id}` | `state.clear()` + возврат к меню действий |
| (текст в FSM) | `/cancel` → отмена. Иначе `get_player_profile(tag)`, сверка `clan_tag` с `CLAN_TAGS[new_clan]`; `add_twink(...)` (может бросить `ValueError` — текст показывается), `resolve_conflict("twink")`, `sync_roster_msg(new_clan, force=True)` |
| `clconf:move:{id}` | `move_main_account(user_id, new_clan)` + `resolve_conflict("move")` + синк обоих кланов |
| `clconf:ignore:{id}` | `resolve_conflict("ignore_admin")` — ничего не меняем |
| `clconf:back:{id}` | Возврат к меню действий |

`member_twinks` — таблица твинков; `clan_entry_conflicts` — конфликты (статусы `pending`/резолюции `admin:*`, `twink`, `move`, `ignore_admin`).

### 2.6. `handlers/chat_events.py` — роутер `chat_router`

**Ключевые объекты:** `OLD_MEMB_DB = "old_memb.db"`, `PROTECTED_ROLES`, `CLEANUP_EVERY = 23h`, `MAX_DEPARTED_SHARE = 0.4`, `MAX_UNKNOWN_SHARE = 0.3`, callback `oldm:`, `@router.startup()`.

Вход в чат клана (`@router.chat_member`, `detect_clan_by_chat`):
1. `cancel_pending_departure(user_id)` — возврат отменяет ожидающую передачу лидерства.
2. Нет профиля/тега → `try_restore_old_member()`; при успехе: welcome-back в чат + `sync_roster_msg` + `return`.
3. Есть тег, ник, клан и `member.clan != clan` → `upsert_member` только TG-полей, `send_clan_conflict_prompt()` в админ-чат, ЛС игроку, `return` (клан **не** перезаписывается).
4. Иначе `upsert_member(clan=clan, registered=0)`, welcome в чат + ЛС с просьбой `/start`, `add_push_pending(user_id)` (если не зарегистрирован), `sync_roster_msg`.

Выход (`new_status in ("left","kicked")`):
1. Сверка через API: если игровой клуб уже в другом `CLAN_TAGS` — это перевод внутри сети: `cancel_pending_departure`, ростер обновляется, регистрация сохраняется, `return`.
2. `handle_clan_departure(...)` (`league/league_db.py`): лидеру — отложенная на 24 ч передача (`leadership_pending`), обычному участнику — `member_removed` (+ уведомление лидеру, если состав потерял верификацию).
3. Если профиль есть: при `leadership_pending` запись не трогаем; иначе `_presence_in_network(exclude_chat_id)`: остался в другом чате сети → `clan=None, registered=0`; иначе `drop_departed_member()`:
   - зарегистрирован (`player_tag` + `registered==1`/`game_nick`) → `archive_old_member()` в `old_memb.db` + `remove_member`;
   - не зарегистрирован → просто `remove_member`.
4. Поиск оставшихся твинков (`members WHERE user_id=? AND clan=?`) → алерт в админ-логи (`log_admin_action`).
5. `sync_roster_msg(clan)`.

Групповые сообщения (`on_group_message_collect_user`, только чаты из `CLAN_CHATS`, не команды):
- если профиль отсутствует/без тега → пробуем `try_restore_old_member`;
- если уже `registered == 1` или `clan == clan` — выход;
- если записи нет или у неё нет `game_nick` — запись создаётся/обновляется с `registered=0` и вызывается `add_push_pending`;
- запись с ником, но из другого клана групповым сообщением не меняется (конфликт обрабатывает только событие входа).

`oldm:yes|no:{uid}` (`on_old_member_answer`): кнопку может нажать только сам `uid`. `yes` → при необходимости досоздаёт профиль, `delete_old_member`; `no` → удаляет архив, `_reset_member_to_unregistered` (обнуляет ник/тег/`registered`), `add_push_pending`. В конце `sync_roster_msg`.

Фон: `@router.startup()` → `old_members_daily_task` (первый запуск через 90 с, далее проверка каждый час, реальная чистка не чаще `CLEANUP_EVERY`):
- `run_departed_cleanup()` — `_presence_in_network` по всем незащищённым; защищены владельцы, `admins.txt`, роли из `PROTECTED_ROLES`;
- предохранители: Telegram не ответил >30% или «ушедших» зарегистрированных >40% (при ≥10 проверенных) → чистка отменяется, в админ-логи уходит предупреждение (незарегистрированных всё равно чистит);
- лидеров составов не трогает (`get_user_league`).
- `purge_ghost_members(bot, clan=None)` — отдельная функция (вызывается из `handlers/admin_features/clan_management.py`): удаляет незарегистрированных «призраков», переносит клан тем, кто сидит в другом чате сети.
- «Антиспама» и обработки реакций в этом файле **нет** (в `main.py` middleware не подключаются).

### 2.7. `handlers/proposals.py` — роутер `proposals_router`

**Ключевые объекты:** `ProposalStates.collecting`, `AdminStates.waiting_proposal_answer`, префикс `proposal:`.

Отправка:
1. `💡 Отправить предложение` (только зарегистрированные) → `state.set_state(collecting)`, `state.update_data(texts=[], photos=[])`, `ReplyKeyboardRemove`.
2. `F.photo` → в `photos` пишется `file_id`, подпись (если есть) — в `texts` через `hd.quote`.
3. `F.text` → в `texts` (с экранированием HTML).
4. `/done` (или текст `/done`) → `finalize_proposal`: пусто → просьба написать или `/cancel`; иначе `add_proposal(from_id, text, photos)` (таблица `proposals`, `status='pending'`), `state.clear()`, `main_menu`, ЛС-уведомление всем президентам (`INITIAL_ADMINS` с `role=="president"` + участники БД с `role=="president"`).
5. `/cancel` → `state.clear()` + `main_menu`.

Модерация (права `can_read_proposals`: только `president`, `grand_vice`):
- `📬 Прочитать предложки` / `proposal:list` — `get_proposals("pending")` + `proposals_list_keyboard`;
- `proposal:view:{id}` — текст/фото (`media_json`), кнопки действий;
- `proposal:reply:{id}:{uid}` — FSM `AdminStates.waiting_proposal_answer`, затем текст уходит игроку в ЛС, статус → `answered`;
- `proposal:reject:{id}` — статус → `rejected`, ЛС игроку;
- `/cancel` в FSM ответа — сброс + `main_menu`;
- `proposal:back` — **обработчика нет** (кнопка «Назад» в `back_keyboard("proposal:back")` и `proposals_list_keyboard` не работает).

---

## 3. Команды статистики и активности (`Commands/*`)

### 3.1. `Commands/trophies_game.py` — `/profileBS`, `/ProfileBSOther`

Источники: `services/api_service.get_player_profile` / `get_player_battlelog`, база `player_stats.db` (`player_stats_db.py`), опционально `game_clans.db` (`game_clans.db` читается как `GAME_DB_PATH`).

`_load_bundle(user_id)`:
1. `get_member` → нет/`registered != 1` → статус `unregistered`; нет `player_tag` → `no_tag`.
2. `get_player_profile`; при сбое API профиль собирается из БД (ник, кубки как «рекорд»).
3. `get_player_battlelog` → `save_battlelog(tag, battles, current_ranked_elo, current_trophies)` — **новые бои дописываются в историю навсегда** (дедупликация внутри `player_stats_db`), затем `ensure_player_tracked(tag, nick, trophies)`.
4. `_game_db_stats(tag)` — из `game_clans.db`, таблица `clan_players` (`trophies_hour_diff`, `trophies_day_diff`, `trophies_week_diff`, `trophies_month_diff`); по тегу без `#`.

Периоды (`PERIODS`): `hour` (1 ч), `day` (24 ч), `week` (7 дней), `clan` и `all` (с момента входа в клан).
- «С момента входа»: `since = member.clan_joined_at or joined_at`, передаётся в `get_window_summary(since=...)`; приоритет фильтров в БД: `since → hours → days`.
- «С момента входа» дополнительно печатает дату входа или «не зафиксирована».
- Трекер клана (`🗂 Трекер клана`) выводится только для `hour/day/week`, если `game_clans.db` доступна.

Метрики `get_window_summary`: `count`, `wins`, `losses`, `draws`, `other`, `stars`, `trophies` (сумма `trophy_change`), `elo` (сумма `ranked_elo_change`), `ranked`, `top_brawler`, `top_brawler_games`.
- Винрейт = `wins / (wins + losses + draws)`; бои с неопределённым исходом (`other`) не входят.
- Заголовок профиля: ник, тег, клуб (из API или `CLAN_DISPLAY`), кубки, рекорд, ранкед и ELO, уровень, число бравлеров. Ранкед: «сейчас» из `ranked_rank_name`, «макс. в сезоне» из `ranked_season_max_rank`; если ни одного нет — «макс. за всё время» из `ranked_alltime_max_rank`. ELO — аналогично (`ranked_elo` / `ranked_season_max_elo` / `ranked_alltime_max_elo`).

История (`pbso|pbs:battles`): `get_recent_battles(tag, limit=15)` + `get_total_battles_count`; режимы переводятся словарём `MODE_RU`; показывается изменение кубков, иначе ELO, иначе `+0`; ⭐ за `star_player`.

Кнопки: `pbs:<hour|day|week|clan|battles|home>` — свой профиль; `pbso:<uid>:<то же>` — чужой.

`/ProfileBSOther`:
- проверяется только регистрация зрителя (не роль админа);
- с аргументом (`/ProfileBSOther @user`, `#TAG`, ID) — сразу поиск; в группе без аргумента выдаёт подсказку;
- в ЛС без аргумента — `OtherProfileState.waiting_for_player`; принимает текст, **ответ на сообщение** или **пересланное сообщение**; `/cancel` (в т.ч. `/cancel@Bot`) — выход.
- `_find_clan_member`: приоритет — Telegram ID → строгое `@username`/`#tag` → совпадение `username`/`player_tag`/`game_nick`/`first_name`/`full_name` → однозначный частичный поиск (≥3 символов). Кандидаты — все записи с `user_id` и `player_tag`; активные сортируются первыми.

### 3.2. `Commands/clan_stats.py` — `/ClanTopPush`

- Фильтр — regex `^/clantoppush(?:@[A-Za-z0-9_]+)?(?:\s|$)`, поэтому работает в группах без `Command`-фильтра.
- Периоды: `1`, `3`, `24`, `168` (неделя), `720` (30 дней) — словарь `PERIODS` (значение — часы).
- `build_top_push(clan_key, hours)`:
  1. `get_clan_members(clan_key)` → только записи с `player_tag`;
  2. `asyncio.gather(get_window_summary(tag, hours=hours))` для каждого (ошибки игрока пропускаются);
  3. в топ попадают только `trophies > 0`;
  4. сортировка `(trophies, games)` по убыванию;
  5. шапка с `CLAN_HEADER_EMOJI`, сумма прироста, число пушивших, медали 🥇🥈🥉, `(🎮 N)` при наличии боёв.
- Кнопки: `ctp:clan:{key}` (кланы из `CLAN_CHATS`), `ctp:period:{clan}:{hours}`, `ctp:home`.
- Кубки берутся из **сохранённых боёв** (`trophy_change`), а не из трекера `game_clans.db`.

### 3.3. `Commands/inactive.py` — `/inactive`

- Источник: `player_stats.db`, `SELECT MAX(battle_time) FROM battles WHERE player_tag = ?` (тег через `norm_tag`).
- Классификация по возрасту последнего боя: `⚪` нет данных, `🔴` ≥ 3 дней, `🟡` ≥ 2 дней, `🟢` иначе.
- Сортировка: сначала без данных, затем самые давние; в строке — `дд.мм чч:мм` UTC.
- Заголовок: счётчики `🔴 / 🟡 / 🟢 / ⚪` и «Всего».
- Лимит сообщения 4000 символов → показываются первые 60 строк.
- Выбор клана: в чате клана — сразу по чату; в ЛС — по `member.clan`, иначе кнопки `inact:clan:{key}`; в чужой группе — меню только для `is_any_admin(member)`.
- Данные пополняются фоновым сборщиком (`utils/stats_collector.py`: все зарегистрированные — каждые 10 минут, активные — каждую минуту) и при открытии `/profileBS`.

---

## 4. Система сезонного пуша (`push_system/*`)

### 4.1. Архитектура

| Файл | Роль |
|---|---|
| `__init__.py` | `from .handlers import router as push_system_router` |
| `control.py` | Нормы, коэффициенты, снимок сезона, проверка итогов, парсинг лиг |
| `services.py` | Массовые рассылки: анкеты, напоминания, публикация должников в новости |
| `handlers.py` | Все кнопки/команды/FSM/админ-отчёты пуш-сезона |

Кланы пуш-системы: `PUSH_CLANS = ("squad", "academy")` (`control.py`).

### 4.2. Нормы и формулы (`control.py`)

Основа расчёта — **трофеи ТОП-1 зарегистрированного участника клана** (`X`, берётся из `members.trophies`, т.е. из последнего обновления ростера):

```
порог = int(X / коэффициент)          # целочисленное усечение, 0 если X = 0
```

`PUSH_NORMS_BY_CLAN` (коэффициент, минимальная лига):

| Ключ | Основа (`squad`) | Академия (`academy`) |
|---|---|---|
| `trophies_main` (трофеи + лига) | ÷1.35, Лега 1 | ÷1.4, Мифик 3 |
| `trophies_alt` (трофеи без лиги) | ÷1.25, Мифик 2 | ÷1.3, Мифик 1 |
| `league_main` (лига + кубки) | ÷1.45, Лега 3 | ÷1.5, Лега 2 |
| `league_alt` (лига без кубков) | ÷1.55, Мастер 1 | ÷1.6, Лега 3 |

`PUSH_NORMS` — алиас норм основы (обратная совместимость).

Переопределения из админки:
- ключ `system_settings.push_norms_overrides`, JSON вида `{"squad": {"trophies_main": [1.5, "Лега 2"]}}`;
- кэш в памяти процесса `_NORMS_CACHE` (сбрасывается `set_push_norm` / `reset_push_norms`);
- `get_norms(clan)` мержит только валидные пары `[coef>0, непустая лига]`;
- валидация ввода в `handlers.py`: `1 < coef <= 5`, лига непустая и ≤ 30 символов; ключи — `NORM_LABELS` (`trophies_main`, `trophies_alt`, `league_main`, `league_alt`);
- `reset_push_norms(clan)` удаляет ветку клана из JSON.

Лига:
- `rank_level(value)` понимает `"MYTHIC II"`, `"Мифик 2"`, `"Лега 3"`: база по первому слову (`БРОНЗА=0`, `СЕРЕБРО=3`, `ЗОЛОТО=6`, `АЛМАЗ=9`, `МИФИК=12`, `ЛЕГЕНДА=15`, `МАСТЕР=18`) + тир I–IV/1–4, максимум 19.
- `league_check(required, rank_value)` → `(True/False/None, текст)`; `None` — API не отдал ранг → «проверить вручную».
- Источник ранга: `profile.ranked_season_max_rank or profile.ranked_rank_name`.

Снимок старта сезона:
- `system_settings.push_season_start` (Основа, исторический ключ) и `push_season_start_academy` (прочие кланы) — `_season_key(clan)`;
- структура: `{clan, started_iso, started_at, total, from_api, players: {"<uid>": {"trophies": N}}}`;
- `record_season_start_trophies(clan)` снимает кубки **каждого** зарегистрированного (включая не выбравших цель) из API, при сбое — из БД, `asyncio.sleep(0.12)` между запросами;
- `season_start_trophies(snapshot, uid)` → стартовые кубки или `None` (нет в снимке).

Итоги сезона (`check_season_results(bot, clan)`):
1. Цели из `get_push_goals()` в `{uid: goal}`; участники — `clan_registered` (`clan == clan`, `registered == 1`).
2. **ТОП-1 клана автоматически считается выполнившим нормы** и печатается с 👑.
3. Цель `trophies`: `trophies >= trophies_alt` → требуется лига `norms["trophies_alt"][1]`, иначе `trophies >= trophies_main` → лига `norms["trophies_main"][1]`, иначе — штрафник (порог не добрать).
4. Цель `league`: `trophies >= league_main` → лига `norms["league_main"][1]`, иначе `>= league_alt` → `norms["league_alt"][1]`, иначе — штрафник.
5. Не выбравшие цель — в блок «НЕ ВЫБИРАЛИ ЦЕЛЬ»; недоступный профиль — в блок «ОШИБКА API».
6. Отчёт содержит строку норм `X/coef = порог` по всем четырём ключам.

### 4.3. Сервисы (`services.py`)

- `launch_push_vote(bot)`:
  1. `clear_old_push_data()` — **удаляет `push_goals` и `push_pending` полностью**;
  2. по каждому клану из `PUSH_CLANS` рассылает анкету `build_push_goal_text(clan, get_norms(clan))` + `push_goal_keyboard()` в ЛС (пауза 0.07 с, повтор при `TelegramRetryAfter`, `Forbidden`/`BadRequest` игнорируются);
  3. после рассылки клана фиксирует снимок старта (`record_season_start_trophies`);
  4. возвращает `{"squad": N, "academy": M}` — число доставленных анкет.
- `get_undecided_members()` — зарегистрированные `squad`/`academy` без записи в `push_goals`.
- `notify_undecided_users(bot)` — ЛС-напоминание с кнопками анкеты (пауза 0.05 с), возвращает число отправленных.
- `notify_clan_news(bot)` — по клану из `config.ADMIN_NEWS_TARGETS` публикует нумерованный список должников (`@username` или экранированный ник) в новостной топик.

### 4.4. Хендлеры (`handlers.py`)

FSM: `PushNormStates.waiting_value` (ввод `коэффициент|лига`).

Игрок:
- `🎯 Выбрать цель пуша`: если `can_launch_push_goal` — админский запуск опроса; если не игрок пуш-клана — отказ; нет голоса → анкета клана; есть голос → таймер до фиксации `PUSH_CHANGE_DEADLINE_DAYS` (2 дня) или «🔒 окончательно зафиксирован» + подсказка нормы и `/MinTop`.
- `push_goal:{trophies|league}` → подтверждение `confirm_push_goal_keyboard`; `push_confirm:{goal}` → `database.save_push_goal` (возвращает `False`, если прошло > 48 ч → alert «Время вышло»); `push_goal:back` → повторный показ анкеты.

Запуск опроса (президент):
- `🎯 Запустить определение цели` / `/EventStarted` → `launch_push_confirm_keyboard`;
- `launch_push:yes` → `_launch_lock` (защита от двойного запуска, иначе alert «Рассылка уже идёт»), `launch_push_vote`, затем отчёт: сколько анкет доставлено по кланам и «свеж ли» снимок (`started_iso` < 2 мин), иначе подсказка запустить `/start_season`;
- `launch_push:no` → «Отменено».

Должники:
- `❓ Кто не определился с пушем` (президент) → список по кланам + `notify_undecided_keyboard`;
- `undecided:notify` (роль не `member`) → подтверждение `confirm_notify_keyboard`;
- `notify:confirm` → `notify_undecided_users` + `notify_clan_news`; `notify:cancel`; `undecided:back` — удаляет сообщение.

Настройка игроков (роль не `member`/`helper`):
- `⚙️ Настройка игроков`, `pushset:list` → `push_players_keyboard` (🏆/🏅/❓);
- `pushset:open:{uid}` → карточка игрока;
- `pushset:set:{uid}:{goal}` → `_force_set_goal` (SQL `INSERT ... ON CONFLICT(user_id) DO UPDATE`, `chosen_at = datetime('now')`, `season_id='current'`) — **обходит 2-дневный дедлайн** и перезапускает таймер; ЛС игроку; возврат к списку;
- `pushset:close` — удалить сообщение.

Отчёты и нормы:
- `📊 Список кто что пушит` (роль не `member`): по кланам блоки «🏆 Пушат трофеи», «🏅 Пушат лигу», «❓ Без цели», таймеры `⌛ ччм`/`🔒`, прогресс `старт → сейчас (±дельта)`, «🏁 Старт сезона»; длинный текст режется `_answer_long` (куски ≤ 3900 символов по строкам).
- `📋 Отчёт по минималкам` / `/PushReport`: `_push_report_clan` по каждому клану — ТОП-1, старт сезона, выбравшие цель со «сделал/цель/осталось/лига», не выбравшие с кубками и ранкедом.
- `📏 Минималки` → выбор клана (`push_norms:clan:{clan}`) → карточка `_norm_card` (коэффициент и лига по всем 4 нормам) + `_norm_card_kb`;
- `push_norms:edit:{clan}:{key}` → FSM `PushNormStates.waiting_value`; формат `1.45|Лега 3`; ввод, начинающийся с `/`, отменяет редактирование; после сохранения — `set_push_norm` и новая карточка;
- `push_norms:reset:{clan}` → `reset_push_norms`; `push_norms:back` → закрыть и вернуть `admin_push_keyboard()`;
- `✅ Проверить нормы (оба клана)` и `/check_season` → `check_season_results` по `PUSH_CLANS` (тяжёлые запросы к API с паузами 0.12 с).

Права (`handlers.py`):
- `_is_push_player` — `registered == 1` и `clan in PUSH_CLANS`;
- `can_launch_push_goal` (`utils/permissions.py`) — строго `president`;
- `_can_manage_push` — роль **не** `member`/`helper` (т.е. `vice`, `grand_vice`, `president`, а также `veteran`);
- `_can_edit_norms` — `OWNER_IDS` или `_can_manage_push`;
- `_can_view_mintop` — `OWNER_IDS`, игрок пуш-клана, любой `is_any_admin`, либо запись в `admins.txt`.

### 4.5. Дедлайн и лимиты

- Дедлайн выбора: `config.PUSH_CHANGE_DEADLINE_DAYS = 2`. Проверяется **дважды**: в `database.save_push_goal` (отказ) и при отрисовке таймера (`_parse_chosen_at` + `timedelta`).
- `utils/push_limiter.py` (`is_locked`, `get_locked_users`) **не используется ни одним модулем** — мёртвый код; логика дублируется в `database.save_push_goal`.
- Таймаут меняется только админом через `_force_set_goal` (без проверки даты).
- Лимиты Telegram: паузы 0.07 с (анкеты), 0.05 с (напоминания), `TelegramRetryAfter` → повтор после `retry_after + 1`; длинные отчёты режутся `_answer_long` (3900 символов).
- Лимиты Brawl Stars API: `asyncio.sleep(0.12)` между профилями в `record_season_start_trophies` и `check_season_results`.

### 4.6. Используемые таблицы/ключи БД

| Хранилище | Что лежит |
|---|---|
| `vigarik.db.members` | кубки `trophies`, `ranked_season_max_rank`, `clan`, `registered`, `hidden`, `clan_joined_at` |
| `vigarik.db.push_goals` | `user_id` (PK), `goal` (`trophies`/`league`), `chosen_at`, `season_id='current'` |
| `vigarik.db.push_pending` | `user_id` (PK), `season_id` — очередь «спросить цель» |
| `vigarik.db.system_settings` | `push_norms_overrides`, `push_season_start`, `push_season_start_academy` |
| `player_stats.db.battles` | история боёв для `/ClanTopPush`, `/inactive`, `/profileBS` |
| `old_memb.db.old_members` | архив вышедших (см. `chat_events`) |
| `vigarik.db.member_twinks` | твинки (`owner_user_id`, `player_tag` UNIQUE, `game_nick`, `clan`, `role`) |
| `vigarik.db.clan_entry_conflicts` | конфликты входа (`member_twinks`/`clan_entry_conflicts` создаёт `utils/clan_account_service.init_clan_account_tables`) |

---

## 5. Шпаргалка: callback-префиксы и FSM

### 5.1. Callback-префиксы

| Префикс / data | Файл-владелец | Формат и смысл |
|---|---|---|
| `user_confirm_reg`, `user_wrong_account` | `handlers/registration.py` | заявка на модерацию / сброс тега |
| `v3:` | `handlers/registration.py` | `v3:<ap\|dc>:<uid>:<TAG>:<init\|yes\|no>` |
| `view_roster:`, `view_roster_back` | `handlers/clan_list.py` | ростер клана |
| `clconf:` | `handlers/clan_conflicts.py` | `clconf:<admin\|twink\|twink_back\|move\|ignore\|role\|back>:{id}` |
| `oldm:` | `handlers/chat_events.py` | `oldm:<yes\|no>:<uid>` |
| `proposal:` | `handlers/proposals.py` | `list`, `view:{id}`, `reply:{id}:{uid}`, `reject:{id}`; `proposal:back` — без обработчика |
| `pbs:` | `Commands/trophies_game.py` | `pbs:<hour\|day\|week\|clan\|battles\|home>` |
| `pbso:` | `Commands/trophies_game.py` | `pbso:<uid>:<hour\|day\|week\|clan\|battles\|home>` |
| `ctp:` | `Commands/clan_stats.py` | `ctp:clan:{clan}`, `ctp:period:{clan}:<1\|3\|24\|168\|720>`, `ctp:home` |
| `inact:` | `Commands/inactive.py` | `inact:clan:{clan}` |
| `push_goal:` | `push_system/handlers.py` | `push_goal:<trophies\|league>` (анкета), `push_goal:back` |
| `push_confirm:` | `push_system/handlers.py` | `push_confirm:<trophies\|league>` |
| `launch_push:` | `push_system/handlers.py` | `launch_push:<yes\|no>` |
| `undecided:`, `notify:` | `push_system/handlers.py` | `undecided:<notify\|back>`, `notify:<confirm\|cancel>` |
| `pushset:` | `push_system/handlers.py` | `pushset:<list\|close>`, `pushset:open:{uid}`, `pushset:set:{uid}:{goal}` |
| `push_norms:` | `push_system/handlers.py` | `push_norms:clan:{clan}`, `push_norms:edit:{clan}:{key}`, `push_norms:reset:{clan}`, `push_norms:back` |
| `choose_clan:` | `utils/keyboards.py` (обработчика нет) | клавиатура выбора клана не используется |
| `appoint:` | `handlers/admin_features/moderation.py` | вне зоны (назначение ролей) |

### 5.2. FSM-состояния

| `StatesGroup` | State | Файл | Что ждёт |
|---|---|---|---|
| `RegistrationState` | `entering_nick` | `handlers/start.py` (объявлен), `handlers/registration.py` (обработчик) | тег Brawl Stars; `CANCEL`/`ОТМЕНА` — отмена |
| `ProfileEditState` | `changing_nick` | `handlers/change_name.py` | новый игровой ник (2–15 символов) |
| `ClanConflictState` | `waiting_twink_tag` | `handlers/clan_conflicts.py` | тег твинка; `/cancel` — отмена |
| `ProposalStates` | `collecting` | `handlers/proposals.py` | текст/фото предложения; `/done`, `/cancel` |
| `AdminStates` | `waiting_proposal_answer` | объявлено в `handlers/admin_features/states.py` (реэкспорт через `base.py`), обработчики в `handlers/proposals.py` | текст ответа игроку; `/cancel` |
| `OtherProfileState` | `waiting_for_player` | `Commands/trophies_game.py` | ID/@username/#tag/ник, reply или forward; `/cancel` |
| `PushNormStates` | `waiting_value` | `push_system/handlers.py` | `коэффициент\|лига`; сообщение на `/` — отмена |

Общее: почти все ветки начинаются с `state.clear()`; при «просроченной сессии» регистрация отдаёт alert «Сессия устарела. Запустите бота заново через /start».

---

## 6. Расхождения, баги и инварианты (для `AGENTS.md`)

### 6.1. Расхождения с `readme.md`

1. **Коэффициенты пуша устарели.** `readme.md`: X/1.2 + Лега 1, X/1.1 + Мифик 1, X/1.3 + Лега 3, X/1.35 + Мастер. Реально (`control.py`): Основа ÷1.35 (Лега 1), ÷1.25 (Мифик 2), ÷1.45 (Лега 3), ÷1.55 (Мастер 1); Академия ÷1.4 (Мифик 3), ÷1.3 (Мифик 1), ÷1.5 (Лега 2), ÷1.6 (Лега 3). Тексты анкет (`utils/formatting.py`) соответствуют коду, а не readme.
2. **Пуш — не «только Основа»**, а `squad` + `academy` (`PUSH_CLANS`), у каждого свой снимок сезона и свои нормы.
3. **Карточки заявок не удаляются у других админов.** `v3:yes` только редактирует сообщение, на котором нажали; ключи `reg_msg_log_*` пишутся и никогда не читаются.
4. **`/ProfileBSOther` — не только для админов**: достаточно быть зарегистрированным.
5. **`/start_season` — не заглушка**, а реальный снимок кубков; доступен только владельцам, остальным отвечает молчанием.
6. **`/PushReport` в readme отнесён к админам** — фактически доступен владельцам и любой роли, кроме `member`/`helper` (включая `veteran`).
7. **Антиспама и обработки реакций нет** ни в `chat_events.py`, ни в `main.py` (middleware не подключены), хотя readme упоминает «Антиспам-защиту».
8. **Кнопки `✏️ Изменить текущий ник` и `📊 Списки участников кланов` отсутствуют в клавиатурах** — их хендлеры срабатывают только на ручной ввод текста.
9. `/MinTop` в readme указан как команда администрации; фактически доступен игрокам пуш-кланов.

### 6.2. Найденные баги

1. `push_system/handlers.py` использует `admin_push_keyboard()`, но **не импортирует** её → `NameError` в `push_norms_guard`, `push_norms_save` (2 вызова) и `push_norms_back`.
2. `proposal:back` — кнопка «Назад» в предложке без обработчика (мёртвый callback).
3. `utils/push_limiter.py` не импортируется нигде — мёртвый модуль.
4. `OWNER_IDS` продублированы: `config.OWNER_IDS` (`frozenset`), локальные `OWNER_IDS` в `push_system/handlers.py` и `handlers/chat_events.py`, плюс жёсткий `user_id == 7899153362` в `handlers/registration.py`.
5. `choose_clan_keyboard()` (`choose_clan:<clan>`) не имеет обработчика — клавиатура не используется.

### 6.3. Инварианты, которые нельзя ломать

1. **`launch_push_vote` стирает `push_goals` и `push_pending`** (`clear_old_push_data`) до рассылки: повторный запуск опроса обнуляет все выборы и перезаписывает снимок старта сезона. Не вызывать дважды без предупреждения.
2. **Снимок старта сезона обязателен до `/check_season` и отчётов**: без него прогресс («сделал», «старт → сейчас») не считается, в отчёте будет «старт не зафиксирован».
3. Ключ снимка зависит от клана: `push_season_start` (Основа) / `push_season_start_academy`; менять `_season_key()` без миграции — потеря стартов сезона.
4. Нормы считаются **только от зарегистрированных** участников клана (`clan_registered`: `clan == clan` и `registered == 1`); ТОП-1 определяется по `members.trophies`, т.е. по данным последнего обновления ростера, а не по live API.
5. В `/check_season` ТОП-1 клана **всегда** попадает в выполненные — это осознанное правило, а не ошибка.
6. Формула `int(X / coef)` — целочисленное усечение; `X = 0` даёт все пороги `0`.
7. Дедлайн 2 дня проверяется в `database.save_push_goal`; админский `_force_set_goal` его обходит намеренно.
8. `RegistrationState` живёт в `handlers/start.py`, а обрабатывается в `handlers/registration.py` — импорт должен оставаться прежним.
9. `handlers/chat_events.py` обязан подключаться последним: его групповой фильтр `~F.text.startswith("/")` собирает участников и не должен перехватывать команды.
10. Роль `helper` отсечена от управления пуш-сезоном (`_can_manage_push`), но `is_any_admin("helper")` возвращает `True` — в `/MinTop` и конфликтах helper считается админом.
11. Исходный текст анкет — `PUSH_GOAL_TEMPLATES` в `utils/formatting.py`; при изменении коэффициентов в `control.py` анкеты обновляются автоматически. Статичные `PUSH_GOAL_TEXTS` / `PUSH_GOAL_TEXT` в `push_system/handlers.py` только импортируются и **не используются** — не редактируй их как «актуальный текст».
12. `dm_mute_key` / `is_dm_muted` в `handlers/start.py` — мёртвые обёртки; фактический источник флагов уведомлений — `utils/notify_settings.py`.
