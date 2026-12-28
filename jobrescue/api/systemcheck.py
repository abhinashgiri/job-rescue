from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException

from .. import selfcheck
from ..models import SystemCheckOptions, SystemCheckReport

router = APIRouter(prefix="/system-check")


@router.post("")
async def start_check(options: Optional[SystemCheckOptions] = None) -> SystemCheckReport:
    try:
        return await selfcheck.start(options or SystemCheckOptions())
    except selfcheck.Busy as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("")
async def latest_check() -> SystemCheckReport:
    return selfcheck.latest()
