"""Accounts the agent created on employer sites."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import config, db

router = APIRouter(prefix="/accounts")


class Account(BaseModel):
    id: int
    host: str
    email: str
    created_at: str


def _row(account_id: int) -> sqlite3.Row:
    with db.session() as conn:
        row = conn.execute("SELECT * FROM site_accounts WHERE id = ?", (account_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Account not found.")
    return row


@router.get("")
def list_accounts() -> list[Account]:
    with db.session() as conn:
        rows = conn.execute("SELECT id, host, email, created_at FROM site_accounts ORDER BY id DESC").fetchall()
    return [Account(**dict(r)) for r in rows]


@router.post("/{account_id}/reveal")
def reveal_password(account_id: int) -> dict[str, str]:
    password = config.get_secret(_row(account_id)["secret_name"])
    if password is None:
        raise HTTPException(404, "No password is stored for this account.")
    return {"password": password}


@router.delete("/{account_id}")
def delete_account(account_id: int) -> dict[str, bool]:
    config.delete_secret(_row(account_id)["secret_name"])
    with db.session() as conn:
        conn.execute("DELETE FROM site_accounts WHERE id = ?", (account_id,))
    return {"ok": True}
