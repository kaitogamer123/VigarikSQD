# Система лиги: составы, скримы, MMR и биржа LFT

Справочник по модулю `league/` Telegram-бота VigarikBot. Источник истины — код в `league/`. База модуля — `league/league.db` (путь переопределяется `LEAGUE_DB_PATH`).

---

## 1. Архитектура модуля

### Два независимых роутера

| Роутер | Файл-сборка | Состав | Регистрация в `main.py` |
|---|---|---|---|
| `league` (`Router(name="league")`) | `league/handlers.py` | `ui`, `creation`, `overview`, `applications`, `invitations`, `roster`, `deputies`, `search` | `dp.include_router(league_router)` — **позже** competitive |
| `competitive` (`Router(name="competitive")`) | `league/competitive.py` | `verification`, `scrims`, `scrim_results`, `history` + `scrim_watchdog_task` | `dp.include_router(competitive_router)` — **раньше** league |

Порядок важен: тексты «⚔️ Лиги», «📜 История матчей», кнопки верификации обрабатывает `competitive`, а корень составов и всё остальное — `league`.

`league_db.py` при импорте сам вызывает `init_league_db()` (строка 1039), плюс `handlers.py` вызывает его явно. Поэтому схема и миграции применяются при старте бота.

### Общие утилиты

`league/shared.py`
- `PERMISSION_LABELS` — подписи прав заместителя (`can_review_apps`, `can_invite`, `can_kick`, `can_toggle_open`).
- `LeagueStates` — FSM: `waiting_for_name`, `waiting_for_tag`, `waiting_invite_target`, `waiting_apply_text`, `waiting_lft_comment`.
- `_main_member(user_id)` — читает `members` из `vigarik.db` напрямую.
- `_fill_slot(conn, league_id, user_id)` — **ключевая** операция вступления: проверяет, что игрок нигде не состоит, занимает минимальный свободный `slot_index`, копирует ник/тег/username/кубки, выключает LFT, удаляет заявки и приглашения игрока; если свободных слотов не осталось — закрывает набор (`is_open=0`) и чистит заявки/приглашения состава.

`league/competitive_common.py`
- `SCRIM_TYPE_LABEL = {"normal": "⚔️ Обычный", "random": "🎲 Рандомный", "friendly": "🤝 Дружеский"}`.
- `LEAGUES_MENU_BUTTONS = {"⚔️ Лиги", "🏆 Лиги", "Лиги"}`, `VERIFY_BUTTON_TEXTS = {"✅ Верифицировать состав", "🛡 Верифицировать состав"}`.
- `DATETIME_RE`, `SCORE_RE`, `SCRIM_MENU_TEXTS` (большой `frozenset` всех кнопок/команд) — защита ввода: кнопки меню и `/команды` никогда не считаются датой/счётом.
- `ScrimStates` (`waiting_datetime`, `waiting_score`, `waiting_screenshots`), `ScrimFormatState = _FormatExtraStates.waiting_format` (отдельный класс, чтобы не мутировать `ScrimStates`).
- `_is_admin(uid)` — админ, если роль в `members` выше `member` (`is_any_admin`) **или** uid есть в `admins.txt` (`get_admin_rights_from_file`).
- `_is_leader`, `_is_verified`, `_fmt_dt`, `_parse_score`, `_valid_score`, `_fmt_signed`, `_history_line`, `_normalise_scheduled`, `_leagues_menu`, `_reply`, `_back_inline`, `_show_root` (ленивый импорт `league.handlers.show_root` — разрыв цикла).

`league/ui.py`
- `show_root(message, state, user_id)` — корень «Составы 🏆 (BetaTest)»: очищает FSM, показывает состав/роль/статус набора и reply-клавиатуру по роли.
- `_root_keyboard` / `_settings_keyboard` — наборы кнопок лидера, заместителя, участника, «без состава».
- `_send_all(message, edit, viewer_id)` — «🌍 Все составы»: сортировка `is_verified DESC, mmr DESC, id DESC`, скрытые составы фильтруются, если зритель не `is_hidden_tester` и не `president`/`grand_vice`.
- `_row_verified` (терпит legacy-колонку `verified`), `_row_mmr`, `_lft_active`, `_input_keyboard`, `_back_row`.

### Точки входа

- Главное меню (`utils/keyboards.py:main_menu`) → **`Составы🏆 (BetaTest)`** (плюс legacy «Составы 🏆 (BetaTest)», «Лиги 💀 (BetaTest)») → `ui.open_compositions` → `show_root`.
- Верифицированный лидер видит **`🏆 Лиги`** → `competitive.open_leagues_menu` (требует лидер + верификация).
- Админ-панель (`handlers/admin_features/`): «🤺 Скримы» → «👀 Незакрытые скримы» (`handlers/admin_features/scrims.py`, мониторинг и принудительное закрытие `adm_scrim:*`, статус `cancelled`, MMR не меняется), «📜 История игр», турниры (используют то же соединение `league_db.get_connection`).

---

## 2. Составы: создание, верификация, роли

### Создание (`creation.py`)

Кнопки `➕ Создать состав` / `➕ Создать лигу`. Запрещено, если игрок уже в составе. FSM: `waiting_for_name` → `waiting_for_tag`.

- Название: **2–40 символов**.
- Тег: **1–5 символов**, приводится к верхнему регистру, проверяется уникальность без учёта регистра (`UPPER(tag)`); при занятом теге — ошибка.
- `INSERT INTO leagues (name, tag, leader_id, is_open=1, hidden, is_verified)`; `hidden = is_hidden_tester(user_id)`, и **`is_verified = hidden`**: скрытые тестеры получают сразу верифицированный и скрытый состав.
- В `league_members` создаётся **ровно 4 строки**: слот 1 — лидер (`role='лидер'`), слоты 2–4 — пустые (`user_id=NULL`, `game_nick='-- Свободное место --'`, `role='участник'`).
- Размер состава жёстко 4 (`for slot in range(2, 5)`, отображение `(N/4)`).

### Верификация (`verification.py` + `league_db.py`)

Кнопка `✅/🛡 Верифицировать состав` — только лидер, только неверифицированный состав. Условия:

1. Занятых слотов **≥ 3** (`VERIFICATION_MIN_MEMBERS = 3`, сейчас N/4).
2. Хотя бы **3** занятых участника «в клане»: `count_clan_members` считает по `vigarik.db:members` строки с `registered = 1 AND clan IS NOT NULL AND TRIM(clan) != ''`.
3. Нет активной заявки (`get_pending_verify_request`).

Создаётся `league_verify_requests(status='pending')`, заявка с составом уходит в `ADMIN_CHAT_ID` с кнопками `vrf:accept:{req_id}` / `vrf:reject:{req_id}`.

Админский флоу: `vrf:accept:` → подтверждение `vrf:accept_yes:` (аналогично reject) → `decide_verify_request` (только из `pending`, `decided_by`) → `set_league_verified(id, True)` → ЛС лидеру. Отклонение — только ЛС лидеру с просьбой добрать 3+ из клана.

**Автоснятие верификации**: `enforce_verification_requirement(league_id)` → если `is_verified=1`, а занятых стало `< 3`, ставит `is_verified=0` и возвращает `{revoked, count, leader_id, name, tag}`. Вызывается после кика, выхода, передачи состава с выходом, авто-выхода из клана и админской чистки дублей.

### Роли

| Роль | Где хранится | Как получить |
|---|---|---|
| 👑 Лидер | `leagues.leader_id` + `league_members.role='лидер'` (slot 1) | создание / `transfer_leadership` |
| 🛡 Заместитель | строка в `league_deputies` + `league_members.role='заместитель'` | лидер через `set_deputy` |
| 👤 Участник | `league_members.role='участник'` | `_fill_slot` |

`get_user_league(user_id)` возвращает `leagues.*` + `slot_index`, `member_role`, `is_deputy`, `can_review_apps`, `can_invite`, `can_kick`, `can_toggle_open` (LEFT JOIN `league_deputies`).

`has_management_permission(user_id, permission)` — лидеру `True` всегда; заместителю — только если `is_deputy=1` и соответствующий флаг = 1. `DEPUTY_PERMISSIONS = ("can_review_apps", "can_invite", "can_kick", "can_toggle_open")`.

---

## 3. Управление составом

`overview.py`
- «🌍 Все составы» / «🌍 Все лиги» / «📝 Подать заявку…» → `_send_all`; кнопки `league:info:{id}`.
- Карточка `composition_card_text(composition, members)` — общая для списка и для приглашения из LFT.
- В карточке: `📝 Подать заявку` (`league:apply_send:{id}`) только если зритель не в составе и `is_open=1`.

`roster.py`
- «👥 Участники состава» — список 4 слотов с ролями; кнопка «назад» ведёт в настройки для лидера/зама, иначе в корень.
- «🔒 Закрыть набор / Открыть набор» — `can_toggle_open`, переключает `leagues.is_open`.
- «🚪 Выгнать участника» — `can_kick`; нельзя кикнуть лидера и себя; `leave_league(target)` (лидеру запрещено) + `enforce_verification_requirement`; исключённому ЛС.
- «👑 Передать лидерство» — только лидер, список занятых слотов кроме себя; `transfer_leadership(league_id, old, new)`: удаляет запись заместителя у нового лидера, старому ставит `slot_index=-1`, новому `slot_index=1, role='лидер'`, обновляет `leagues.leader_id`, чистит `composition_departures` обоих; старый лидер получает бывший слот нового с `role='участник'`.
- «💥 Распустить состав» — только лидер; `dissolve_league` удаляет `league_members`, `league_deputies`, `league_applications`, `league_invites`, `composition_departures` и саму `leagues`.
- «🚪 Выйти из состава» — участник: подтверждение `comp:leave:yes`; лидер-одиночка: только распустить (`comp:dissolve:yes`); лидер с составом: выбор преемника `comp:leaveto:{uid}` → `comp:leaveleadyes:{uid}` = `transfer_leadership(..., remove_old=True)` (старый слот освобождается).
- После выхода/передачи всегда вызывается `enforce_verification_requirement` и, при отзыве, ЛС лидеру.
- `comp:cancel` — отмена действия.

`deputies.py`
- «🛡 Управление заместителями» — только лидер. Список участников кроме лидера (`comp:deputy:{uid}`), назначение через `set_deputy` (нельзя слот 1; все 4 права = 1, `role='заместитель'`), панель прав `comp:depperm:{uid}:{permission}` → `toggle_deputy_permission`, «🗑 Снять заместителя» → `comp:depremove:{uid}` → `comp:depremoveyes:{uid}` (`remove_deputy`: удаляет строку, возвращает `role='участник'`).
- В панели: `✅/❌` маркеры, `PERMISSION_LABELS`.

---

## 4. Заявки и приглашения

### Заявки (`applications.py`)

- `league:apply_send:{league_id}`: нельзя, если уже в составе; требуется `is_open=1` и свободный слот; FSM `LeagueStates.waiting_apply_text`.
- Текст заявки не пустой; перед вставкой повторно проверяются `is_open`/свободный слот; дубликат `(league_id, user_id)` не создаётся (проверка `SELECT 1`, уникального индекса нет).
- «📩 Мои заявки» — свои заявки, отзыв `league:withdraw_app:{app_id}` (удаление только своей).
- «📋 Заявки в состав» / «📋 Просмотреть заявки» — `can_review_apps`; список `league:app_detail:{app_id}`, приём `league:accept:{app_id}`, отказ `league:reject:{app_id}`.
- Приём: `app["league_id"]` должен совпадать с составом менеджера, затем `_fill_slot`; удаляются **все** заявки и приглашения игрока, `lft_disable`; ЛС игроку и лидеру (ник/тег; скрытым тестерам тег маскируется `@тестер`).
- Отказ: удаление заявки этого состава, иначе «Заявка устарела».

### Приглашения (`invitations.py`)

- «➕ Пригласить игрока» (`can_invite`) → FSM `waiting_invite_target`; цель ищется в `vigarik.db:members` по: числовому Telegram ID, `player_tag` (без `#`, UPPER), точному `game_nick`, `username`.
- Проверки: игрок не в составе, есть свободный слот; `INSERT INTO league_invites` (уникальный индекс `idx_unique_invite(league_id, invitee_id)` → `IntegrityError` = «уже отправлено»).
- «📥 Приглашения в состав»: `league:invite_view:{id}` → `league:invite_accept:{id}` / `league:invite_reject:{id}`.
- Приём: нельзя, если уже в составе; `_fill_slot`; удаляются приглашения и заявки игрока; `lft_disable`; ЛС игроку (с карточкой тега лидера) и лидеру.

---

## 5. Скримы, MMR и история

### Типы и константы

`SCRIM_TYPE_LABEL`: `normal` (⚔️ Обычный), `random` (🎲 Рандомный), `friendly` (🤝 Дружеский). Форматы — только `BO3` и `BO5`.

MMR (`league_db.py`):

```python
MMR_NORMAL = (10, -7)   # (победа за карту, поражение за карту)
MMR_RANDOM = (15, -10)
```

`SCRIM_ACTIVE_STATUSES = ("searching", "invited", "scheduled", "awaiting_scores")`. Прочие статусы: `completed`, `expired`, `declined`, `cancelled` (админский).

### Создание (`scrims.py`)

Общие требования: **лидер** и **верифицированный** состав (`_need_verified_leader`), иначе ошибка.

- **Обычный / дружеский**: выбор соперника из `get_verified_leagues(exclude_id=my_id)` (только `is_verified=1`, `hidden=0`) → `scrim:opp:{league_id}`; проверка, что соперник верифицирован и не свой. `state.update_data(scrim_type=...)`.
- **Рандомный**: пул `_eligible_random_rivals` — верифицированные, кроме себя, кроме `last_random_opponent(my_id)` и тех, у кого `last_random_opponent(их_id) == my_id` (нельзя два раза подряд с одним соперником). Пул сохраняется в `random_pool`, сразу запрашивается дата.
- Дата: свободный ввод, `_normalise_scheduled` принимает `DD.MM HH:MM` (год — текущий) и `DD.MM.YYYY HH:MM`; проверки «в прошлом» нет. Ввод фильтруется `_scrim_input_allowed` (regex даты/счёта, не команда, не кнопка).
- Формат: callback `scrim:fmt:BO3` / `scrim:fmt:BO5` (обрабатывается в состоянии `ScrimFormatState`).
- Обычный/дружеский: `create_scrim(status="invited", expire_hours=24)`; если у лидера соперника включён мут `scrims` — вызов не отправляется; ЛС с «Принять/Отклонить» (`scrim:inv_accept:`/`scrim:inv_decline:`).
- Рандомный: `create_scrim("random", fmt, ..., status="searching", expire_hours=24)`; рассылка всем лидерам пула (кроме замьюченных) с `scrim:random_accept:{id}`; организатор не раскрывается.
- Приём `scrim:inv_accept:`: статус `invited`, проверка, что это его приглашение, проверка `invite_expires_at` (просроченное → `expired`), статус → `scheduled`, ЛС инициатору.
- Приём `scrim:random_accept:`: статус `searching`, вызывающий — лидер верифицированного состава, не свой скрим, повторная проверка «два раза подряд» в обе стороны, атомарный захват `claim_random_scrim` (UPDATE только при `status='searching' AND opponent_league_id IS NULL`) → `scheduled`; ЛС обеим сторонам.
- Отклонение `scrim:inv_decline:` → `declined`.

### Результаты (`scrim_results.py`)

- «🏁 Мои скримы» — активные скримы (`get_active_scrims_for_leader`): для лидера — по его uid, для участника — активные скримы лидера, отфильтрованные по `league_id`.
- `scrim:view:{id}` — карточка; кнопка «🏁 Скрим завершён» (`scrim:finish:{id}`) видна лидерам сторон при статусе `scheduled` / `awaiting_scores`.
- Ввод счёта: FSM `waiting_score`; счёт вводится **в порядке challenger/opponent** (`a/b`), допускаются разделители `/ : -`; `_parse_score` (числа ≤ 9), `_valid_score`: BO3 — `2:0/2:1` или зеркальные, BO5 — `3:0..3:2` или зеркальные. Записывается `save_score_report(scrim_id, side, a, b)`.
- Скриншоты: FSM `waiting_screenshots`, любое число фото, `add_scrim_screenshot` (JSON-массив `file_id` в `challenger_shots` / `opponent_shots`), затем `scrim:shots_done:{id}` требует **≥ 1 скриншот** от отправителя.
- Если вторая сторона ещё не отправила счёт — статус `awaiting_scores`, ЛС второй стороне.
- Оба счёта совпали → `complete_scrim`. Не совпали → `clear_score_reports` (обнуляет счета и скриншоты, статус `scheduled`) и ЛС обеим сторонам.
- `complete_scrim` идемпотентен по статусу `completed` и требует заполненные `challenger_score_a` и `opponent_score_a`: пишет `status='completed'`, `completed_at`, `mmr_challenger`, `mmr_opponent`, прибавляет MMR к `leagues.mmr` обеих сторон. Возвращает `{score_a, score_b, delta_a, delta_b}`. Для `friendly` дельты 0 и в тексте «MMR не меняется».

### Формула MMR (точно)

`calc_mmr(scrim_type, score_a, score_b)`:

- `friendly` → `(0, 0)`.
- иначе `win, loss = MMR_RANDOM if scrim_type == "random" else MMR_NORMAL`;
  `delta_challenger = score_a * win + score_b * loss`,
  `delta_opponent  = score_b * win + score_a * loss`.

То есть MMR считается **по картам**, а не за матч. Примеры BO3: `2:0` → `+20 / −14`; `2:1` → `+13 / −4`; `1:2` → `−4 / +13`. BO5 `3:2` (обычный) → `+16 / −11`; рандомный `3:0` → `+45 / −30`. Ограничений снизу/сверху нет (MMR может уйти в минус). Функция `add_mmr` в коде не используется — изменения делает только `complete_scrim`.

### История (`history.py`)

- «📜 История матчей» — `get_league_history(league_id, limit=10)`, `status='completed'`, сортировка по `completed_at DESC`; строка `_history_line(..., perspective_league_id)` переворачивает счёт для соперника и показывает дельту своей стороны; для `friendly` — «без MMR».
- «📜 История игр» — только админ (`_is_admin`), `get_recent_completed(limit=10)` + кнопки `hist:team:{league_id}` (до 20 верифицированных составов) → история состава `limit=15`.

---

## 6. Биржа игроков LFT (`search.py`)

Константы (`config.py`): `LFT_TTL_DAYS = 7`, `LFT_PAGE_SIZE = 10`, `LFT_TOGGLE_COOLDOWN_SEC = 60`, `LFT_COMMENT_MAX_LEN = 200`.

### Включение / остановка / продление

- «🔎 Я ищу команду» — требуется `members.registered = 1` и отсутствие состава. Если анкета уже активна — показывается карточка. Иначе проверяется кулдаун, `lft_set_active(uid, True, 7)` (создаёт или перезапускает: `is_active=1`, `expires_at = now + 7 days`, комментарий сохраняется), затем показ карточки и **фоновая рассылка лидерам** (`asyncio.create_task(_notify_leaders)`).
- «⏹ Остановить поиск» → `lft_set_active(uid, False)`, возврат в корень.
- `lft:toggle` — то же переключение из карточки; включение тоже рассылает анкету.
- Кулдаун 60 с — **в памяти процесса** (`_last_toggle: dict[int, float]`, `time.monotonic()`), после рестарта сбрасывается; на `lft:extend` не действует.
- `lft:extend` — `lft_touch(uid, 7)` продлевает `expires_at` и включает анкету. **Повторной рассылки лидерам при продлении нет.**
- `lft:comment` — FSM `waiting_lft_comment`; пустой текст удаляет комментарий; лимит `LFT_COMMENT_MAX_LEN` (200), хранится обрезанным до 200.
- `lft:status` — legacy-callback показа карточки (кнопкой сейчас не используется).
- Тумблер лидера «🔔 Уведомления о поиске: Вкл/Выкл» (`F.text.startswith("🔔 Уведомления о поиске")`, `lft:notify_toggle`) — переключает `leagues.notify_lft`; только лидер.

### Карточка

`_card_text`: ник, тег (скрытым тестерам — `@тестер`), кубки, клан (`CLAN_DISPLAY` + `CLAN_HEADER_EMOJI`), «В поиске с» (`created_at`), «Скрытие» (`expires_at`), комментарий. Своя карточка — кнопки `lft:toggle` («⏹ Остановить поиск»), `lft:comment`, `lft:extend` («🔁 Продлить на 7 дней»).

### Список анкет

`lft_list(page, per_page, include_hidden)` + `lft_count`: только `is_active=1 AND expires_at > now`, игрок `registered=1`, и `(clan не пуст OR hidden=1)`; скрытые (`members.hidden=1`) исключаются, если зритель не `is_hidden_tester` и не `is_top_admin`. Сортировка `updated_at DESC`. Пагинация `lft:list:{page}`, карточка `lft:card:{uid}`. Для чтения `members` БД подключается через `ATTACH DATABASE` (`_lft_attach_members`), при ошибке — fallback без данных игрока.

### Приглашение из биржи

`_invite_allowed(caller, target, composition)` — все условия:
1. не сам себя;
2. есть состав;
3. `has_management_permission(caller, "can_invite")` (лидер или зам с правом);
4. `_has_free_slot(league_id)`: занятых `< 4` **и** есть строка с `user_id IS NULL`;
5. цель не состоит ни в одном составе;
6. нет уже существующего приглашения `(league_id, invitee_id)`.

`lft:invite:{uid}` создаёт `league_invites`, отправляет игроку карточку состава + `league:invite_accept:{invite_id}` / `league:invite_reject:{invite_id}`; если ЛС закрыты — приглашение остаётся в таблице и видно в «📥 Приглашения в состав».

### Рассылка лидерам

`_notify_leaders(bot, user_id)` — после активации: берёт `lft_leaders_with_free_slot()` = составы с `notify_lft=1`, `hidden=0`, есть пустой слот и занятых `< 4`; пропускает лидера с тем же uid; отправляет карточку с кнопками `lft:invite:{uid}` и `lft:card:{uid}`, пауза 0.05 с. Ошибки ЛС логируются и не прерывают рассылку.

### Автоснятие анкет

- Вступление в состав: `_fill_slot` и `lft_disable` при приёме заявки/приглашения.
- Выход из клана / снятие регистрации: `handle_clan_departure` вызывает `lft_disable`; `lft_expire_stale` дополнительно массово выключает анкеты, у кого `members` отсутствует, `registered != 1` или клан пуст (**кроме `hidden=1`**).
- Истечение TTL: `lft_expire_stale` выключает `expires_at <= now` и присылает ЛС «Твоя анкета скрыта» с кнопкой `lft:extend`. Запускается `lft_watchdog_task` раз в час.

---

## 7. Сторожевые задачи

| Задача | Где | Старт / период | Условие срабатывания |
|---|---|---|---|
| `scrim_watchdog_task` | `league/watchdog.py`, реэкспорт из `league/competitive.py` | `sleep(30)`, далее каждые **300 с** | `get_expired_scrims()`: `status IN ('invited','searching')` и `invite_expires_at <= now` → `status='expired'`; ЛС инициатору (и сопернику для `invited`), с учётом мута `scrims` |
| `lft_watchdog_task` | `main.py` (не в `league/`) | `sleep(60)`, далее каждые **3600 с** | `lft_expire_stale(bot)`: снятие «мёртвых» и истёкших анкет + ЛС с `lft:extend` |
| `composition_departure_monitor_task` | `utils/composition_departure_monitor.py` | `sleep(60)`, далее каждые **600 с** | `get_due_departures()`: `check_after <= now` (24 ч после выхода лидера из клана) |

Детали `composition_departure_monitor`:
- Проверяет лидера в чатах `CLAN_CHATS` (`get_chat_member`, статус не `left`/`kicked`) и в игре через Brawl Stars API (клан в `CLAN_TAGS`). Если `reason='brawl_stars'` — достаточно возврата в **игровой** клуб; если `reason='telegram'` — достаточно любого чата или игры.
- Вернулся → `cancel_pending_departure`, ЛС «лидерство сохранено».
- API вернул `None` (недоступен) → проверка откладывается (состав не отдаётся).
- Иначе `finalize_pending_departure`: преемник — первый заместитель по `appointed_at`, иначе самый ранний по `joined_at` участник → `transfer_leadership(..., remove_old=True)` + `enforce_verification_requirement`; если преемников нет — `dissolve_league`.
- `handle_clan_departure(user_id, reason, old_clan, player_tag)`: обычного участника удаляет сразу (`leave_league` + проверка верификации), лидеру создаёт/обновляет `composition_departures` с `check_after = now + 1 day` (повторные сигналы **не продлевают** срок — `ON CONFLICT DO UPDATE` не трогает `check_after`). Вызывается из `handlers/chat_events.py` (Telegram) и `utils/roster_sync.py` (Brawl Stars).

---

## 8. База `league/league.db`

`league_db.py`: `DB_PATH = os.getenv("LEAGUE_DB_PATH") or "league/league.db"`, `get_connection()` (`timeout=20`, `row_factory=Row`, `PRAGMA foreign_keys=ON`), `init_league_db()` — `CREATE TABLE IF NOT EXISTS` + безопасные `ALTER TABLE`-миграции.

### Таблицы

**`leagues`** — состав.
`id PK`, `name`, `tag`, `leader_id`, `is_open DEFAULT 1`, `record_league DEFAULT 0` (legacy, не используется), `created_at`, `is_verified DEFAULT 0` (миграция), `mmr DEFAULT 0` (миграция), `notify_lft DEFAULT 1` (миграция), `hidden DEFAULT 0` (миграция).

**`league_members`** — 4 слота на состав.
`id PK`, `league_id FK→leagues(id) ON DELETE CASCADE`, `slot_index`, `user_id` (NULL = свободно), `game_nick`, `player_tag`, `username`, `role DEFAULT 'участник'`, `trophies_record DEFAULT 0`, `joined_at`.
Индексы: `idx_unique_league_member(league_id, user_id) WHERE user_id IS NOT NULL`, `idx_league_members_joined(league_id, joined_at, id)`.

**`league_deputies`** — гранулярные права заместителей.
`id PK`, `league_id NOT NULL FK`, `user_id NOT NULL`, `appointed_at`, `can_review_apps DEFAULT 1`, `can_invite DEFAULT 1`, `can_kick DEFAULT 1`, `can_toggle_open DEFAULT 1`; `UNIQUE(league_id, user_id)`; индекс `idx_deputies_order(league_id, appointed_at, id)`.

**`league_applications`** — заявки на вступление.
`id PK`, `league_id FK`, `user_id`, `text_reason`, `sent_at`.

**`league_invites`** — приглашения.
`id PK`, `league_id FK`, `inviter_id`, `invitee_id`; `UNIQUE INDEX idx_unique_invite(league_id, invitee_id)`.

**`league_verify_requests`** — заявки на верификацию.
`id PK`, `league_id NOT NULL FK`, `leader_id NOT NULL`, `status DEFAULT 'pending'` (`pending|accepted|rejected`), `created_at`, `decided_at`, `decided_by`.

**`composition_departures`** — отложенная передача состава.
`user_id PK`, `league_id NOT NULL FK`, `reason NOT NULL` (`telegram|brawl_stars`), `old_clan`, `player_tag`, `left_at`, `check_after NOT NULL` (= now + 1 day); индекс `idx_composition_departures_due(check_after)`.

**`scrims`** — скримы и история матчей.
`id PK`, `scrim_type NOT NULL`, `format NOT NULL`, `challenger_league_id NOT NULL`, `opponent_league_id`, `challenger_leader_id NOT NULL`, `opponent_leader_id`, `challenger_name/tag`, `opponent_name/tag`, `scheduled_text`, `status DEFAULT 'invited'`, `created_at`, `invite_expires_at`, `challenger_score_a/b`, `opponent_score_a/b`, `challenger_shots`/`opponent_shots` (JSON-массив `file_id`), `mmr_challenger`, `mmr_opponent`, `completed_at`.
Индексы: `idx_scrims_status(status)`, `idx_scrims_leagues(challenger_league_id, opponent_league_id)`.

**`lft_searches`** — анкеты биржи.
`user_id PK`, `comment DEFAULT ''`, `is_active DEFAULT 1`, `created_at`, `updated_at`, `expires_at NOT NULL`; индекс `idx_lft_active(is_active, expires_at, updated_at)`.

> В том же файле `league.db` лежат турнирные таблицы, создаваемые вне `league/`: `tournaments`, `tournament_teams`, `tournament_posts`, `tournament_matches`, `tournament_results` (`handlers/admin_features/tournament_db.py` через `league_db.get_connection`).

### Ключевые функции доступа

- Составы: `get_league`, `get_user_league`, `get_league_members(league_id, occupied_only)`, `get_verified_leagues(exclude_id)`, `count_occupied_members`, `count_clan_members(user_ids)` (читает `vigarik.db`).
- Роли/права: `has_management_permission`, `set_deputy`, `remove_deputy`, `toggle_deputy_permission`.
- Жизненный цикл: `transfer_leadership(..., remove_old)`, `leave_league`, `dissolve_league`, `_clear_member_row`, `choose_successor`, `_fill_slot` (в `shared.py`).
- Верификация: `create_verify_request`, `get_pending_verify_request`, `get_verify_request`, `decide_verify_request`, `set_league_verified`, `enforce_verification_requirement` (константа `VERIFICATION_MIN_MEMBERS = 3`).
- Выход из клана: `handle_clan_departure`, `get_due_departures`, `finalize_pending_departure`, `cancel_pending_departure`.
- Скримы: `create_scrim`, `get_scrim`, `set_scrim_status`, `get_expired_scrims`, `get_active_scrims_for_leader`, `claim_random_scrim`, `last_random_opponent`, `save_score_report`, `add_scrim_screenshot`, `get_scrim_shots_count`, `clear_score_reports`, `complete_scrim`, `calc_mmr`, `add_mmr` (не используется), `get_league_history`, `get_recent_completed`.
- LFT: `lft_get`, `lft_set_active`, `lft_is_active`, `lft_disable`, `lft_touch`, `lft_set_comment`, `lft_list`, `lft_count`, `lft_leaders_with_free_slot`, `lft_expire_stale`, `_lft_attach_members`.

> Рассинхрон: текущий файл `league/league.db` в рабочей копии содержит **старую** схему (нет `lft_searches`, `leagues.notify_lft`, `leagues.hidden`). Все они добавляются автоматически при первом `init_league_db()` (импорт `league.handlers` / `league.league_db`). Не считать отсутствие колонок в файле отсутствием функциональности.

---

## 9. Шпаргалка: callbacks и FSM

### Callback-префиксы

| Префикс | Модуль | Назначение |
|---|---|---|
| `league:back_root` | `ui` / все | возврат в корень составов |
| `league:all_list` | `overview` | список всех составов (edit) |
| `league:info:{id}` | `overview` | карточка состава |
| `league:apply_send:{league_id}` | `applications` | начать заявку |
| `league:withdraw_app:{app_id}` | `applications` | отозвать свою заявку |
| `league:app_detail:{app_id}` | `applications` | заявка (менеджер) |
| `league:accept:{app_id}` / `league:reject:{app_id}` | `applications` | принять/отклонить |
| `league:invite_view:{id}` / `league:invite_accept:{id}` / `league:invite_reject:{id}` | `invitations`, `search` | приглашения |
| `comp:back:settings` / `comp:back:apps` / `comp:back:myapps` / `comp:back:invites` (`league:back_invites`) / `comp:back:kick` / `comp:back:transfer` / `comp:back:leave` | `ui`, `roster`, `applications`, `invitations` | навигация «назад» |
| `comp:kick:{uid}` → `comp:kickyes:{uid}` | `roster` | исключение |
| `comp:transfer:{uid}` → `comp:transferyes:{uid}` | `roster` | передача лидерства |
| `comp:dissolve:yes`, `comp:leave:yes`, `comp:leaveto:{uid}` → `comp:leaveleadyes:{uid}`, `comp:cancel` | `roster` | роспуск / выход |
| `comp:deputies:list`, `comp:deputy:{uid}`, `comp:depperm:{uid}:{perm}`, `comp:depremove:{uid}` → `comp:depremoveyes:{uid}` | `deputies` | заместители |
| `vrf:accept:{id}` / `vrf:reject:{id}` / `vrf:accept_yes:{id}` / `vrf:reject_yes:{id}` / `vrf:back:{id}` | `verification` | верификация |
| `scrim:opp:{league_id}`, `scrim:fmt:BO3|BO5` | `scrims` | создание |
| `scrim:inv_accept:{id}` / `scrim:inv_decline:{id}` / `scrim:random_accept:{id}` | `scrims` | ответ на вызов |
| `scrim:view:{id}` / `scrim:finish:{id}` / `scrim:shots_done:{id}` | `scrim_results` | результаты |
| `hist:team:{league_id}` | `history` | история состава (админ) |
| `lft:toggle` / `lft:status` / `lft:extend` / `lft:comment` | `search` | своя анкета |
| `lft:list:{page}` / `lft:card:{uid}` / `lft:invite:{uid}` | `search` | биржа и приглашение |
| `lft:notify_toggle` | `search` | тумблер `notify_lft` |
| `adm_scrim:close:{id}` → `adm_scrim:close_yes:{id}`, `adm_scrim:close_no`, `adm_scrim:refresh`, `adm_scrim:back` | `handlers/admin_features/scrims.py` | админ-мониторинг |

### FSM-состояния

- `LeagueStates` (`league/shared.py`): `waiting_for_name`, `waiting_for_tag`, `waiting_invite_target`, `waiting_apply_text`, `waiting_lft_comment`.
- `ScrimStates` (`league/competitive_common.py`): `waiting_datetime`, `waiting_score`, `waiting_screenshots`.
- `ScrimFormatState` = `_FormatExtraStates.waiting_format`.
- Выход из любого FSM — кнопки «◀️ Назад», «❌ Отмена», «◀️ Назад в составы» или `/cancel`; защита от «съедания» меню — `SCRIM_MENU_TEXTS` / `F.text.startswith("/")`.

---

## 10. Инварианты и расхождения с `readme.md`

### Инварианты (для `AGENTS.md`)

1. Состав — ровно **4 строки** `league_members`; лидер = `slot_index=1` + `leagues.leader_id`; `slot_index=-1` — временное состояние только внутри `transfer_leadership`.
2. Верификация: `occupied ≥ 3` **и** минимум 3 участника с `registered=1` и непустым `clan` в `vigarik.db`. Порог — `VERIFICATION_MIN_MEMBERS = 3`.
3. После **любого** уменьшения состава (кик, выход, передача с выходом, авто-выход, админ-чистка) обязателен `enforce_verification_requirement` — верификация снимается автоматически при `< 3`.
4. Создавать скримы, верифицировать, управлять заместителями, передавать/распускать состав может только лидер. Права заместителей — только через `league_deputies` и `has_management_permission`; не хардкодить проверки ролей.
5. MMR меняется **только** в `complete_scrim` по формуле за карту; ручных корректировок и лимитов нет; `friendly` всегда `(0,0)`.
6. `league.db` — отдельная БД; путь — `LEAGUE_DB_PATH` или `league/league.db`; чужие БД (`vigarik.db`) читать можно, писать — только через их модули (`database.py`).
7. Скрим нельзя завершить без двух совпавших счётов и **≥ 1 скриншота** от каждой стороны; при расхождении результаты стираются и статус возвращается в `scheduled`.
8. «Два раза подряд» ограничение действует **только** для `random` и только по последнему `completed` рандомному скриму (`last_random_opponent`), проверка в обе стороны.
9. LFT: активная анкета требует `registered=1`, отсутствия состава и `expires_at > now`; вступление в состав всегда выключает LFT; скрытые тестеры не попадают в публичные списки и не авто-снимаются при выходе из клана.
10. Скрытые тестеры (`HIDDEN_TESTER_IDS`) создают состав с `hidden=1` и сразу `is_verified=1`; их анкеты/теги маскируются (`@тестер`); составы с `hidden=1` исключены из `get_verified_leagues`, `lft_leaders_with_free_slot` и публичных списков (кроме президента/гранд-вице/тестеров).
11. Кулдаун LFT (60 с) — только в памяти процесса; не полагаться на него как на постоянный лимит.

### Расхождения / уточнения к `readme.md`

- `readme.md` называет `lft_watchdog_task` «периодически»: фактически старт через 60 с, далее **раз в час**, и живёт она в `main.py`, а не в `league/`.
- `scrim_watchdog_task` в readme — «каждые 5 минут»; в коде первый запуск через 30 с, далее 300 с (совпадает), но он **не трогает** скримы в статусе `scheduled`/`awaiting_scores` — они не истекают автоматически, только руками админа (`cancelled`).
- MMR «+10 / −7 за карту» верно, но итог матча — сумма по картам (BO3 `2:1` = `+13/−4`, а не `+10/−7`).
- readme не упоминает: обязательные скриншоты, 24-часовой TTL приглашений/поиска рандома, автоснятие верификации при `< 3`, отложенную на 24 ч передачу состава при выходе лидера из клана, отсутствие рассылки при `lft:extend`, in-memory кулдаун LFT, отсутствие проверки «дата в прошлом» при создании скрима.
- readme указывает «`league/league.db` — … турниры»: турнирные таблицы действительно лежат в этом файле, но создаются кодом `handlers/admin_features/tournament_db.py`, а не `league/`.
- В `leagues` осталась неиспользуемая legacy-колонка `record_league`; `add_mmr()` и `lft:status` — мёртвый код/legacy-callback.
- `lft_start` / `lft:toggle` считают анкету активной по `is_active=1`, не сверяя `expires_at` (в отличие от `lft_is_active` и карточки `lft:card`). Просроченная, но ещё не снятая сторожем анкета может показать карточку — окно закрывается часовым `lft_expire_stale`.
