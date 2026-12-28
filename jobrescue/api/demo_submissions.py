from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from .. import db

router = APIRouter(prefix="/demo")


@router.get("/submissions")
def list_submissions() -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = conn.execute("SELECT * FROM demo_submissions ORDER BY id DESC").fetchall()
    return [
        {
            "id": r["id"],
            "job_slug": r["job_slug"],
            "fields": db.loads(r["fields"], {}),
            "files": db.loads(r["files"], []),
            "created_at": r["created_at"],
        }
        for r in rows
    ]
