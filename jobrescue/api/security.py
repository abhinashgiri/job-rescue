"""Request guard: loopback Host names only, and a custom header on API writes.

The Host check defeats DNS rebinding. The header check stops cross-site requests: a page
on another origin cannot add `X-JobRescue` without a CORS preflight, and the app never
answers one with CORS headers.
"""

from __future__ import annotations

import os
import re

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_LOOPBACK_HOST = re.compile(r"(127\.0\.0\.1|localhost|\[::1\])(:\d{1,5})?", re.IGNORECASE)
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def host_allowed(hosts: list[str]) -> bool:
    if len(hosts) != 1:
        return False
    if _LOOPBACK_HOST.fullmatch(hosts[0]):
        return True
    return hosts[0] == "testserver" and os.environ.get("JOBRESCUE_TESTING") == "1"


def _is_api(path: str) -> bool:
    return path == "/api" or path.startswith("/api/")


class SecurityMiddleware:
    """Plain ASGI (not BaseHTTPMiddleware) so the SSE stream is passed through untouched."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        api = _is_api(scope["path"])
        if not host_allowed(headers.getlist("host")):
            await _forbid("This app only answers on 127.0.0.1 or localhost.", scope, receive, send)
            return
        if api and scope["method"] not in _SAFE_METHODS and headers.get("x-jobrescue") != "1":
            await _forbid("Missing X-JobRescue header.", scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                out = MutableHeaders(scope=message)
                out.setdefault("X-Content-Type-Options", "nosniff")
                # Another site must not be able to frame the UI and steal a click on Submit.
                out.setdefault("X-Frame-Options", "SAMEORIGIN")
                out.setdefault("Referrer-Policy", "same-origin")
                if api:
                    out.setdefault("Cache-Control", "no-store")
            await send(message)

        await self.app(scope, receive, send_with_headers)


async def _forbid(detail: str, scope: Scope, receive: Receive, send: Send) -> None:
    await JSONResponse({"detail": detail}, status_code=403)(scope, receive, send)
