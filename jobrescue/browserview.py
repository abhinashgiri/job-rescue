"""The remote view of the agent's browser (server mode only).

In the container Chromium runs on a virtual display that a VNC server shows on loopback.
This module serves the viewer page and carries the VNC bytes over a WebSocket. Whoever
holds that socket controls the browser, so every check runs before the handshake is
accepted. The stream itself (screen contents, typed keys) is never logged.
"""

from __future__ import annotations

import asyncio
import logging
import socket
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, WebSocket
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.requests import HTTPConnection

from . import config

log = logging.getLogger(__name__)

VIEWER_HTML = Path(__file__).resolve().parent / "static" / "browser-view" / "viewer.html"

SUBPROTOCOL = "binary"
CHUNK = 64 * 1024
MAX_FRAME = 1024 * 1024  # viewer -> server: keys, mouse moves and pasted text only
CONNECT_TIMEOUT = 5.0
CLOSE_TIMEOUT = 1.0
SESSION_CHECK_SECONDS = 30.0

NORMAL, UNSUPPORTED, REFUSED, TOO_BIG, UNREACHABLE = 1000, 1003, 1008, 1009, 1011
REPLACED = 4000  # tells the viewer not to reconnect, or two tabs would fight forever

router = APIRouter()

# Set to tell the current viewer that a newer one has taken over.
_current: Optional[asyncio.Event] = None


# --- checks -----------------------------------------------------------------


def _has_session(conn: HTTPConnection) -> bool:
    try:
        from .api import session
    except ImportError:
        return False
    token = conn.cookies.get(session.COOKIE_NAME)
    return bool(token) and bool(session.is_valid(token))


def _same_origin(conn: HTTPConnection) -> bool:
    """Browsers always send Origin on a WebSocket, and do not apply the same-origin
    policy to it: without this check any site could open the socket with our cookie."""
    origins, hosts = conn.headers.getlist("origin"), conn.headers.getlist("host")
    if len(origins) != 1 or len(hosts) != 1 or not hosts[0]:
        return False
    try:
        origin = urlsplit(origins[0])
    except ValueError:
        return False
    return origin.scheme in ("http", "https") and origin.netloc.lower() == hosts[0].lower()


def _allowed(ws: WebSocket) -> bool:
    return config.server_mode() and config.browser_view_enabled() and _same_origin(ws) and _has_session(ws)


def status() -> dict[str, bool]:
    """For health: is the view switched on, and does the VNC server answer? (Blocking, brief.)"""
    enabled = config.browser_view_enabled()
    running = False
    if enabled:
        try:
            socket.create_connection(config.vnc_address(), timeout=0.5).close()
            running = True
        except OSError:
            pass
    return {"enabled": enabled, "running": running}


# --- the page ---------------------------------------------------------------


@router.get("/browser", include_in_schema=False)
def viewer_redirect() -> Response:
    if not config.server_mode():
        raise HTTPException(404, "Not found.")
    return RedirectResponse("/browser/")


@router.get("/browser/", include_in_schema=False)
def viewer(request: Request) -> Response:
    if not config.server_mode():
        raise HTTPException(404, "Not found.")
    if not _has_session(request):  # the security middleware says so first; this is the backstop
        raise HTTPException(401, "Log in first.")
    page = VIEWER_HTML.read_text("utf-8")
    if not config.browser_view_enabled():
        page = page.replace('data-view="on"', 'data-view="off"')
    return HTMLResponse(page, headers={"Cache-Control": "no-cache"})


@router.get("/browser/credentials", include_in_schema=False)
def credentials(request: Request) -> Response:
    """The VNC password for the viewer. Pages opened in the agent's own browser have no
    session, so they cannot get it and the VNC port stays shut for them."""
    if not config.server_mode():
        raise HTTPException(404, "Not found.")
    if not _has_session(request):
        raise HTTPException(401, "Log in first.")
    return JSONResponse({"password": config.vnc_password()}, headers={"Cache-Control": "no-store"})


# --- the bridge -------------------------------------------------------------


@router.websocket("/browser/ws")
async def bridge(ws: WebSocket) -> None:
    global _current
    if not _allowed(ws):
        await ws.close(REFUSED)  # before accept: the handshake itself is rejected
        return

    replaced = asyncio.Event()
    if _current is not None:
        _current.set()
    _current = replaced
    try:
        await ws.accept(subprotocol=SUBPROTOCOL if SUBPROTOCOL in ws.scope.get("subprotocols", []) else None)
        if config.vnc_password_configured() and not config.vnc_password():
            # The setup is broken, so nothing says the VNC server is protected: stay shut.
            log.error("the VNC password file cannot be read; the browser view stays closed")
            await _close_ws(ws, UNREACHABLE, "The browser screen is not set up correctly.")
            return
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(*config.vnc_address(), limit=CHUNK), CONNECT_TIMEOUT
            )
        except (OSError, asyncio.TimeoutError):
            await _close_ws(ws, UNREACHABLE, "The browser screen is not running.")
            return
        code = NORMAL
        try:
            code = await _pump(ws, reader, writer, replaced)
        finally:
            await _close_tcp(writer)
        await _close_ws(ws, code)
    finally:
        if _current is replaced:
            _current = None


async def _pump(
    ws: WebSocket, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, replaced: asyncio.Event
) -> int:
    """Run until either side ends; returns the WebSocket close code. Leaves no task behind."""
    tasks = [
        asyncio.create_task(coro, name=f"browser-view-{name}")
        for name, coro in (
            ("replaced", _until_replaced(replaced)),
            ("session", _until_logged_out(ws)),
            ("to-vnc", _ws_to_tcp(ws, writer)),
            ("to-viewer", _tcp_to_ws(reader, ws)),
        )
    ]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in tasks:
            if task.done():
                # A pump that raised lost its connection; the traceback says nothing useful.
                return NORMAL if task.exception() else task.result()
        return NORMAL
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def _until_replaced(replaced: asyncio.Event) -> int:
    await replaced.wait()
    return REPLACED


async def _until_logged_out(ws: WebSocket) -> int:
    """Logging out (or expiry) must also end a view that is already open."""
    while _has_session(ws):
        await asyncio.sleep(SESSION_CHECK_SECONDS)
    return REFUSED


async def _ws_to_tcp(ws: WebSocket, writer: asyncio.StreamWriter) -> int:
    while True:
        message: Any = await ws.receive()
        if message["type"] == "websocket.disconnect":
            return NORMAL
        data = message.get("bytes")
        if data is None:
            return UNSUPPORTED
        if len(data) > MAX_FRAME:
            return TOO_BIG
        writer.write(data)
        await writer.drain()


async def _tcp_to_ws(reader: asyncio.StreamReader, ws: WebSocket) -> int:
    while data := await reader.read(CHUNK):
        await ws.send_bytes(data)  # waits while the viewer is slow, which stops the reads
    return NORMAL


async def _close_tcp(writer: asyncio.StreamWriter) -> None:
    try:
        writer.close()
        await asyncio.wait_for(writer.wait_closed(), CLOSE_TIMEOUT)
    except (OSError, asyncio.TimeoutError):
        pass
    finally:
        writer.transport.abort()  # unsent bytes to a stuck peer must not keep it open


async def _close_ws(ws: WebSocket, code: int, reason: str = "") -> None:
    try:
        await ws.close(code, reason)
    except (RuntimeError, OSError):
        pass  # the viewer is already gone
