from __future__ import annotations

from typing import Any, Awaitable

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import repo, services
from ..models import ACTIVE_STATUSES, Application
from .deps import refusal, require_application

router = APIRouter(prefix="/applications")


class AnswerIn(BaseModel):
    answer: str
    remember: bool = False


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
def list_applications() -> list[Application]:
    return repo.list_applications()


@router.get("/{application_id}")
def get_application(application_id: int) -> Application:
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


@router.post("/{application_id}/cancel")
async def cancel(application_id: int) -> Application:
    _require_status(application_id, ACTIVE_STATUSES, "This application has already ended.")
    return await _delegate(application_id, services.get_apply_manager().cancel(application_id))
