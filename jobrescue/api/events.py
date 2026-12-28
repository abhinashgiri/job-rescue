from __future__ import annotations

import json
from typing import Any, AsyncIterator

from fastapi import APIRouter
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse

from ..events import Subscription, publish

router = APIRouter()

_CLOSE = "__close__"


def frame(topic: str, payload: Any) -> str:
    return f"event: {topic}\ndata: {json.dumps(jsonable_encoder(payload), ensure_ascii=False)}\n\n"


async def event_stream(ping_seconds: float = 20.0) -> AsyncIterator[str]:
    with Subscription() as subscription:
        yield frame("ping", {})  # tells the client it is subscribed, and flushes the headers
        async for topic, payload in subscription.stream(ping_seconds):
            if topic == _CLOSE:
                return
            yield frame(topic, payload)


def close_streams() -> None:
    """End every open stream, so an open UI tab does not hold up shutdown."""
    publish(_CLOSE, None)


@router.get("/events")
async def events() -> StreamingResponse:
    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-store", "X-Accel-Buffering": "no"},
    )
