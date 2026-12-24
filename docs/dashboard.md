# Веб-дашборд ViGarik Squad (`dashboard/`)

Отдельный лёгкий веб-сервер на `aiohttp` для мониторинга всех 4 SQLite-баз бота (`vigarik.db`, `player_stats.db`, `league/league.db`, `old_memb.db`), live-стрима логов и базовых админ-действий.

## 1. Настройка секретов (`server_secrets.env`)

Добавь в `server_secrets.env` (не коммитить!):

```env
DASHBOARD_PASSWORD=твой_надёжный_пароль
DASHBOARD_HOST=127.0.0.1
DASHBOARD_PORT=8080
# Опционально: свой секрет подписи cookie
# DASHBOARD_SESSION_SECRET=случайная_длинная_строка
```

Если `DASHBOARD_PASSWORD` не задан, локально используется пароль по умолчанию `vigarik`.

## 2. Запуск

- **Windows (локально):** запусти `run_dashboard.bat` (или `.venv\Scripts\python.exe -m dashboard.server`).
- **Linux VPS:**
  ```bash
  chmod +x start_dashboard.sh
  ./start_dashboard.sh
  ```
  Дашборд работает в отдельной `screen`-сессии `vigarik_dashboard`, независимо от процесса `vigarik_bot`.

## 3. Reverse proxy (nginx + HTTPS / sslip.io)

Пример блока `location` в nginx (с поддержкой SSE-стрима логов `/api/logs/stream`):

```nginx
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_buffering off;
    proxy_read_timeout 3600s;
}
```

## 4. Разделы и админ-действия

| Раздел | Данные и действия |
|---|---|
| **Обзор** | 6 KPI-блоков, 14-дневный график боёв/побед с тултипами, распределение по кланам, топ-бравлеры, прогресс пуша, лента событий |
| **Участники и твинки** | Поиск, фильтры, таблица твинков, выезжающий Drawer-профиль (окна 24ч/7д/30д/всего, тренд кубков 14д, любимые бравлеры, 25 последних боёв) |
| **Бои и мета** | Лидерборд по дельте кубков/ELO/WR/★, мета бравлеров, лента боёв с фильтрами |
| **Сезонный пуш** | Прогресс-бары Основы и Академии + правка коэффициентов и лиг минималок |
| **Составы, скримы, LFT** | Карточки составов (4 слота, MMR, верификация), скримы, активные LFT-анкеты |
| **Турниры** | Список турниров + Drawer с участниками и сеткой матчей |
| **Модерация** | Предложки (одобрить/отклонить), конфликты входа (закрыть), журнал `admin_actions.log` |
| **Логи и система** | Размеры БД/WAL, кол-во строк, live SSE-стрим логов с regex и фильтром уровня |

Все мутирующие действия (`POST /api/admin/*`) защищены HttpOnly-сессией, заголовком `X-Requested-With: fetch` и пишутся в `admin_actions.log` с префиксом `[WEB-DASHBOARD]`.
