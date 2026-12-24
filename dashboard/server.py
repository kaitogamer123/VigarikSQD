"""Точка входа веб-дашборда ViGarik Squad (python -m dashboard.server)."""
import logging
import os
import sys
from pathlib import Path

from aiohttp import web

# Гарантируем, что корень проекта в sys.path при любом способе запуска.
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
os.chdir(ROOT_DIR)

from dashboard.admin_actions import (
    handle_broadcast,
    handle_conflict_resolve,
    handle_member_update,
    handle_proposal_status,
    handle_trigger_sync,
    handle_update_push_norm,
    handle_violations_get,
    handle_violations_send,
)
from dashboard.auth import auth_middleware, handle_login_get, handle_login_post, handle_logout
from dashboard.chat_api import (
    api_chat_add_topic,
    api_chat_import_json,
    api_chat_media_file,
    api_chat_messages,
    api_chat_react,
    api_chat_send,
    api_chat_tgfile_proxy,
    api_chats_gallery,
    api_chats_list,
)
from dashboard.config import DASHBOARD_HOST, DASHBOARD_PORT, STATIC_DIR
from dashboard.db_readers import (
    get_battles_and_meta,
    get_league_overview,
    get_member_full_profile,
    get_members,
    get_moderation_overview,
    get_overview,
    get_push_overview,
    get_system_health,
    get_tournament_detail,
    get_tournaments_overview,
)
from dashboard.logs_stream import handle_logs_stream, list_log_sources, read_log_tail

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("dashboard.server")


async def handle_index(request: web.Request) -> web.StreamResponse:
    return web.FileResponse(STATIC_DIR / "index.html")


async def handle_favicon(request: web.Request) -> web.StreamResponse:
    return web.FileResponse(STATIC_DIR / "favicon.png")


async def api_health(request: web.Request) -> web.Response:
    return web.json_response({"ok": True})


async def api_overview(request: web.Request) -> web.Response:
    return web.json_response(get_overview())


async def api_members(request: web.Request) -> web.Response:
    q = request.query
    data = get_members(
        q=q.get("q", ""),
        clan=q.get("clan", ""),
        role=q.get("role", ""),
        reg=q.get("reg", ""),
        sort=q.get("sort", "trophies"),
        page=int(q.get("page", 1) or 1),
        per_page=int(q.get("per_page", 50) or 50),
    )
    return web.json_response(data)


async def api_member_detail(request: web.Request) -> web.Response:
    try:
        uid = int(request.match_info["id"])
    except ValueError:
        return web.json_response({"error": "invalid_id"}, status=400)
    data = await get_member_full_profile(uid)
    if not data:
        return web.json_response({"error": "not_found"}, status=404)
    return web.json_response(data)


async def api_battles(request: web.Request) -> web.Response:
    q = request.query
    data = get_battles_and_meta(
        q=q.get("q", ""),
        mode=q.get("mode", ""),
        btype=q.get("btype", ""),
        result=q.get("result", ""),
        star_only=q.get("star") == "1",
        days=int(q.get("days", 7) or 7),
        page=int(q.get("page", 1) or 1),
        per_page=int(q.get("per_page", 50) or 50),
        clan=q.get("clan", ""),
    )
    return web.json_response(data)


async def api_push(request: web.Request) -> web.Response:
    return web.json_response(get_push_overview())


async def api_league(request: web.Request) -> web.Response:
    return web.json_response(get_league_overview())


async def api_tournaments(request: web.Request) -> web.Response:
    return web.json_response(get_tournaments_overview())


async def api_tournament_detail(request: web.Request) -> web.Response:
    try:
        tid = int(request.match_info["id"])
    except ValueError:
        return web.json_response({"error": "invalid_id"}, status=400)
    data = get_tournament_detail(tid)
    if not data:
        return web.json_response({"error": "not_found"}, status=404)
    return web.json_response(data)


async def api_moderation(request: web.Request) -> web.Response:
    return web.json_response(get_moderation_overview(status=request.query.get("status", "")))


async def api_system(request: web.Request) -> web.Response:
    return web.json_response(get_system_health())


async def api_logs_sources(request: web.Request) -> web.Response:
    return web.json_response({"sources": list_log_sources()})


async def api_logs(request: web.Request) -> web.Response:
    q = request.query
    data = read_log_tail(
        source_key=q.get("source", "bot_events"),
        limit=int(q.get("limit", 200) or 200),
        level=q.get("level", ""),
        query=q.get("q", ""),
    )
    return web.json_response(data)


def create_app() -> web.Application:
    app = web.Application(middlewares=[auth_middleware])
    app.router.add_get("/", handle_index)
    app.router.add_get("/favicon.ico", handle_favicon)
    app.router.add_get("/login", handle_login_get)
    app.router.add_post("/login", handle_login_post)
    app.router.add_post("/logout", handle_logout)
    app.router.add_get("/logout", handle_logout)

    # Read API
    app.router.add_get("/api/health", api_health)
    app.router.add_get("/api/overview", api_overview)
    app.router.add_get("/api/members", api_members)
    app.router.add_get("/api/members/{id}", api_member_detail)
    app.router.add_get("/api/battles", api_battles)
    app.router.add_get("/api/push", api_push)
    app.router.add_get("/api/league", api_league)
    app.router.add_get("/api/tournaments", api_tournaments)
    app.router.add_get("/api/tournaments/{id}", api_tournament_detail)
    app.router.add_get("/api/moderation", api_moderation)
    app.router.add_get("/api/system", api_system)
    app.router.add_get("/api/logs/sources", api_logs_sources)
    app.router.add_get("/api/logs", api_logs)
    app.router.add_get("/api/logs/stream", handle_logs_stream)

    # Chats & Media API
    app.router.add_get("/api/chats", api_chats_list)
    app.router.add_get("/api/chats/gallery", api_chats_gallery)
    app.router.add_get("/api/chats/tgfile/{file_id}", api_chat_tgfile_proxy)
    app.router.add_get("/api/chats/media/{path:.+}", api_chat_media_file)
    app.router.add_get("/api/chats/{id}", api_chat_messages)
    app.router.add_post("/api/chats/{id}/send", api_chat_send)
    app.router.add_post("/api/chats/{id}/react", api_chat_react)
    app.router.add_post("/api/chats/{id}/import", api_chat_import_json)
    app.router.add_post("/api/chats/{id}/topic", api_chat_add_topic)

    # Admin API
    app.router.add_get("/api/violations", handle_violations_get)
    app.router.add_post("/api/admin/violations/send", handle_violations_send)
    app.router.add_post("/api/admin/broadcast", handle_broadcast)
    app.router.add_post("/api/admin/members/{id}/update", handle_member_update)
    app.router.add_post("/api/admin/proposals/{id}/status", handle_proposal_status)
    app.router.add_post("/api/admin/conflicts/{id}/resolve", handle_conflict_resolve)
    app.router.add_post("/api/admin/push/norm", handle_update_push_norm)
    app.router.add_post("/api/admin/sync/trigger", handle_trigger_sync)

    app.router.add_static("/static/", STATIC_DIR, show_index=False)
    return app


def main() -> None:
    logger.info("Starting ViGarik Squad Dashboard on http://%s:%s", DASHBOARD_HOST, DASHBOARD_PORT)
    web.run_app(create_app(), host=DASHBOARD_HOST, port=DASHBOARD_PORT, print=None)


if __name__ == "__main__":
    main()
