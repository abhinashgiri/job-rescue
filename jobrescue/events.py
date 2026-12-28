"""Tiny in-process pub/sub feeding the `/api/events` SSE stream.

FOUNDATION file: see ARCHITECTURE.md before changing.

Publishers call `publish(topic, payload)` from the event loop (or from a thread via
`publish_threadsafe`). Each SSE connection holds a `Subscription`.
"""

from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator

_subscribers: set["Subscription"] = set()
_loop: asyncio.AbstractEventLoop | None = None


class Subscription:
    def __init__(self, maxsize: int = 500) -> None:
        self.queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue(maxsize=maxsize)

    def __enter__(self) -> "Subscription":
        global _loop
        try:
            _loop = asyncio.get_running_loop()
        except RuntimeError:
            pass
        _subscribers.add(self)
        return self

    def __exit__(self, *exc: object) -> None:
        _subscribers.discard(self)

    async def stream(self, ping_seconds: float = 20.0) -> AsyncIterator[tuple[str, Any]]:
        """Yield (topic, payload); yields ("ping", {}) when idle so proxies keep the stream."""
        while True:
            try:
                yield await asyncio.wait_for(self.queue.get(), timeout=ping_seconds)
            except asyncio.TimeoutError:
                yield ("ping", {})


def publish(topic: str, payload: Any) -> None:
    """Fan a message out to every open SSE stream. Never blocks; drops when a reader is stuck."""
    for sub in list(_subscribers):
        try:
            sub.queue.put_nowait((topic, payload))
        except asyncio.QueueFull:
            pass


def publish_threadsafe(topic: str, payload: Any) -> None:
    if _loop is not None and _loop.is_running():
        _loop.call_soon_threadsafe(publish, topic, payload)
    else:
        publish(topic, payload)
