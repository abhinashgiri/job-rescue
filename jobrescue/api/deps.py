"""Small helpers shared by the routers."""

from __future__ import annotations

import asyncio
import logging

from fastapi import HTTPException

from .. import repo, services, tracker
from ..models import Application, Job, Track

log = logging.getLogger(__name__)


def require_track(track_id: int) -> Track:
    track = repo.get_track(track_id)
    if track is None:
        raise HTTPException(404, "Role not found.")
    return track


def require_job(job_id: int) -> Job:
    job = repo.get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found.")
    found = tracker.find_duplicate(job)
    if found is not None:
        job.duplicate_warning = tracker.duplicate_message(job, found)
    return job


def require_application(application_id: int) -> Application:
    application = repo.get_application(application_id, with_events=True)
    if application is None:
        raise HTTPException(404, "Application not found.")
    return application


def clean_words(words: list[str]) -> list[str]:
    """Trim and drop blanks: an empty keyword would match every title."""
    return [w for w in (" ".join(word.split()) for word in words) if w]


def refusal(exc: Exception, status: int, default: str) -> HTTPException:
    """Turn a worker's ValueError/LookupError into an HTTP error. ApplyError names its own
    status in `status_code`; str(KeyError) is only the key, so it gets the default text."""
    detail = default if isinstance(exc, KeyError) or not str(exc) else str(exc)
    return HTTPException(getattr(exc, "status_code", status), detail)


async def rematch() -> None:
    """Re-run track assignment and filters. The user's edit is already saved, so a failure
    here is logged, not returned. Runs in a thread because it reads every stored job."""
    try:
        from ..search import rematch_all

        await services.maybe_await(await asyncio.to_thread(rematch_all))
    except ImportError:
        log.info("search module not available; skipped rematch")
    except Exception:
        log.exception("rematch failed")


async def seed() -> None:
    try:
        from ..search import ensure_seeded

        await services.maybe_await(ensure_seeded())
    except ImportError:
        log.info("search module not available; skipped seeding")
    except Exception:
        log.exception("seeding failed")
