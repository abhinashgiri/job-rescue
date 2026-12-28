"""Process-wide singletons for the search runner and the apply manager.

Imports are lazy so the app still boots when one of those modules cannot be loaded
(for example Playwright is missing); the API layer turns `ServiceUnavailable` into a 503.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from typing import TYPE_CHECKING, Any, Optional

from . import autopilot, events

if TYPE_CHECKING:
    from .apply.manager import ApplyManager
    from .models import SearchStatus
    from .search import SearchRunner

log = logging.getLogger(__name__)


class ServiceUnavailable(RuntimeError):
    """A part of the app could not be loaded. The message is safe to show."""


_search_runner: Any = None
_apply_manager: Any = None
_search_task: Optional[asyncio.Task[None]] = None
next_search_at: str = ""  # when the scheduled search is due, "" when none is; kept by app.periodic_search


def get_search_runner() -> "SearchRunner":
    global _search_runner
    if _search_runner is None:
        try:
            from .search import SearchRunner

            _search_runner = SearchRunner()
        except Exception as exc:
            log.exception("could not load the search module")
            raise ServiceUnavailable("Job search is not available: its module could not be loaded.") from exc
    return _search_runner


def get_apply_manager() -> "ApplyManager":
    global _apply_manager
    if _apply_manager is None:
        try:
            from .apply.manager import ApplyManager

            _apply_manager = ApplyManager()
        except Exception as exc:
            log.exception("could not load the apply module")
            raise ServiceUnavailable("The apply agent is not available: its module could not be loaded.") from exc
    return _apply_manager


def set_search_runner(runner: Any) -> None:
    """Replace the singleton (tests pass a stub, or None to reset)."""
    global _search_runner, _search_task
    _search_runner = runner
    _search_task = None


def set_apply_manager(manager: Any) -> None:
    global _apply_manager
    _apply_manager = manager


async def maybe_await(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


# --- search -------------------------------------------------------------------


def search_running() -> bool:
    task_active = _search_task is not None and not _search_task.done()
    return task_active or get_search_runner().status().running


async def _run_search(runner: "SearchRunner") -> None:
    try:
        await runner.run()
        await autopilot.after_search()
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("search failed")
        events.publish("search", {**runner.status().model_dump(), "running": False, "phase": "error"})


async def start_search() -> Optional["SearchStatus"]:
    """Start a sweep in the background; None when one is already running."""
    global _search_task
    runner = get_search_runner()
    if search_running():
        return None
    task = _search_task = asyncio.create_task(_run_search(runner), name="job-search")
    await asyncio.sleep(0)  # let run() reach its first await so status() is current
    status = runner.status()
    if not task.done() and not status.running:
        status = status.model_copy(update={"running": True})
    return status


async def shutdown() -> None:
    """Stop background work. Only touches services that were actually created."""
    global _search_task
    task = _search_task
    if task is not None and not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    set_search_runner(None)
    manager = _apply_manager
    set_apply_manager(None)
    if manager is not None:
        try:
            await manager.shutdown()
        except Exception:
            log.exception("apply manager did not shut down cleanly")
