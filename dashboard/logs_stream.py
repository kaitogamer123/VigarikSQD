"""Чтение логов бота и SSE-стриминг в реальном времени."""
import asyncio
import json
import re
from collections import deque
from pathlib import Path
from aiohttp import web

from .config import LOG_FILES, ROOT_DIR


def _discover_log_sources() -> dict[str, Path]:
    sources: dict[str, Path] = {}
    for key, path in LOG_FILES.items():
        sources[key] = path
    # Подхватываем также архивные логи в папке logs/, если есть.
    logs_dir = ROOT_DIR / "logs"
    if logs_dir.is_dir():
        for f in sorted(logs_dir.glob("*.log"), reverse=True)[:40]:
            sources[f"logs/{f.name}"] = f
    return sources


def list_log_sources() -> list[dict]:
    items = []
    for key, path in _discover_log_sources().items():
        exists = path.is_file()
        size = path.stat().st_size if exists else 0
        mtime = int(path.stat().st_mtime) if exists else 0
        items.append({
            "key": key,
            "name": path.name,
            "exists": exists,
            "size_bytes": size,
            "mtime": mtime,
        })
    return items


def read_log_tail(source_key: str, limit: int = 200, level: str = "", query: str = "") -> dict:
    sources = _discover_log_sources()
    path = sources.get(source_key) or LOG_FILES["bot_events"]
    if not path.is_file():
        return {"source": source_key, "lines": [], "total_matched": 0, "exists": False}

    limit = max(20, min(int(limit or 200), 1000))
    level_up = (level or "").strip().upper()
    pattern = None
    if query:
        try:
            pattern = re.compile(query, re.IGNORECASE)
        except re.error:
            pattern = re.compile(re.escape(query), re.IGNORECASE)

    matched: deque[str] = deque(maxlen=limit)
    total = 0
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line = raw.rstrip("\r\n")
                if not line:
                    continue
                if level_up and level_up not in line.upper():
                    continue
                if pattern and not pattern.search(line):
                    continue
                total += 1
                matched.append(line)
    except Exception as exc:
        return {"source": source_key, "lines": [f"[dashboard] Не удалось прочитать лог: {exc}"], "total_matched": 1, "exists": True}

    return {
        "source": source_key,
        "lines": list(matched),
        "total_matched": total,
        "exists": True,
    }


async def handle_logs_stream(request: web.Request) -> web.StreamResponse:
    """SSE-поток новых строк выбранного лог-файла."""
    source_key = request.query.get("source", "bot_events")
    sources = _discover_log_sources()
    path = sources.get(source_key) or LOG_FILES["bot_events"]

    response = web.StreamResponse(
        status=200,
        reason="OK",
        headers={
            "Content-Type": "text/event-stream",
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
    await response.prepare(request)

    offset = path.stat().st_size if path.is_file() else 0
    try:
        await response.write(f"event: ping\ndata: {json.dumps({'source': source_key})}\n\n".encode("utf-8"))
        while True:
            await asyncio.sleep(1.5)
            if not path.is_file():
                continue
            size = path.stat().st_size
            if size < offset:
                offset = 0  # файл был ротирован/очищен
            if size > offset:
                with path.open("r", encoding="utf-8", errors="replace") as fh:
                    fh.seek(offset)
                    chunk = fh.read()
                    offset = fh.tell()
                lines = [ln for ln in chunk.splitlines() if ln.strip()]
                if lines:
                    payload = json.dumps({"lines": lines}, ensure_ascii=False)
                    await response.write(f"event: log\ndata: {payload}\n\n".encode("utf-8"))
            else:
                await response.write(b": keepalive\n\n")
    except (asyncio.CancelledError, ConnectionResetError):
        pass
    return response
