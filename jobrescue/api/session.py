"""Server mode login: the session table, the password check and its rate limit.

One user, one password (`JOBRESCUE_PASSWORD`). Sessions live in memory, so a restart logs
everybody out. Nothing here logs, stores or echoes the password. See "Access rules" in
ARCHITECTURE.md.
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import logging
import math
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.requests import HTTPConnection

from .. import config
from .events import close_streams

log = logging.getLogger(__name__)

COOKIE_NAME = "jr_session"
SESSION_SECONDS = 7 * 24 * 3600
_MAX_LOGIN_BODY = 4096

Clock = Callable[[], float]


# --- sessions ---------------------------------------------------------------


class SessionStore:
    def __init__(self, clock: Clock = time.monotonic) -> None:
        self._clock = clock
        self._expiry: dict[str, float] = {}

    def create(self) -> str:
        now = self._clock()
        self._expiry = {t: until for t, until in self._expiry.items() if until > now}
        token = secrets.token_urlsafe(32)
        self._expiry[token] = now + SESSION_SECONDS
        return token

    def is_valid(self, token: str | None) -> bool:
        until = self._expiry.get(token) if token else None
        if token is None or until is None:
            return False
        now = self._clock()
        if until <= now:
            self._expiry.pop(token, None)
            return False
        self._expiry[token] = now + SESSION_SECONDS
        return True

    def destroy(self, token: str | None) -> None:
        if token:
            self._expiry.pop(token, None)

    def destroy_all(self) -> None:
        self._expiry.clear()


# --- rate limit -------------------------------------------------------------


@dataclass
class _Failures:
    count: int = 0
    last: float = 0.0
    locked_until: float = 0.0


class LoginLimiter:
    """After FREE failures every further one locks the login, for 30 s and then twice as
    long each time up to 15 minutes. Counted per client address and over all of them, so
    guessing from many addresses does not help."""

    FREE = 5
    FIRST_LOCK = 30.0
    LONGEST_LOCK = 15 * 60.0
    FORGET_AFTER = 3600.0
    MAX_ADDRESSES = 1000

    def __init__(self, clock: Clock = time.monotonic) -> None:
        self._clock = clock
        self._everyone = _Failures()
        self._by_address: dict[str, _Failures] = {}  # least recent failure first

    def retry_after(self, address: str) -> int:
        """Whole seconds until this address may try again; 0 when it may try now."""
        entries = [self._everyone, self._by_address.get(address)]
        left = max(e.locked_until for e in entries if e) - self._clock()
        return max(0, math.ceil(left))

    def failed(self, address: str) -> None:
        now = self._clock()
        cutoff = now - self.FORGET_AFTER
        self._by_address = {a: e for a, e in self._by_address.items() if e.last > cutoff}
        if self._everyone.last <= cutoff:
            self._everyone = _Failures()
        entry = self._by_address.pop(address, None) or _Failures()
        while len(self._by_address) >= self.MAX_ADDRESSES:
            del self._by_address[next(iter(self._by_address))]
        self._by_address[address] = entry
        for e in (entry, self._everyone):
            e.count += 1
            e.last = now
            if e.count >= self.FREE:
                doublings = min(e.count - self.FREE, 10)
                e.locked_until = now + min(self.FIRST_LOCK * 2**doublings, self.LONGEST_LOCK)

    def succeeded(self, address: str) -> None:
        self._by_address.pop(address, None)
        self._everyone = _Failures()


_sessions = SessionStore()
_limiter = LoginLimiter()


def create() -> str:
    return _sessions.create()


def is_valid(token: str | None) -> bool:
    """True for a live session; also extends it."""
    return _sessions.is_valid(token)


def destroy(token: str | None) -> None:
    _sessions.destroy(token)


def destroy_all() -> None:
    _sessions.destroy_all()


def check_password(candidate: str) -> bool:
    expected = config.server_password()
    if len(expected) < config.MIN_SERVER_PASSWORD_LENGTH:
        return False
    # surrogatepass: JSON may carry a lone surrogate, which must be a wrong password, not a crash.
    return hmac.compare_digest(candidate.encode("utf-8", "surrogatepass"), expected.encode("utf-8", "surrogatepass"))


# --- what the request says about itself -------------------------------------

_LOOPBACK_HOST = re.compile(r"(127\.0\.0\.1|localhost|\[::1\])(:\d{1,5})?", re.IGNORECASE)
_CARRIER_NAT = ipaddress.ip_network("100.64.0.0/10")  # hosting platforms use it internally


def is_loopback_host(host: str) -> bool:
    return bool(_LOOPBACK_HOST.fullmatch(host))


def _ip(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    text = text.strip()
    bracketed = re.fullmatch(r"\[([^\]]+)\](:\d+)?", text)
    if bracketed:
        text = bracketed[1]
    elif text.count(":") == 1:  # IPv4 with a port
        text = text.split(":")[0]
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return None
    return getattr(ip, "ipv4_mapped", None) or ip


def _connection(source: Mapping[str, Any] | HTTPConnection) -> HTTPConnection:
    return source if isinstance(source, HTTPConnection) else HTTPConnection(source)  # type: ignore[arg-type]


def peer_is_loopback(source: Mapping[str, Any] | HTTPConnection) -> bool:
    peer = _connection(source).client
    ip = _ip(peer.host) if peer else None
    return ip is not None and ip.is_loopback


def client_address(source: Mapping[str, Any] | HTTPConnection) -> str:
    """Who is asking, for the rate limit. X-Forwarded-For counts only when the TCP peer is
    on a private network (the hosting proxy), and then only its last hop, the one that
    proxy wrote itself; everything before it is whatever the client sent."""
    connection = _connection(source)
    peer = connection.client.host if connection.client else ""
    ip = _ip(peer)
    if ip is None:
        return peer or "unknown"
    if ip.is_loopback or ip.is_private or (ip.version == 4 and ip in _CARRIER_NAT):
        forwarded = connection.headers.getlist("x-forwarded-for")
        hop = _ip(forwarded[-1].split(",")[-1]) if forwarded else None
        if hop is not None:
            return str(hop)
    return str(ip)


def is_https(source: Mapping[str, Any] | HTTPConnection) -> bool:
    connection = _connection(source)
    proto = connection.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return proto == "https" or connection.scope.get("scheme") in ("https", "wss")


# --- routes -----------------------------------------------------------------

router = APIRouter()


def _cookie_flags(request: Request) -> dict[str, Any]:
    secure = is_https(request) or not is_loopback_host(request.headers.get("host", ""))
    return {"path": "/", "httponly": True, "samesite": "strict", "secure": secure}


def _set_cookie(request: Request, response: Response, token: str) -> None:
    response.set_cookie(COOKIE_NAME, token, max_age=SESSION_SECONDS, **_cookie_flags(request))


def _require_server_mode() -> None:
    if not config.server_mode():
        raise HTTPException(404, "Not found.")


async def _read_password(request: Request) -> str:
    """Parsed by hand: anyone can call this, so the body is capped, and a rejected one must
    never be quoted back or logged by a validation error."""
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > _MAX_LOGIN_BODY:
            raise HTTPException(413, "Request too large.")
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        data = None
    password = data.get("password") if isinstance(data, dict) else None
    if not isinstance(password, str):
        raise HTTPException(422, "Enter the password.")
    return password


@router.post("/login")
async def login(request: Request, response: Response) -> dict[str, bool]:
    _require_server_mode()
    password = await _read_password(request)
    # No await from here on: parallel attempts must not slip past the limit together.
    address = client_address(request)
    wait = _limiter.retry_after(address)
    if wait:
        raise HTTPException(
            429, f"Too many wrong passwords. Try again in {wait} seconds.", headers={"Retry-After": str(wait)}
        )
    if not check_password(password):
        _limiter.failed(address)
        log.warning("failed login from %s", address)
        raise HTTPException(401, "Wrong password.")
    _limiter.succeeded(address)
    destroy(request.cookies.get(COOKIE_NAME))
    _set_cookie(request, response, create())
    return {"authenticated": True}


@router.post("/logout")
async def logout(request: Request, response: Response) -> dict[str, bool]:
    _require_server_mode()
    destroy(request.cookies.get(COOKIE_NAME))
    close_streams()  # an open event stream was let in by a session; the others reconnect
    response.delete_cookie(COOKIE_NAME, **_cookie_flags(request))
    return {"authenticated": False}


@router.get("/session")
async def session_state(request: Request, response: Response) -> dict[str, bool]:
    server = config.server_mode()
    token = request.cookies.get(COOKIE_NAME)
    authenticated = not server or is_valid(token)
    if server and authenticated and token:
        _set_cookie(request, response, token)  # the browser's copy has to slide too
    return {"server_mode": server, "authenticated": authenticated}
