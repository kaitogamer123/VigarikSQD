# Админ-панель и турнирная подсистема VigarikBot

Справочник по `handlers/admin_features/`. Всё ниже — по фактическому коду, без предположений.
Две БД: **`vigarik.db`** (`database.DB_PATH`, участники/настройки) и **`league/league.db`**
(`league.league_db.DB_PATH`, переопределяется `LEAGUE_DB_PATH`; составы, скримы и **все турнирные таблицы**).

---

## 1. Устройство пакета `handlers/admin_features/`

### 1.1 Дерево роутеров

`main.py` → `dp.include_router(admin_main_router)` (после `start_router`, до `reg_router`).

```
admin_main_router                     # __init__.py
├── twinks_router                     # twinks.py
├── base_router                       # base.py (name="admin_base")
│   ├── panel_router                  # panel.py
│   ├── tournament_create_router      # tournament_create.py
│   ├── tournament_registration_router# tournament_registration.py
│   ├── tournament_results_router     # tournament_results.py
│   ├── scheduler_router              # scheduler.py (только @router.startup)
│   ├── membership_router             # membership.py (только @router.startup)
│   ├── tournament_admin_router       # tournament_admin.py
│   ├── scrims_router                 # scrims.py
│   └── system_router                 # system.py
├── moderation_router                 # moderation.py
├── clan_management_router            # clan_management.py
└── announcements_router              # announcements.py
```

Не роутеры (чистые модули-библиотеки): `common.py`, `states.py`, `tournament_db.py`,
`bracket.py`, `bracket_image.py`, `tournament_cards.py`, `tournament_notify.py`,
`tournament_start.py`.

**Порядок важен:** `twinks_router` идёт раньше `base_router`, чтобы «➕ Добавить твинк» и
FSM твинка не перехватывались общими хендлерами. `admin_main_router` стоит до
`reg_router`/`league_router`/`chat_router` — админские кнопки и ввод должны срабатывать
раньше групповых сборщиков участников.

### 1.2 `__init__.py` и `base.py`

- `__init__.py` собирает `admin_main_router` из 5 роутеров (см. дерево).
- `base.py` — точка входа пакета: подключает 9 роутеров в `router` (`name="admin_base"`)
  и **реэкспортирует FSM-состояния** (`AdminStates`, `TournamentStates`,
  `TournamentResultStates`, `TournamentAdminStates`). Из-за этого почти все модули пишут
  `from .base import AdminStates` (а `handlers/proposals.py` — `from handlers.admin_features.base import AdminStates`).
  Импорт `base` тянет за собой `panel` и все турнирные роутеры.

### 1.3 `common.py` — общие константы и хелперы

| Имя | Смысл |
|---|---|
| `SHOWDOWN_LIMIT = 10` | фиксированный лимит игроков в ShowDown |
| `TOURNAMENT_TYPES` | `1v1 / 2v2 / 3v3 / showdown` + эмодзи-лейблы |
| `SOLO_TYPES = ("showdown", "1v1")` | соло-режимы: регистрируется игрок, а не состав |
| `TOURNAMENT_GUARD_TEXTS` | frozenset текстов кнопок меню: FSM-ввод числа/даты их игнорирует |
| `TOURNAMENT_RESULT_HINT`, `TOURNAMENT_RULES_TEXT` | тексты подсказок (/result, правила турнира) |
| `TOURNAMENT_STATUS_LABEL` | `registration / running / finished / cancelled` → человекочитаемо |
| `_is_solo_type`, `_limit_unit`, `_limit_label`, `_limit_text` | лимит в игроках (соло) vs в командах |
| `_players_per_team` | 1v1→1, 2v2→2, 3v3→3 |
| `_team_size`, `_is_duo` | размер состава через `league_db.count_occupied_members`; «дуо» = 2v2 и ровно 2 игрока |
| `_is_test`, `_test_mark` | флаг `tournaments.is_test` и префикс `🧪 [ТЕСТ]` |
| `_tour_name` | публичное имя турнира = `starts_at`, иначе `#id` |
| `_split_text`, `_tg_caption` | нарезка под 4096 и обрезка подписи под 1024 с закрытием HTML-тегов |
| `_cb_is_admin` | `get_member` + `is_any_admin` для callback |

### 1.4 `states.py` — FSM

| Группа | Состояния | Где используется |
|---|---|---|
| `AdminStates` | `waiting_appoint_user`, `choosing_clan_to_edit`, `waiting_edit_member_id`, `waiting_new_nick_for_member`, `waiting_announcement_text`, `waiting_proposal_answer`, `waiting_twink_user`, `waiting_twink_nick` | модерация, редактор клана, объявления, `handlers/proposals.py` |
| `TournamentStates` | `choosing_type`, `choosing_format`, `choosing_limit`, `waiting_limit_number`, `waiting_datetime` | мастер создания турнира |
| `TournamentResultStates` | `waiting_result` | приём результата матча |
| `TournamentAdminStates` | `waiting_new_limit`, `waiting_recreate_datetime` | админ-карточка турнира |

`AdminStates.waiting_twink_user` / `waiting_twink_nick` — **легаси, нигде не выставляются**:
`twinks.py` держит собственный `AddTwinkState(owner, tag)`.

### 1.5 `panel.py` — навигация

Reply-кнопки (текстовые фильтры), не callback:

| Триггер | Право | Результат |
|---|---|---|
| `👔 Для админов`, опечатка `Для аgминов`, подстроки `Для админ`/`Для admin` | `is_any_admin` | `admin_panel_keyboard(role, user_id)` |
| `👥 Участники` | `has_role(member,"vice")` | `admin_participants_keyboard(role)` |
| `🤺 Скримы` | `has_role(member,"vice")` | `admin_scrims_keyboard()` |
| `🎯 Управление пуш-сезоном` | роль не `member`/`helper` | `admin_push_keyboard()` |
| `👥 Управление участниками` | роль ≠ `member` | `admin_members_keyboard()` |

Клавиатуры — `utils/keyboards.py`. Корень админки (`admin_panel_keyboard`) показывает
«Участники / Скримы / Объявление» при `vice+`, а «⚙️ Системные команды» — только для
жёстко зашитых ID `7899153362`, `5281584435` или `is_hidden_tester(user_id)`.
В папке «Участники»: пуш-сезон — `president/grand_vice`; «Назначить модерацию» и
«Проверить юзернеймы» — только `president`.

---

## 2. Права доступа

`utils/permissions.py`, иерархия `config.ROLES`: `president(0) < grand_vice(1) < vice(2) <
veteran(3) < helper(4) < member(5)` (меньше число — выше роль). Алиасы:
`grand_vice_president`→`grand_vice`, `vice_president`→`vice`.

- `is_any_admin(member)` — любая роль, кроме `member` (и только из `ROLES`).
- `can_edit_list(member)` — `has_role(member, EDIT_LIST_MIN_ROLE)`, т.е. `vice+`.
- `can_appoint_admins(member)` — `APPOINT_ADMIN_MIN_ROLE = "president"` (**только президент**).
- `get_admin_rights_from_file(user_id)` — чтение `admins.txt` на лету (`config.load_initial_admins`).
- `config.is_hidden_tester(uid)` — скрытые тестеры (`HIDDEN_TESTER_IDS` из секретов) получают
  права президента без записи в файл; во многих хендлерах они обходят проверки и не светятся в списках.
- `OWNER_IDS = {7899153362, 5281584435}` — владельцы; `system.py` и `keyboards.py` местами
  дублируют эти ID литералами.

Типовые проверки в турнирах: `is_any_admin` (создание, текущие турниры, `/set_tournament_topic`),
`_cb_is_admin` (все callback `trn:*`/`trnadm:*`), регистрация — без админ-прав (участник).

---

## 3. Карта административных модулей

### 3.1 `clan_management.py` — списки кланов, основы и твинки

Ответственность: редактирование составов кланов, смена тега/ника основы через API,
удаление, роли твинков, отчёт по незарегистрированным.

| Триггер | Право | Поведение |
|---|---|---|
| `📋 Редактировать список клана` | `can_edit_list` (`vice+`) или права из `admins.txt` | `AdminStates.choosing_clan_to_edit`, инлайн `edit_clan_sel:{squad|academy|events}` |
| `edit_clan_sel:<clan>` | то же | `purge_ghost_members(bot, clan)`, вывод основ + твинков (`member_twinks`), `AdminStates.waiting_edit_member_id` |
| ввод `user_id` | то же | карточка участника, `AdminStates.waiting_new_nick_for_member` |
| ввод `#TAG` твинка | то же | карточка твинка; кнопка `edit_twink_role:choose` (только `can_appoint_admins`, т.е. президент) |
| `edit_twink_role:set:<role>` | президент | `set_twink_role` + `sync_roster_msg(force=True)` + `log_admin_action` |
| `/delete` в состоянии ника | то же | удаление основы (`remove_member`) или твинка (`delete_twink`) |
| `edit_clan_back_to_sel`, `edit_list:cancel` | — | навигация/выход |
| `👤 Участники без ников` | любой админ (`OWNER_IDS`/`admins.txt`/БД) | `get_unregistered_members(clan)`; президент/гранд-вице/владелец видит все кланы |
| `/whoisntRegistr` (+ `whoisntregistr`, `who_isnt_registr`) | любой админ; **только ЛС или `ADMIN_CHAT_ID`** | `purge_ghost_members(bot, clan=None)`, группировка по кланам, чанки по 3800 символов |

Смена ника основы: `get_player_profile(tag)` → `upsert_member(..., registered=1, clan=clan)` →
`sync_roster_msg`. Все действия пишутся в `utils.admin_logger.log_admin_action`.

### 3.2 `moderation.py` — роли администрации

Кнопка `⚙️ Назначить модерацию` (`can_appoint_admins` = президент) → `mod_action:new` /
`mod_action:edit` → `AdminStates.waiting_appoint_user` → `appoint:<user_id>:<role>` →
подтверждение `cf_role:<user_id>:<new>:<old>:save|cancel`.
`manual_roles:<user_id>` открывает `appoint_role_keyboard(user_id)` (все роли, кроме `member`),
`appoint:cancel` — выход.

`HIERARCHY = ["president","grand_vice","vice","veteran","helper","member"]` — кнопки
«Повысить/Понизить» строятся по соседям в этом списке.

Сохранение (`cf_role:...:save`):
1. `upsert_member(user_id, role=new_role)`;
2. перезапись строки в `config.ADMINS_FILE_PATH` (`admins.txt`) в формате
   `uid:username:role:clan`; при `new_role == "member"` строка **удаляется**;
3. `config.reload_config()` (перечитывает роли на лету);
4. `log_admin_action` + ЛС игроку.

`🔄 Проверить юзернеймы` → `check_and_update_usernames(bot)` (та же функция, что в суточном APScheduler-задании). Права в самом хендлере не проверяются — доступ ограничен только клавиатурой.

### 3.3 `membership.py` — «санитар составов»

Пользовательских хендлеров нет — только `@router.startup()`, поднимающий
`membership_janitor_task(bot)`: первый прогон через 90 с, далее каждые 900 с.

`_find_duplicate_memberships()` ищет игроков более чем в одном `league_members`
(по `joined_at`, `id` оставляет самую позднюю запись). Лидера (`slot_index == 1`)
автоматически не снимает — пишет предупреждение в админ-лог. `_apply_membership_purge()`
удаляет дубли и `league_deputies`, затем вызывает `league_db.enforce_verification_requirement`.
Уведомления игрокам — ЛС, лог — `log_admin_action(admin_id=0, admin_name="system")`.

> `/whoisntRegistr` живёт **не здесь**, а в `clan_management.py`.

### 3.4 `twinks.py` — добавление твинка

Локальный FSM `AddTwinkState.owner → .tag`. Вход: `➕ Добавить твинк` (`can_edit_list`).
Шаг 1 — Telegram ID или `@username` основы (обязателен `player_tag` в БД).
Шаг 2 — игровой тег; `get_player_profile()`; клуб из API должен совпасть с `config.CLAN_TAGS`,
тег не должен быть основным аккаунтом и не должен принадлежать другому владельцу.
Затем `add_twink(owner_id, game_tag, nick, trophies, clan)`, `sync_roster_msg(force=True)`,
лог. Навигация: reply-кнопки `◀️ Назад`, `❌ Отмена`, `🔙 Назад в админку`.

> `twinks.py` дополнительно регистрирует собственный хендлер `👥 Управление участниками`
> (фильтр `can_edit_list`) — он срабатывает раньше `panel.py`.

### 3.5 `announcements.py` — объявления в новости кланов

`📢 Сделать объявление` (`can_edit_list`) → `AdminStates.waiting_announcement_text` →
рассылка в **`config.ADMIN_NEWS_TARGETS`** (3 клана: `chat_id` + `thread_id`), текст или
фото с подписью, `parse_mode="HTML"`. `/cancel` — отмена. Ошибки HTML ловятся
(`TelegramBadRequest: can't parse entities`) и попадают в отчёт.

### 3.6 `system.py` — системные команды и сервисная навигация

| Триггер | Право | Поведение |
|---|---|---|
| `⚙️ Системные команды` | ID `7899153362` / `5281584435` / hidden tester (иначе тихий `return`) | памятка по скрытым командам |
| `🔙 Назад в админку` | роль ≠ `member` | `admin_panel_keyboard(role, user_id)` |
| `◀️ Выйти из админки` (+ подстрока `Выйти из админ`) | любая | `main_menu(member)` |
| `/SetupBotVigarikThreads` (`F.text ==`) | два владельца + hidden tester | создаёт 4 топика (`main_admin`, `squad`, `academy`, `events`) в `LOGS_CHAT_ID or ADMIN_CHAT_ID`, пишет `system_settings.topic_id_<key>` |
| `/get_id` (`F.text ==`) | любая | ID текущего чата |
| callback `run_username_check` | без проверки прав | `check_and_update_usernames(bot)` |

`/SetupBotVigarikThreads`, `/reload_config` и `get_id` **дублируются в `main.py`**
(там `reload_config` — строго ID `7899153362`). Хендлеры `main.py` регистрируются на
диспетчере раньше роутеров, поэтому версия из `system.py` для этих строк недостижима.

### 3.7 `scrims.py` — админ-мониторинг скримов

`👀 Незакрытые скримы` (`is_any_admin`) → список скримов со статусами
`league_db.SCRIM_ACTIVE_STATUSES = ("searching","invited","scheduled","awaiting_scores")`
(таблица `scrims` в `league.db`), по каждой стороне: сдан ли счёт и число скриншотов.

Callbacks: `adm_scrim:close:<id>` (запрос подтверждения) → `adm_scrim:close_yes:<id>`
(статус `cancelled`, MMR не меняется, ЛС лидерам с учётом `/notify_off scrims`,
`log_admin_action`) / `adm_scrim:close_no`, обновление `adm_scrim:refresh`, возврат `adm_scrim:back`.

Кнопка `📜 История игр` из этой же папки обрабатывается вне пакета —
`league/history.py::admin_history` (`_is_admin`).

### 3.8 `scheduler.py` — автостарт турниров

`@router.startup()` → `init_tournament_tables()`, затем `tournament_scheduler_task(bot)`:
первая итерация через 45 с, далее раз в 60 с `get_due_tournaments()` →
`start_tournament(bot, id)`. Ошибки логируются, цикл не падает.

---

## 4. Турнирная подсистема

### 4.1 Поддерживаемые форматы (строго по коду)

- Типы: `1v1`, `2v2`, `3v3`, `showdown` (`TOURNAMENT_TYPES`).
- Формат матча: только **`BO3`** или **`BO5`** (`trn:fmt:BO3` / `trn:fmt:BO5`); для `showdown`
  `t_format = NULL` и вопрос не задаётся.
- Соло-режимы: `1v1`, `showdown` — регистрируется игрок, `league_id = NULL`; лимит считается
  в игроках. `showdown` жёстко `team_limit = 10`.
- Командные: `2v2`, `3v3` — регистрирует **лидер состава**; в составе должно быть не меньше
  `_players_per_team` занятых игроков. Лимит считается в командах (2..128).
- `2v2` с ровно двумя игроками помечается в карточке как «дуо» (без иных проверок).
- Сетка: `next_pow2(n)`. Если `n` не степень двойки — плей-ин:
  `autos = size - n` команд проходят сразу во 2-й круг, `playin = n - size/2` матчей в 1-м.
- Матч за 3-е место — отдельная ветка `bracket='third'`.
- Тестовый турнир (`is_test=1`): те же правила, но анонс только в тестовый топик и без
  массовой рассылки в ЛС; доступны боты (`Бот N`, `leader_id = -(900000+N)`, тег `BOT`).

### 4.2 Создание — `tournament_create.py`

Вход `🏆 Создание турнира` (`is_any_admin`) → `state.clear()`, `TournamentStates.choosing_type`.

Шаги:
1. `trn:type:<key>` → для `showdown` сразу `t_limit=10`, `t_format=None` и переход к дате;
   иначе `choosing_format`.
2. `trn:fmt:BO3|BO5` → `choosing_limit`.
3. `trn:limit:none` / `trn:limit:set` (→ `waiting_limit_number`, число 2..128, кнопка
   `trn:limit:none_input`) / `trn:back:limit|format|type`.
4. `waiting_datetime`: `_normalise_scheduled` (форматы `ДД.ММ ЧЧ:ММ` и `ДД.ММ.ГГГГ ЧЧ:ММ`,
   текущий год по умолчанию) → сводка + `trn:confirm` или `trn:confirm_test`.
5. `trn:confirm[_test]`: `create_tournament_row(...)` → `_publish_tournament_posts` →
   `_broadcast_tournament_dm` → отчёт + `log_admin_action`.

Охранник `tournament_input_guard` (состояния `waiting_limit_number`, `waiting_datetime`,
фильтр `F.text.startswith("/") | F.text.in_(TOURNAMENT_GUARD_TEXTS)`) очищает FSM, если
админ нажал пункт меню или команду.

### 4.3 Регистрация — `tournament_registration.py`

Единственный вход: `trn:reg:<tournament_id>` (кнопка «✅ Зарегистрироваться»).
Проверки по порядку: турнир существует и `status == "registration"`; лимит не исчерпан;
пользователь ещё не зарегистрирован (лидер).

- Соло: `member.registered == 1`; для `1v1` — ещё и членство в клановом чате
  (`get_user_clans` или `member["clan"] in CLAN_CHATS`; hidden tester проходит всегда).
  `add_tournament_team(tid, None, uid, name, tag)`.
- Команды: `league_db.get_user_league(uid)`; регистрирует только `leader_id`;
  `len(get_league_members(..., occupied_only=True)) >= _players_per_team`;
  команда ещё не в списке. `add_tournament_team(tid, league_id, leader_id, name, tag)`.

Успех → ЛС с датой + `_refresh_tournament_posts`. Уникальный индекс
`(tournament_id, leader_id)` не даёт дублей (функция вернёт `False`).

### 4.4 Старт и сетка — `tournament_start.py`, `bracket.py`

`start_tournament(bot, tid, manual_by=0)`:
1. статус должен быть `registration` (иначе `None` — защита от двойного старта);
2. `< 2` участников → `status='cancelled'`, ЛС зарегистрированным, возврат `{"cancelled": True,...}`;
3. `set_tournament_status(tid, "running")` (атомарно: `WHERE status != ?`);
4. `generate_first_round(tid, teams)` — матчи 1-го круга + предсоздание 2-го при плей-ине;
5. финальная карточка + `render_bracket_image(...)`; посты из `tournament_posts`
   обновляются `edit_message_media`, при ошибке — новое сообщение в топик; если постов нет —
   публикация в `_tournament_topics`;
6. ЛС лидерам первой пары (контакт соперника через `_leader_contact`), ЛС командам с
   автопроходом, `_notify_next_pairs` для уже укомплектованных пар 2-го круга;
   ЛС остальным участникам состава. Лимит — `asyncio.sleep(0.05)`.
   Возврат: `{"cancelled": False, "teams", "notified", "byes"}`.

Правила `bracket.py`:
- `_bracket_layout(names)` → `(rounds, autos)`; `rounds[0]` — плей-ин или полный первый круг,
  `rounds[1]` — победители плей-ина + автопроходы, дальше пустые слоты до финала.
- Слоты плей-ина нумеруются **подряд** (1,2,3…): продвижение `_next_slot = (round+1, (slot+1)//2)`,
  сторона — нечётный слот → `team_a_id`, чётный → `team_b_id`.
- `create_match(..., partial=False)`: если одна сторона пуста — матч сразу `status='bye'` с
  `winner_team_id`; `partial=True` (слот ждёт плей-ин) — остаётся `pending`.
- `_promote_byes` (до 12 итераций) закрывает автопроходы (`bye` → `done`), продвигая победителей.
- `_advance_winner` пишет `done/winner/loser/finished_at` и победителя в следующий раунд;
  число раундов считается от **числа команд** (`_total_rounds`), а не от числа матчей.
- `_ensure_third_place` создаёт `third`-матч, когда оба полуфинала закрыты и у обоих есть `loser_team_id`.
- `_tournament_is_over` — финал единственный и `done/bye`, и матч за 3-е место (если есть) закрыт.
- `_podium` (1/2/3 место), `_bracket_board` (текстовая сетка), `_bracket_text` (fallback без Pillow).

### 4.5 Отрисовка — `bracket_image.py`

`render_bracket_image(names, title, matches=None) -> BytesIO | None`
(`None`, если Pillow недоступен или отрисовка упала; вызывающий код откатывается на текст).

- `PIL_AVAILABLE`, `Image/ImageDraw/ImageFont`; шрифты `_FONT_FILES`:
  `sans`/`bold`/`serif`/`serif_bold` — DejaVu в `/usr/share/fonts/...`, фолбэк на
  `C:/Windows/Fonts/arial|segoeui|times|georgia`. Нет файла — `ImageFont.load_default`.
- Тема: `BRACKET_THEME = "sunset"` (жёстко), палитры в `BR_THEMES`
  (`sunset`, `protocol`, `board`, `ledger`), подписи `BR_THEME_LABELS`.
  Переключение комментарием обещано через `/bracket_theme`, но **такой команды в коде нет**.
- Фон: `_custom_bracket_bg()` ищет картинку в `_BRACKET_BG_FILES`
  (`assets/bracket_bg.png|jpg|webp`, `league/assets/tournament_bg.*`, корень проекта);
  иначе рисуется `_sunset_bracket_bg()` (море/закат/палуба, сглаживание в 2×, затем
  `Image.blend` с тёмным слоем).
- Данные: `_preview_data` (только имена — предварительная сетка) и `_live_data` (реальные
  матчи: колонка «Участники» → колонки раундов; пустые слоты подписаны
  «Победитель пары N»/«ждёт»). `_third_and_placements` добавляет блок 3-го места и призёров,
  `_active_state` подсвечивает текущий раунд.
- `_clean_team` вырезает эмодзи/дингбаты (DejaVu их не рисует), `🆚` → « vs ».
- Итог: `_render_legacy(...)` → PNG-байты → `io.BytesIO`.

### 4.6 Карточки и уведомления — `tournament_cards.py`, `tournament_notify.py`

`tournament_cards.py`:
- `_tournament_card(tournament, teams)` — анонс: тип, формат, лимит, старт, первые 10 участников
  (`… и ещё N`), правила по типу.
- `_tournament_reg_kb(tid)` — `trn:reg:<tid>`.
- `TOURNAMENT_TEST_TOPIC = {chat_id: -1002187842577, thread_id: 405196}` — единственный топик
  тестовых турниров.
- `_saved_tournament_topics()` читает `system_settings` (`vigarik.db`) по ключам
  `tournament_topic_%`; `_tournament_topics(is_test)` = `config.TOURNAMENT_TOPICS` +
  сохранённые (для теста — только тестовый топик). В `config.py` `TOURNAMENT_TOPICS`
  **отсутствует**, так что боевые топики задаются только командой `/set_tournament_topic`.
- `_publish_tournament_posts` — фото-анонс с подписью ≤1024 + отдельное сообщение правил;
  сохраняет `tournament_posts`; возвращает `(ok, failed)`.
- `_broadcast_tournament_dm` — ЛС всем `registered == 1` (учёт `is_muted(uid,"tournaments")`),
  лидеру — кнопка регистрации, остальным — подсказка про состав; тестовый турнир — только создателю.
- `_refresh_tournament_posts` — на регистрации обновляет анонс, после старта делегирует `_repost_bracket`.

`tournament_notify.py`:
- `_leader_contact(uid, fallback)` — `@username` либо ссылка `tg://user?id=`; для `uid <= 0`
  («тест-бот») возвращает имя с пометкой.
- `_repost_bracket` — правит пост (`edit_message_media`/`edit_message_text`), при ошибке
  (лимит 2 суток) удаляет и публикует заново, обновляя `tournament_posts.message_id`.
- `_notify_next_pairs` — ЛС лидерам всех `pending`-пар с обеими командами; флаг
  `tournament_matches.notified` гарантирует одно уведомление на пару.

### 4.7 Результаты — `tournament_results.py`

1. Лидер пишет `/result` или `/результат` (`F.text.in_`), турнир `running`, есть
   `pending`-матч с обеими командами (`_find_user_pending_match`) → `TournamentResultStates.waiting_result`.
2. Фото (`F.photo`) копятся в `result_photos`, текст/подпись — в `result_note`; `/…` отменяет.
3. `trnres:send` → запись в `tournament_results` (`status='pending'`) → пост в `ADMIN_CHAT_ID`
   (media group до 10 фото либо фото/текст) с кнопками
   `trnres:win:<result_id>:<team_id>` и `trnres:rej:<result_id>`.
4. `trnres:win` (админ): `status='accepted'`, `decided_by/decided_at`, `score_text` (≤60 симв.)
   → `_apply_confirmed_result` → сообщение в чат.
5. `trnres:rej`: `status='rejected'` + ЛС автору с просьбой пересдать `/result`.

`_apply_confirmed_result(bot, tid, match, winner_id, loser_id, score_text, admin_name, admin_id)` —
общий пайплайн (используется и ручным вводом из `tournament_admin.py`):
`_advance_winner` → `_promote_byes` → `_ensure_third_place` → ЛС победителю/проигравшему →
`_repost_bracket` → `_notify_next_pairs` → если `_tournament_is_over`:
`status='finished'`, подиум в ЛС всем лидерам, повторный `_repost_bracket` → `log_admin_action`.

### 4.8 Админ-управление — `tournament_admin.py`

Вход `📋 Текущие турниры` (`is_any_admin`) или callback `trnadm:list`
(`get_active_tournaments` — все, кроме `finished`/`cancelled`).

| Callback | Действие |
|---|---|
| `trnadm:open:<tid>` | карточка: статус, тип, формат, лимит, старт, поданные составы; `state.clear()` |
| `trnadm:limit:<tid>` / `trnadm:nolimit:<tid>` | `TournamentAdminStates.waiting_new_limit` (2..128, не меньше уже поданных) / снятие лимита |
| `trnadm:start:<tid>` → `trnadm:start_yes:<tid>` | досрочный старт через `start_tournament(..., manual_by=...)` |
| `trnadm:cancel:<tid>` | `status='cancelled'`, ЛС командам, снятие кнопок с постов |
| `trnadm:del:<tid>` → `trnadm:del_yes:<tid>` | удаление постов, ЛС лидерам, `_drop_tournament_rows` (каскад), лог |
| `trnadm:repost:<tid>` | на регистрации — `_refresh_tournament_posts` (возвращает кнопку регистрации), иначе `_repost_bracket` |
| `trnadm:res:<tid>` → `trnadm:mview:<mid>` → `trnadm:mset:<mid>:a|b` | ручной ввод победителя через `_apply_confirmed_result` |
| `trnadm:addlist:<tid>:<page>` → `trnadm:addpick:<tid>:<league_id>` | ручная запись состава (только не соло), страницы по 8 |
| `trnadm:addbot:<tid>` / `trnadm:fillbots:<tid>` | добавить одного бота / до лимита (только `is_test`) |
| `trnadm:shuffle:<tid>` | `shuffle_tournament_teams` — жеребьёвка, seed в БД, предпросмотр пар и автопроходов |
| `trnadm:recreate:<tid>` | `TournamentAdminStates.waiting_recreate_datetime` → новый турнир с теми же настройками и участниками (без ЛС), затем `_publish_tournament_posts` |

Команда `/set_tournament_topic` (`is_any_admin`, только внутри топика кланового чата
из `CLAN_CHATS`) сохраняет `system_settings["tournament_topic_<clan>"] = {"chat_id","thread_id"}`.

Кнопки карточки зависят от статуса: `registration` — лимит/старт/отмена/добавление
(кроме соло)/боты (тест); `running` — «Записать итог матча» и отмена; `finished|cancelled` —
«Пересоздать»; всегда — «Обновить пост», «Удалить турнир», «К списку».

---

## 5. Схема БД турниров (`tournament_db.py`)

Файл: **`league/league.db`** (`league_db.DB_PATH`, env `LEAGUE_DB_PATH`).
Соединение `league_db.get_connection()` с `PRAGMA foreign_keys = ON` и `Row`-фабрикой,
поэтому каскады реальны. `init_tournament_tables()` создаёт/дополняет схему и кэширует
результат в `_ready_for_db` по пути БД; вызывается лениво из каждой функции и на старте
из `scheduler.py`.

### `tournaments`
`id` PK, `t_type TEXT NOT NULL`, `t_format TEXT`, `team_limit INTEGER` (NULL = без лимита),
`starts_at TEXT NOT NULL` (`ДД.ММ.ГГГГ ЧЧ:ММ`), `status TEXT DEFAULT 'registration'`,
`created_by INTEGER`, `created_at DATETIME`, `is_test INTEGER DEFAULT 0`.
Статусы: `registration` → `running` → `finished` | `cancelled` (легаси `announced` терпится:
`get_active_tournaments` исключает только `finished`/`cancelled`).

### `tournament_teams`
`id` PK, `tournament_id` FK→tournaments(CASCADE), `league_id` (NULL для соло),
`leader_id NOT NULL`, `name`, `tag`, `seed` (жеребьёвка), `registered_at`.
Уникальный индекс `(tournament_id, leader_id)`.

### `tournament_matches`
`id` PK, `tournament_id` FK(CASCADE), `round_no`, `slot_no`, `bracket` (`main`|`third`),
`team_a_id`, `team_b_id`, `winner_team_id`, `loser_team_id`,
`status` (`pending`|`bye`|`done`), `score_text`, `created_at`, `finished_at`,
`notified INTEGER DEFAULT 0`.
Уникальный индекс `(tournament_id, bracket, round_no, slot_no)`.

### `tournament_results`
`id` PK, `match_id` FK→tournament_matches(CASCADE), `tournament_id`, `reporter_id`,
`reporter_team_id`, `text_note`, `photos` (JSON-массив `file_id`), `status`
(`pending`|`accepted`|`rejected`), `decided_by`, `decided_at`, `created_at`.

### `tournament_posts`
`id` PK, `tournament_id` FK(CASCADE), `clan_key`, `chat_id NOT NULL`, `thread_id`,
`message_id NOT NULL` — привязка анонсов/сетки для edit/repost/delete.

Индексы: `idx_tournament_team_unique`, `idx_tournament_match_slot`,
`idx_tournament_status`, `idx_tournament_posts_t`, `idx_tournament_matches_t`,
`idx_tournament_results_m`.

Ключевые функции: `init_tournament_tables`, `create_tournament_row`, `get_tournament`,
`get_tournament_teams`, `add_tournament_team`, `shuffle_tournament_teams`,
`save_tournament_post`, `get_tournament_posts`, `get_active_tournaments`,
`set_tournament_limit`, `set_tournament_status`, `get_due_tournaments`,
`get_tournament_matches`, `create_match`, `_team_row`, `_team_name`, `_m_get`,
`_find_user_pending_match`, `_pending_full_matches`, `_collect_tournament_for_delete`,
`_drop_tournament_rows`.

Связанное хранилище в `vigarik.db` (`system_settings`): `tournament_topic_<clan>` (JSON
`{"chat_id","thread_id"}`), `topic_id_<key>` (топики логов). Настройки `/notify_off`
хранятся отдельно (`utils/notify_settings.py`).

---

## 6. Шпаргалка

### 6.1 Callback-префиксы

| Префикс | Модуль | Назначение |
|---|---|---|
| `edit_clan_sel:`, `edit_clan_back_to_sel`, `edit_list:cancel` | `clan_management` | выбор клана / выход |
| `edit_twink_role:choose|back|set:<role>` | `clan_management` | роль твинка (президент) |
| `mod_action:new|edit` | `moderation` | режим назначения модерации |
| `appoint:<uid>:<role>`, `appoint:cancel`, `manual_roles:<uid>` | `moderation` | выбор роли |
| `cf_role:<uid>:<new>:<old>:save|cancel` | `moderation` | подтверждение роли |
| `adm_scrim:close|close_yes|close_no|refresh|back` | `scrims` | принудительное закрытие скрима |
| `run_username_check` | `system` | ручная проверка юзернеймов |
| `trn:type:`, `trn:fmt:`, `trn:limit:`, `trn:back:`, `trn:cancel`, `trn:confirm`, `trn:confirm_test` | `tournament_create` | мастер турнира |
| `trn:reg:<tid>` | `tournament_registration` / `tournament_cards` | регистрация |
| `trnres:send`, `trnres:win:<rid>:<team_id>`, `trnres:rej:<rid>` | `tournament_results` | результат матча |
| `trnadm:list|open|limit|nolimit|start|start_yes|cancel|del|del_yes|repost|res|mview|mset|addlist|addpick|addbot|fillbots|shuffle|recreate` | `tournament_admin` | админ-управление |

### 6.2 Команды

| Команда | Право | Модуль | Комментарий |
|---|---|---|---|
| `/result`, `/результат` | лидер команды с активным матчем | `tournament_results` | фото + счёт, заявка в чат админов |
| `/set_tournament_topic` | `is_any_admin` | `tournament_admin` | только в топике клана из `CLAN_CHATS` |
| `/whoisntRegistr`, `/whoisntregistr`, `/who_isnt_registr` | любой админ | `clan_management` | ЛС или `ADMIN_CHAT_ID`; нереги в чатах |
| `/SetupBotVigarikThreads` | 2 владельца (в `main.py` — только `7899153362`) + hidden tester | `system.py` / `main.py` | создание топиков логов |
| `/reload_config` | только `7899153362` | `main.py` | `reload_bot_config()` + лог |
| `get_id` (подстрока), `/get_id` | любая | `main.py` / `system.py` | `main.py` перехватывает раньше |
| `/start_season` | `OWNER_IDS` | `push_system/handlers.py` | фиксация старта пуш-сезона |
| `/check_season` | `OWNER_IDS` | `push_system/handlers.py` | проверка норм и отчёт |
| `/notify_off [tournaments|scrims]` | игрок | `handlers/start.py` | отключение уведомлений |
| `/bracket_theme` | — | — | **не реализована** (только комментарий) |

### 6.3 FSM-состояния и их входы

| Состояние | Вход | Выход |
|---|---|---|
| `AdminStates.waiting_appoint_user` | `mod_action:new|edit` | `appoint:*`, `/cancel`, `/back` |
| `AdminStates.choosing_clan_to_edit` | `📋 Редактировать список клана`, `edit_clan_back_to_sel` | `edit_clan_sel:*`, `edit_list:cancel` |
| `AdminStates.waiting_edit_member_id` | `edit_clan_sel:<clan>` | `user_id`/`#TAG`, `edit_list:cancel` |
| `AdminStates.waiting_new_nick_for_member` | выбор основы/твинка | тег основы / `/delete` / кнопки роли твинка |
| `AdminStates.waiting_announcement_text` | `📢 Сделать объявление` | отправка текста/фото, `/cancel` |
| `AdminStates.waiting_proposal_answer` | `handlers/proposals.py` | ответ админа на заявку |
| `TournamentStates.choosing_type/format/limit/waiting_limit_number/waiting_datetime` | `🏆 Создание турнира` | `trn:confirm[_test]`, `trn:cancel`, guard-тексты |
| `TournamentResultStates.waiting_result` | `/result` | `trnres:send`, `/cancel` |
| `TournamentAdminStates.waiting_new_limit` | `trnadm:limit:<tid>` | число 2..128, `trnadm:nolimit`, guard |
| `TournamentAdminStates.waiting_recreate_datetime` | `trnadm:recreate:<tid>` | корректная дата, guard |
| `AddTwinkState.owner/tag` (`twinks.py`) | `➕ Добавить твинк` | ID/@username → тег, `◀️ Назад`/`❌ Отмена` |

---

## 7. Инварианты и точки риска

1. **Один источник статуса.** Старт возможен только из `status='registration'`;
   `set_tournament_status` меняет статус лишь если он отличается — гонка «планировщик vs админ»
   разрешается этим `UPDATE ... WHERE status != ?`.
2. **Слоты матчей.** Плей-ин нумеруется подряд; сторона следующего слота определяется
   чётностью (`нечётный → team_a`, `чётный → team_b`). Любая «перенумерация» слотов ломает
   продвижение победителей и отрисовку.
3. **Число раундов** считается от количества команд (`_total_rounds`), а не от созданных матчей —
   иначе финал не создаётся/не закрывается.
4. **BYE vs partial.** `create_match(partial=True)` не должен превращаться в `bye`, иначе
   команда «автопроходит» до определения соперника плей-ина.
5. **Идемпотентность уведомлений** — флаг `tournament_matches.notified`; при ручных правках
   БД его нужно сбрасывать, иначе лидеры не получат соперника.
6. **Посты турнира.** Telegram не даёт редактировать сообщения старше 2 суток: `_repost_bracket`
   пересоздаёт пост и **обязан** обновить `tournament_posts.message_id`, иначе следующие
   обновления уйдут в мёртвый `message_id`.
7. **Топики турниров.** `config.TOURNAMENT_TOPICS` отсутствует — без `/set_tournament_topic`
   анонсы боевых турниров не публикуются (в отчёте создания при этом печатается текст про
   «новостные топики», что уже неверно). Тестовые — всегда `TOURNAMENT_TEST_TOPIC`.
8. **Дубли хендлеров.** `/reload_config`, `/SetupBotVigarikThreads`, `get_id` перекрыты
   версиями из `main.py`; `👥 Управление участниками` — версией из `twinks.py`.
   Правки в `system.py`/`panel.py` могут не проявиться.
9. **Проверки прав в callback.** `run_username_check` и `🔄 Проверить юзернеймы` не проверяют
   права внутри хендлера (только видимость кнопки); `mod_action:edit`/`appoint_receive_user`
   не пере-проверяют `can_appoint_admins` на шаге ввода.
10. **`admins.txt` — вторая копия прав.** `moderation.py` синхронизирует БД и файл; при понижении
    до `member` строка удаляется. Ручное редактирование файла требует `/reload_config`
    (или `config.reload_config()`).
11. **Скрытые тестеры и боты.** `is_hidden_tester` подменяет имя на «🧪 Тест»/«@тестер»,
    обходит проверки чата и состава. Боты тестовых турниров имеют `leader_id < 0`; любой код,
    который шлёт ЛС, обязан пропускать такие ID. `_leader_contact` это учитывает.
12. **`system.py::/SetupBotVigarikThreads` содержит баг**: финальный `message.answer(report,
    report_type="HTML")` — неверный kwarg (нужно `parse_mode`), ответ упадёт с `TypeError`
    уже после создания топиков.
13. **FSM-гигиена.** Все новые шаги ввода обязаны иметь guard на `F.text.startswith("/") |
    F.text.in_(TOURNAMENT_GUARD_TEXTS)`, иначе текст кнопки меню уйдёт в число/дату.
14. **`_ready_for_db`** кэширует инициализацию по строке пути БД: при смене `LEAGUE_DB_PATH`
    в одном процессе таблицы будут пересозданы, но соединения с прежним файлом не закрываются.
