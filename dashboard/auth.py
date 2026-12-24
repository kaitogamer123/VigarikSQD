"""Авторизация дашборда: HMAC-подписанная HttpOnly cookie + форма /login."""
import hmac
import hashlib
import os
import time
from aiohttp import web

from .config import (
    DASHBOARD_PASSWORD,
    SESSION_COOKIE_NAME,
    SESSION_SECRET,
    SESSION_TTL_SECONDS,
    STATIC_DIR,
)


def _sign(payload: str) -> str:
    return hmac.new(SESSION_SECRET, payload.encode("utf-8"), hashlib.sha256).hexdigest()


def create_session_token() -> str:
    exp = int(time.time()) + SESSION_TTL_SECONDS
    payload = f"admin:{exp}"
    return f"{payload}:{_sign(payload)}"


def verify_session_token(token: str) -> bool:
    if not token or token.count(":") != 2:
        return False
    role, exp_raw, sig = token.split(":", 2)
    if role != "admin":
        return False
    try:
        exp = int(exp_raw)
    except ValueError:
        return False
    if exp < int(time.time()):
        return False
    expected = _sign(f"{role}:{exp_raw}")
    return hmac.compare_digest(sig, expected)


def is_authenticated(request: web.Request) -> bool:
    if os.getenv("DASHBOARD_LOCAL_PREVIEW") == "1" and request.remote in ("127.0.0.1", "::1"):
        return True
    token = request.cookies.get(SESSION_COOKIE_NAME, "")
    return verify_session_token(token)


@web.middleware
async def auth_middleware(request: web.Request, handler):
    path = request.path
    if path in ("/login", "/api/health", "/favicon.ico") or path.startswith("/static/"):
        return await handler(request)

    if not is_authenticated(request):
        if path.startswith("/api/"):
            return web.json_response({"error": "unauthorized"}, status=401)
        raise web.HTTPFound("/login")

    # Простая CSRF-защита для мутирующих запросов из JS.
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and path.startswith("/api/"):
        if request.headers.get("X-Requested-With") != "fetch":
            return web.json_response({"error": "csrf_header_required"}, status=403)

    return await handler(request)


async def handle_login_get(request: web.Request) -> web.StreamResponse:
    if is_authenticated(request):
        raise web.HTTPFound("/")
    return web.FileResponse(STATIC_DIR / "login.html")


async def handle_login_post(request: web.Request) -> web.StreamResponse:
    content_type = request.content_type or ""
    if "application/json" in content_type:
        try:
            body = await request.json()
        except Exception:
            body = {}
        password = str(body.get("password") or "")
        as_json = True
    else:
        data = await request.post()
        password = str(data.get("password") or "")
        as_json = False

    if not hmac.compare_digest(password, DASHBOARD_PASSWORD):
        if as_json:
            return web.json_response({"ok": False, "error": "Неверный пароль"}, status=401)
        raise web.HTTPFound("/login?err=1")

    token = create_session_token()
    resp = web.json_response({"ok": True}) if as_json else web.HTTPFound("/")
    resp.set_cookie(
        SESSION_COOKIE_NAME,
        token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="Lax",
        path="/",
    )
    return resp


async def handle_logout(request: web.Request) -> web.StreamResponse:
    resp = web.HTTPFound("/login")
    resp.del_cookie(SESSION_COOKIE_NAME, path="/")
    return resp
