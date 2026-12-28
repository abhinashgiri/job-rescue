"""Request guard: known Host names only, a custom header on API writes, and in server mode
a login for everything but the login page itself.

The Host check defeats DNS rebinding. The header check stops cross-site requests: a page
on another origin cannot add `X-JobRescue` without a CORS preflight, and the app never
answers one with CORS headers.
"""

from __future__ import annotations

import os
import re

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .. import config
from . import session

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

# Reachable without a login in server mode. Everything not listed here needs one.
_OPEN_API = {("GET", "/api/session"), ("POST", "/api/login"), ("GET", "/api/health")}
_OPEN_PAGES = {"/", "/index.html", "/app.js", "/styles.css", "/icon.svg"}
_OPEN_FOLDERS = ("/js/", "/vendor/")

_FORWARDING_HEADERS = ("forwarded", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "x-real-ip")


def host_allowed(hosts: list[str]) -> bool:
    if len(hosts) != 1:
        return False
    if session.is_loopback_host(hosts[0]):
        return True
    if config.server_mode() and re.sub(r":\d{1,5}\Z", "", hosts[0].lower()) in config.public_hosts():
        return True
    return hosts[0] == "testserver" and os.environ.get("JOBRESCUE_TESTING") == "1"


def _under(path: str, *roots: str) -> bool:
    return any(path == root or path.startswith(root + "/") for root in roots)


def _is_own_browser(scope: Scope, headers: Headers) -> bool:
    """The agent's browser inside the container. A proxy on the same machine is a loopback
    peer too and may rewrite Host, so any sign of forwarding rules the request out."""
    return (
        session.is_loopback_host(headers.get("host", ""))
        and session.peer_is_loopback(scope)
        and not any(name in headers for name in _FORWARDING_HEADERS)
    )


def _open_without_login(scope: Scope, headers: Headers) -> bool:
    method, path = scope["method"], scope["path"]
    if (method, path) in _OPEN_API:
        return True
    if _under(path, "/demo"):
        return _is_own_browser(scope, headers)
    if method not in ("GET", "HEAD") or ".." in path:
        return False
    return path in _OPEN_PAGES or path.startswith(_OPEN_FOLDERS)


class SecurityMiddleware:
    """Plain ASGI (not BaseHTTPMiddleware) so the SSE stream is passed through untouched."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket":
            # The route checks session and Origin itself, before it accepts.
            if host_allowed(Headers(scope=scope).getlist("host")):
                await self.app(scope, receive, send)
            else:
                await receive()  # websocket.connect
                await send({"type": "websocket.close", "code": 1008, "reason": ""})
            return
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        path = scope["path"]
        api = _under(path, "/api")
        server = config.server_mode()
        https = server and session.is_https(scope)

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                out = MutableHeaders(scope=message)
                out.setdefault("X-Content-Type-Options", "nosniff")
                # Another site must not be able to frame the UI and steal a click on Submit.
                out.setdefault("X-Frame-Options", "SAMEORIGIN")
                out.setdefault("Referrer-Policy", "same-origin")
                if api:
                    out.setdefault("Cache-Control", "no-store")
                elif server and _under(path, "/files", "/browser/ws"):
                    out["Cache-Control"] = "no-store"
                if https:
                    out["Strict-Transport-Security"] = "max-age=31536000"
            await send(message)

        if not host_allowed(headers.getlist("host")):
            text = "Unknown host name." if server else "This app only answers on 127.0.0.1 or localhost."
            await _forbid(text, scope, receive, send_with_headers if server else send)
            return
        if api and scope["method"] not in _SAFE_METHODS and headers.get("x-jobrescue") != "1":
            await _forbid("Missing X-JobRescue header.", scope, receive, send_with_headers if server else send)
            return
        if server:
            if https:
                scope["scheme"] = "https"  # for redirects that spell out the address
            token = HTTPConnection(scope).cookies.get(session.COOKIE_NAME)
            if not _open_without_login(scope, headers) and not session.is_valid(token):
                await _login_first(path)(scope, receive, send_with_headers)
                return
        await self.app(scope, receive, send_with_headers)


def _login_first(path: str) -> Response:
    no_store = {"Cache-Control": "no-store"}
    if _under(path, "/api", "/files", "/browser"):
        return JSONResponse({"detail": "Log in first."}, status_code=401, headers=no_store)
    return RedirectResponse("/", status_code=303, headers=no_store)


async def _forbid(detail: str, scope: Scope, receive: Receive, send: Send) -> None:
    await JSONResponse({"detail": detail}, status_code=403)(scope, receive, send)
