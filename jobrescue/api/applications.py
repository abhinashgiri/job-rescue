from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Awaitable, Literal, Optional

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from .. import db, repo, services, tracker
from ..models import ACTIVE_STATUSES, Application, ApplicationStatus, Stage, WAITING_STATUSES
from .deps import refusal, require_application, require_job

router = APIRouter(prefix="/applications")


class AnswerIn(BaseModel):
    answer: str
    remember: bool = False


class TrackingIn(BaseModel):
    """Only the fields that were sent change."""

    stage: Stage = ""
    notes: str = Field(default="", max_length=20_000)
    next_step: str = Field(default="", max_length=500)
    follow_up_on: str = ""


class ManualIn(BaseModel):
    job_id: int
    applied_on: Optional[str] = None
    notes: str = Field(default="", max_length=20_000)


_STAGE_NAMES = {
    "applied": "Applied", "heard_back": "Heard back", "interview": "Interview", "offer": "Offer",
    "rejected": "Rejected", "withdrawn": "Withdrawn",
}  # fmt: skip


def _require_status(application_id: int, allowed: tuple[str, ...], detail: str) -> None:
    if require_application(application_id).status not in allowed:
        raise HTTPException(409, detail)


async def _delegate(application_id: int, call: Awaitable[Any]) -> Application:
    """Await a manager call; a refusal from it means the application moved on meanwhile."""
    try:
        await call
    except (ValueError, LookupError) as exc:
        raise refusal(exc, 409, "This application is no longer running.") from exc
    return require_application(application_id)


@router.get("")
def list_applications(
    stage: Stage = "", status: ApplicationStatus | Literal[""] = "", q: str = ""
) -> list[Application]:
    return repo.list_applications(stage=stage, status=status, q=q)


@router.get("/export.csv")
def export_csv() -> Response:
    # The byte order mark makes Excel read the file as UTF-8.
    return Response(
        tracker.export_csv().encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="job-rescue-applications.csv"'},
    )


@router.post("/manual")
def record_manual(body: ManualIn) -> Application:
    job = require_job(body.job_id)
    applied_on = None
    if body.applied_on:
        try:
            applied_on = tracker.parse_date(body.applied_on)
        except ValueError as exc:
            raise HTTPException(422, "Give the date you applied as YYYY-MM-DD.") from exc
        # One day of slack: the browser can be in a time zone ahead of the server's.
        if applied_on > datetime.now().date() + timedelta(days=1):
            raise HTTPException(422, "The date you applied cannot be in the future.")
    latest = tracker.find_duplicate(job, include_active=True)
    if latest is not None and latest.job_id == job.id:
        raise HTTPException(409, "There is already a submitted or running application for this job.")
    return tracker.record_manual(job, applied_on, body.notes.strip())


@router.get("/{application_id}")
def get_application(application_id: int) -> Application:
    return require_application(application_id)


@router.put("/{application_id}/tracking")
def set_tracking(application_id: int, body: TrackingIn) -> Application:
    current = require_application(application_id)
    changes: dict[str, Any] = {name: getattr(body, name).strip() for name in body.model_fields_set}
    if follow_up := changes.get("follow_up_on"):
        try:
            tracker.parse_date(follow_up)
        except ValueError as exc:
            raise HTTPException(422, "Give the follow-up date as YYYY-MM-DD.") from exc
    new_stage = changes.pop("stage", current.stage)
    if new_stage != current.stage:
        if current.status != "submitted":
            raise HTTPException(409, "This application was not submitted, so it has no stage yet.")
        if not new_stage:
            raise HTTPException(422, "A submitted application needs a stage.")
        changes |= {"stage": new_stage, "stage_updated_at": db.now()}
    if changes:
        repo.update_application(application_id, **changes)
    if new_stage != current.stage:
        repo.add_event(application_id, "note", f"You set the stage to {_STAGE_NAMES[new_stage]}.")
    return require_application(application_id)


@router.post("/{application_id}/answer")
async def answer(application_id: int, body: AnswerIn) -> Application:
    _require_status(application_id, ("needs_answer",), "This application is not waiting for an answer.")
    manager = services.get_apply_manager()
    return await _delegate(application_id, manager.answer(application_id, body.answer, remember=body.remember))


@router.post("/{application_id}/resume")
async def resume(application_id: int) -> Application:
    _require_status(application_id, ("needs_action",), "This application is not waiting for you in the browser.")
    return await _delegate(application_id, services.get_apply_manager().resume(application_id))


@router.post("/{application_id}/submit")
async def submit(application_id: int) -> Application:
    _require_status(application_id, ("ready_to_submit",), "This application is not ready to submit.")
    return await _delegate(application_id, services.get_apply_manager().approve_submit(application_id))


@router.post("/{application_id}/focus")
async def focus(application_id: int) -> Application:
    """Bring this application's browser tab to the front, for the user to work in."""
    _require_status(application_id, WAITING_STATUSES, "This application is not waiting for you.")
    return await _delegate(application_id, services.get_apply_manager().focus(application_id))


@router.post("/{application_id}/cancel")
async def cancel(application_id: int) -> Application:
    _require_status(application_id, ACTIVE_STATUSES, "This application has already ended.")
    return await _delegate(application_id, services.get_apply_manager().cancel(application_id))
