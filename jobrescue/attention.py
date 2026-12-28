"""One push when applications start waiting for the user, never one for each of them.

The message holds a count and the first job's title and company: no question, no form
content. A reply within GRACE_SECONDS means the user is at the screen, and nothing is sent.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

from . import config, notify, repo

log = logging.getLogger(__name__)

GRACE_SECONDS = 30.0
MIN_GAP_SECONDS = 20 * 60.0

_fresh: set[int] = set()  # started to wait since the last push
_task: Optional[asyncio.Task[None]] = None
_last_push: Optional[float] = None


def waiting_started(application_id: int) -> None:
    """Called when an application begins to wait. Cheap, and never raises."""
    global _task
    _fresh.add(application_id)
    if _task is None or _task.done():
        _task = asyncio.create_task(_push_later(), name="needs-you-push")


def stop() -> None:
    global _task, _last_push
    if _task is not None and not _task.done() and not _task.get_loop().is_closed():
        _task.cancel()
    _task = _last_push = None
    _fresh.clear()


async def _push_later() -> None:
    global _last_push
    while _fresh:  # more can start to wait while a push is on its way
        wait = GRACE_SECONDS
        if _last_push is not None:
            wait = max(wait, _last_push + MIN_GAP_SECONDS - time.monotonic())
        await asyncio.sleep(wait)
        try:
            if await push():
                _last_push = time.monotonic()
        except Exception as exc:  # noqa: BLE001 - an alert must never disturb an application
            log.warning("push alert failed: %s", type(exc).__name__)


async def push() -> bool:
    """Send the alert if someone new is still waiting; True when it was delivered."""
    fresh = set(_fresh)
    _fresh.clear()
    waiting = repo.list_waiting()
    if not fresh & {app.id for app in waiting}:
        return False
    if not config.get_settings().notify_needs_you or not notify.configured():
        return False
    first = next((app.job for app in waiting if app.job), None)
    title = "1 application needs you" if len(waiting) == 1 else f"{len(waiting)} applications need you"
    body = f"{first.title[:90]} at {first.company[:60]}" if first else "Open Job Rescue to see it."
    if len(waiting) > 1:
        body += f", and {len(waiting) - 1} more"
    hosts = config.public_hosts() if config.server_mode() else []
    return bool(await notify.send(title, body, f"https://{hosts[0]}/#/inbox" if hosts else None))
