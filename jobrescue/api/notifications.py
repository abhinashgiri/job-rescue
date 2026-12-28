"""Push alerts: where they go (kept in the secret store, never returned) and a test."""

from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import config, notify

log = logging.getLogger(__name__)
router = APIRouter(prefix="/notifications")

SECRETS = ("ntfy_topic", "ntfy_token", "telegram_bot_token", "telegram_chat_id")
_NAMES = {"telegram": "Telegram"}


class NotificationsIn(BaseModel):
    """An empty string removes a value; a field that is not sent stays as it is."""

    ntfy_topic: Optional[str] = None
    ntfy_token: Optional[str] = None
    telegram_bot_token: Optional[str] = None
    telegram_chat_id: Optional[str] = None


class NotificationsOut(BaseModel):
    configured: list[str]  # channels that have all they need, from here or the environment
    saved: list[str]  # names of the stored values, never the values
    notify_new_matches: bool


def _state() -> NotificationsOut:
    saved = [name for name in SECRETS if config.get_secret(name)]
    return NotificationsOut(
        configured=notify.configured(), saved=saved, notify_new_matches=config.get_settings().notify_new_matches
    )


@router.get("")
def get_notifications() -> NotificationsOut:
    return _state()


@router.put("")
def put_notifications(body: NotificationsIn) -> NotificationsOut:
    values = {name: value.strip() for name in SECRETS if (value := getattr(body, name)) is not None}
    for name, value in values.items():
        if value and (not value.isascii() or not value.isprintable() or " " in value or len(value) > 500):
            raise HTTPException(422, f"That does not look like a valid {name.replace('_', ' ')}.")
    for name, value in values.items():
        if value:
            config.set_secret(name, value)
        else:
            config.delete_secret(name)
    return _state()


@router.post("/test")
async def test_notifications() -> dict[str, Any]:
    channels = notify.configured()
    if not channels:
        raise HTTPException(409, "Set up ntfy or Telegram first.")
    try:
        delivered = await notify.send("Job Rescue test", "Push alerts from Job Rescue work.", click_url=None)
    except Exception as exc:  # noqa: BLE001 - its text could hold a token (Telegram puts it in the URL)
        log.warning("test push failed: %s", type(exc).__name__)
        delivered = []
    failed = [_NAMES.get(c, c) for c in channels if c not in delivered]
    if failed:
        also = " The other one arrived." if delivered else ""
        raise HTTPException(502, f"The test alert could not be sent through {' or '.join(failed)}. Check the values you saved.{also}")
    return {"ok": True, "delivered": delivered}
