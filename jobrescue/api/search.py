from __future__ import annotations

from fastapi import APIRouter, HTTPException

from .. import services
from ..models import SearchStatus

router = APIRouter(prefix="/search")


@router.post("/run")
async def run_search() -> SearchStatus:
    status = await services.start_search()
    if status is None:
        raise HTTPException(409, "A search is already running.")
    return status


@router.get("/status")
async def search_status() -> SearchStatus:
    return services.get_search_runner().status()
