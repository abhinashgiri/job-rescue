from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException
from pydantic import BaseModel, ValidationError

from .. import config, llm
from ..models import Settings
from .deps import seed
from .errors import describe_errors

router = APIRouter(prefix="/settings")


class ApiKeyIn(BaseModel):
    api_key: str


@router.get("")
def get_settings() -> Settings:
    return config.get_settings()


@router.put("")
async def put_settings(patch: dict[str, Any] = Body(...)) -> Settings:
    current = config.get_settings()
    merged = {**current.model_dump(), **patch, "api_key_set": False}
    try:
        updated = Settings.model_validate(merged)
    except ValidationError as exc:
        raise HTTPException(422, describe_errors(exc.errors())) from exc
    saved = config.save_settings(updated)
    if saved.include_demo_board != current.include_demo_board:
        await seed()
    return saved


@router.put("/api-key")
def put_api_key(body: ApiKeyIn) -> dict[str, bool]:
    key = body.api_key.strip()
    if not key:
        raise HTTPException(422, "Paste an API key first.")
    if not key.isascii() or not key.isprintable() or " " in key:
        raise HTTPException(422, "That does not look like an API key.")
    config.set_secret(config.API_KEY_SECRET, key)
    return {"api_key_set": True}


@router.delete("/api-key")
def delete_api_key() -> dict[str, bool]:
    config.delete_secret(config.API_KEY_SECRET)
    return {"api_key_set": False}


@router.post("/test-key")
async def test_key() -> dict[str, Any]:
    ok, detail = await llm.ping()
    return {"ok": ok, "model": llm.model(), "detail": detail}
