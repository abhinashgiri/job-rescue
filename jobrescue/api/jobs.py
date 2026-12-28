from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal, Optional

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import config, db, repo, services
from ..models import ACTIVE_STATUSES, Application, ApplyMode, Job, Track, UserState
from .deps import refusal, require_application, require_job

router = APIRouter(prefix="/jobs")

View = Literal["matches", "filtered", "saved", "hidden", "applied", "all"]

_SCORE = "json_extract(j.fit, '$.score')"
_VIEWS: dict[str, str] = {
    "matches": "j.passed_filters = 1 AND j.user_state != 'hidden' AND j.closed_at = ''",
    "filtered": "j.passed_filters = 0",
    "saved": "j.user_state = 'saved'",
    "hidden": "j.user_state = 'hidden'",
    "applied": "EXISTS (SELECT 1 FROM applications x WHERE x.job_id = j.id)",
    "all": "1 = 1",
}
_MAX_LIMIT = 500

# Jobs whose application is being created; closes the gap between the check and the insert.
_starting: set[int] = set()


class JobList(BaseModel):
    items: list[Job]
    total: int


class StateIn(BaseModel):
    user_state: UserState


class TrackChoiceIn(BaseModel):
    track_id: Optional[int]  # required: null means "match automatically again"


class AddUrlIn(BaseModel):
    url: str
    track_id: Optional[int] = None


class ApplyIn(BaseModel):
    track_id: Optional[int] = None
    mode: Optional[ApplyMode] = None


@router.get("")
def list_jobs(
    view: View = "matches",
    track_id: Optional[int] = None,
    q: str = "",
    min_score: int = 0,
    limit: int = 100,
    offset: int = 0,
) -> JobList:
    where, params = [_VIEWS[view]], []  # type: list[str], list[Any]
    if view == "matches" and (floor := config.get_filters().min_fit_score) > 0:
        where.append(f"(j.fit IS NULL OR {_SCORE} >= ?)")
        params.append(floor)
    if track_id is not None:
        where.append("j.track_id = ?")
        params.append(track_id)
    if q.strip():
        pattern = "%" + re.sub(r"([\\%_])", r"\\\1", q.strip()) + "%"
        where.append(r"(j.title LIKE ? ESCAPE '\' OR j.company LIKE ? ESCAPE '\' OR j.location LIKE ? ESCAPE '\')")
        params += [pattern] * 3
    if min_score > 0:
        where.append(f"{_SCORE} >= ?")
        params.append(min_score)
    clause = " WHERE " + " AND ".join(where)
    order = f" ORDER BY {_SCORE} IS NULL, {_SCORE} DESC, j.first_seen_at DESC, j.id DESC LIMIT ? OFFSET ?"
    page = (max(1, min(limit, _MAX_LIMIT)), max(0, offset))
    with db.session() as conn:
        total = conn.execute("SELECT COUNT(*) FROM jobs j" + clause, params).fetchone()[0]
        rows = conn.execute(repo.JOB_SELECT + clause + order, (*params, *page)).fetchall()
    return JobList(items=[repo.row_to_job(r, with_description=False) for r in rows], total=total)


@router.post("/add-url")
async def add_job_url(body: AddUrlIn) -> Job:
    url = body.url.strip()
    if not re.match(r"https?://[^\s/]", url, re.IGNORECASE):
        raise HTTPException(422, "Paste the full link to the job posting, starting with https://.")
    if body.track_id is not None and repo.get_track(body.track_id) is None:
        raise HTTPException(422, "That role does not exist.")
    try:
        return await services.get_search_runner().add_job_url(url, body.track_id)
    except (ValueError, LookupError) as exc:
        raise refusal(exc, 422, "Could not read a job posting from that link.") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(502, "Could not open that job posting. Check the link and try again.") from exc


@router.get("/{job_id}")
def get_job(job_id: int) -> Job:
    return require_job(job_id)


@router.post("/{job_id}/state")
def set_state(job_id: int, body: StateIn) -> Job:
    with db.session() as conn:
        conn.execute("UPDATE jobs SET user_state = ? WHERE id = ?", (body.user_state, job_id))
    return require_job(job_id)


@router.put("/{job_id}/track")
def set_track(job_id: int, body: TrackChoiceIn) -> Job:
    require_job(job_id)
    if body.track_id is not None and repo.get_track(body.track_id) is None:
        raise HTTPException(422, "That role does not exist.")
    from ..search import set_job_track

    try:
        set_job_track(job_id, body.track_id)
    except ValueError as exc:
        raise refusal(exc, 409, "Could not change the role of this job.") from exc
    return require_job(job_id)


@router.post("/{job_id}/score")
async def score_job(job_id: int) -> Job:
    require_job(job_id)
    try:
        await services.get_search_runner().score_job(job_id)
    except (ValueError, LookupError) as exc:
        raise refusal(exc, 422, "This job cannot be scored yet.") from exc
    return require_job(job_id)


@router.post("/{job_id}/apply")
async def apply(job_id: int, body: Optional[ApplyIn] = None) -> Application:
    body = body or ApplyIn()
    job = require_job(job_id)
    if job_id in _starting or _has_active_application(job_id):
        raise HTTPException(409, "An application for this job is already in progress.")
    track = _resume_track(body.track_id if body.track_id is not None else job.track_id)
    if not config.has_api_key():
        raise HTTPException(400, "Add your Claude API key under Settings before applying.")
    manager = services.get_apply_manager()
    _starting.add(job_id)
    try:
        application_id = await manager.start(job_id, track_id=track.id, mode=body.mode)
    except (ValueError, LookupError) as exc:
        raise refusal(exc, 422, "Could not start this application.") from exc
    finally:
        _starting.discard(job_id)
    return require_application(application_id)


def _has_active_application(job_id: int) -> bool:
    marks = ",".join("?" * len(ACTIVE_STATUSES))
    with db.session() as conn:
        row = conn.execute(
            f"SELECT 1 FROM applications WHERE job_id = ? AND status IN ({marks})", (job_id, *ACTIVE_STATUSES)
        ).fetchone()
    return row is not None


def _resume_track(track_id: Optional[int]) -> Track:
    track = repo.get_track(track_id)
    if track is None:
        raise HTTPException(422, "Choose a role with a resume for this job first.")
    if not track.has_resume or not Path(track.resume_path).is_file():
        raise HTTPException(422, f"Upload a resume to the role “{track.name}” first.")
    return track
