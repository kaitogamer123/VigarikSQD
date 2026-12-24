#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

PY="venv/bin/python"
SCREEN_NAME="vigarik_dashboard"

if [ ! -x "$PY" ]; then
    echo "ОШИБКА: не найден $PY"
    exit 1
fi

echo "Перезапуск веб-дашборда ViGarik Squad..."
screen -S "$SCREEN_NAME" -X quit 2>/dev/null || true
sleep 1
screen -dmS "$SCREEN_NAME" "$PY" -m dashboard.server
sleep 2

if screen -list | grep -q "$SCREEN_NAME"; then
    echo "✅ Дашборд запущен в screen-сессии $SCREEN_NAME."
    screen -ls || true
else
    echo "❌ Не удалось запустить $SCREEN_NAME — пробую вывести ошибку:"
    "$PY" -m dashboard.server
    exit 1
fi
