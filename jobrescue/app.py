"""FastAPI app factory: routers, guard middleware, static UI, background search."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import AsyncIterator

from fastapi import FastAPI

from . import autopilot, config, db, logsetup, repo, selfcheck, services
from .api import build_router, errors, files
from .api.deps import seed
from .api.security import SecurityMiddleware
from .models import ACTIVE_STATUSES

log = logging.getLogger(__name__)

_TICK_SECONDS = 30.0


def _active_applications() -> list[sqlite3.Row]:
    marks = ",".join("?" * len(ACTIVE_STATUSES))
    with db.session() as conn:
        return conn.execute(
            f"SELECT id, status FROM applications WHERE status IN ({marks})", ACTIVE_STATUSES
        ).fetchall()


def close_interrupted_applications() -> None:
    """Applications live in this process, so any still marked active at startup were cut
    off by the last shutdown. Left active, they would block applying to that job again."""
    if not _active_applications():
        return
    try:
        # The manager does this itself when created, and can tell better whether a submit
        # had already gone out. What follows covers a manager that cannot load.
        services.get_apply_manager()
    except services.ServiceUnavailable:
        pass
    for row in _active_applications():
        message = "Job Rescue was closed before this application finished."
        if row["status"] == "submitting":
            message += " It was being submitted, so check your email for a confirmation before you apply again."
        repo.update_application(row["id"], status="failed", error=message, pending=None, finished_at=db.now())
        repo.add_event(row["id"], "error", message)


async def periodic_search(tick_seconds: float = _TICK_SECONDS) -> None:
    """Sweep every `search_interval_minutes`. The setting is read on each tick, so a change
    applies without a restart; 0 means only when the user presses Search, unless autopilot
    is on, which has an interval of its own then."""
    last = time.monotonic()
    while True:
        await asyncio.sleep(tick_seconds)
        try:
            minutes = autopilot.interval_minutes(config.get_settings())
            now = time.monotonic()
            if minutes > 0 and now - last >= minutes * 60:
                last = now
                await services.start_search()
            due = datetime.now(timezone.utc) + timedelta(seconds=last + minutes * 60 - now)
            services.next_search_at = due.strftime("%Y-%m-%dT%H:%M:%SZ") if minutes > 0 else ""
        except Exception:
            log.exception("scheduled search could not start")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    close_interrupted_applications()
    await seed()
    tasks = [asyncio.create_task(periodic_search(), name="periodic-search")]
    if config.server_mode():
        tasks.append(asyncio.create_task(logsetup.follow_searches(), name="search-summaries"))
    if selfcheck.startup_check_wanted():
        tasks.append(asyncio.create_task(selfcheck.startup_check(), name="startup-check"))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await selfcheck.shutdown()
        await services.shutdown()


def _mount_demo(app: FastAPI) -> None:
    try:
        from .demo.router import router

        app.include_router(router, prefix="" if router.prefix.startswith("/demo") else "/demo")
    except Exception:
        log.warning("practice job board not available", exc_info=True)


def _mount_browser_view(app: FastAPI) -> None:
    try:
        from .browserview import router

        app.include_router(router)
    except Exception:
        log.warning("browser view not available", exc_info=True)


def create_app() -> FastAPI:
    # The interactive docs load scripts from a CDN, so they stay off.
    app = FastAPI(
        title=config.APP_NAME, version=config.VERSION, lifespan=lifespan,
        docs_url=None, redoc_url=None, openapi_url=None,
    )  # fmt: skip
    app.add_middleware(SecurityMiddleware)
    errors.install(app)
    app.include_router(build_router())
    _mount_demo(app)
    _mount_browser_view(app)
    app.include_router(files.router)  # last: it ends in a catch-all
    return app
