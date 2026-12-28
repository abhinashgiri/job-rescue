"""Push alerts to the user's own phone: ntfy and Telegram.

Values come from the environment (NTFY_TOPIC, NTFY_SERVER, NTFY_TOKEN, TELEGRAM_BOT_TOKEN,
TELEGRAM_CHAT_ID) or, when not set there, from the secret store. Anyone who knows an ntfy
topic can read it, and Telegram's address holds the bot token, so neither is ever logged:
httpx's own request log is silenced for these calls and errors are reported by type only.
"""

from __future__ import annotations

import contextvars
import logging
import os
from typing import Optional
from urllib.parse import quote

import httpx

from . import config

log = logging.getLogger(__name__)
DEFAULT_SERVER = "https://ntfy.sh"
MAX_BODY = 3500  # both services cut or refuse much longer messages

_sending: contextvars.ContextVar[bool] = contextvars.ContextVar("jobrescue_notify_sending", default=False)


def _quiet(record: logging.LogRecord) -> bool:
    return not _sending.get()


for _name in ("httpx", "httpcore.connection", "httpcore.http11", "httpcore.http2", "httpcore.proxy"):
    logging.getLogger(_name).addFilter(_quiet)


def _value(name: str) -> str:
    return (os.environ.get(name.upper()) or config.get_secret(name) or "").strip()


def configured() -> list[str]:
    """The channels that have all they need."""
    channels = []
    if _value("ntfy_topic"):
        channels.append("ntfy")
    if _value("telegram_bot_token") and _value("telegram_chat_id"):
        channels.append("telegram")
    return channels


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=20)


def _safe_link(url: Optional[str]) -> str:
    url = (url or "").strip()
    return url if url.startswith(("http://", "https://")) and url.isascii() and url.isprintable() and " " not in url else ""


async def _ntfy(http: httpx.AsyncClient, title: str, body: str, link: str) -> httpx.Response:
    server = (os.environ.get("NTFY_SERVER") or DEFAULT_SERVER).rstrip("/")
    headers = {
        "Title": " ".join(title.encode("ascii", "ignore").decode().split()),
        "Tags": "briefcase",
        "Content-Type": "text/plain; charset=utf-8",
    }
    if link:
        headers["Click"] = link
        if not set(link) & set(",;"):  # those separate the parts of an action
            headers["Actions"] = f"view, Open, {link}"
    if token := _value("ntfy_token"):
        headers["Authorization"] = f"Bearer {token}"
    return await http.post(f"{server}/{quote(_value('ntfy_topic'), safe='')}", content=body.encode(), headers=headers)


async def _telegram(http: httpx.AsyncClient, title: str, body: str, link: str) -> httpx.Response:
    data = {
        "chat_id": _value("telegram_chat_id"),
        "text": f"{title}\n{body}" + (f"\n{link}" if link else ""),
        "disable_web_page_preview": "true",
    }
    return await http.post(f"https://api.telegram.org/bot{quote(_value('telegram_bot_token'), safe=':')}/sendMessage", data=data)


async def send(title: str, body: str, click_url: Optional[str] = None) -> list[str]:
    """Send one push on every configured channel; returns the channels that delivered it."""
    delivered: list[str] = []
    link, body = _safe_link(click_url), body[:MAX_BODY]
    channels = configured()
    if not channels:
        return delivered
    mark = _sending.set(True)
    try:
        async with _client() as http:
            for channel in channels:
                try:
                    response = await (_ntfy if channel == "ntfy" else _telegram)(http, title, body, link)
                    problem = "" if response.is_success else f"HTTP {response.status_code}"
                except Exception as exc:  # its text can hold the address, and so the topic or the token
                    problem = type(exc).__name__
                if problem:
                    log.warning("push alert through %s failed: %s", channel, problem)
                else:
                    delivered.append(channel)
    finally:
        _sending.reset(mark)
    return delivered
