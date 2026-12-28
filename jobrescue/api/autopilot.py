"""Autopilot, the inbox of applications that wait for the user, and the pre-flight list."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import autopilot, repo
from ..models import Application

router = APIRouter()


@router.get("/inbox")
def inbox() -> list[Application]:
    """Every application that waits for the user, the longest wait first."""
    return repo.list_waiting()


@router.get("/autopilot")
def get_autopilot() -> autopilot.AutopilotStatus:
    return autopilot.status()


@router.post("/autopilot/run-now")
async def run_now() -> autopilot.AutopilotStatus:
    try:
        return await autopilot.run_now()
    except autopilot.CannotRun as exc:
        raise HTTPException(409, str(exc)) from exc


class PreflightIn(BaseModel):
    value: Optional[str] = Field(default=None, max_length=2_000)  # null: ask me each time


@router.get("/preflight")
def get_preflight() -> list[autopilot.PreflightItem]:
    return autopilot.preflight()


@router.post("/preflight/{key}")
def answer_preflight(key: str, body: PreflightIn) -> list[autopilot.PreflightItem]:
    try:
        return autopilot.answer_preflight(key, body.value)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
