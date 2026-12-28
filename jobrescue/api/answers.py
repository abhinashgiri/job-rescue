from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import db, repo
from ..models import Answer

router = APIRouter(prefix="/answers")


class AnswerIn(BaseModel):
    question: str
    answer: str
    scope: str = "global"


@router.get("")
def list_answers() -> list[Answer]:
    return repo.list_answers()


@router.put("/{answer_id}")
def update_answer(answer_id: int, body: AnswerIn) -> Answer:
    question = " ".join(body.question.split())
    scope = body.scope.strip().lower() or "global"
    if not question:
        raise HTTPException(422, "The question cannot be empty.")
    with db.session() as conn:
        updated = conn.execute(
            "UPDATE answers SET question = ?, answer = ?, scope = ? WHERE id = ?",
            (question, body.answer, scope, answer_id),
        ).rowcount
        if not updated:
            raise HTTPException(404, "Answer not found.")
        # Same rule as repo.add_answer: one answer per question and scope.
        conn.execute(
            "DELETE FROM answers WHERE lower(question) = lower(?) AND scope = ? AND id != ?",
            (question, scope, answer_id),
        )
        row = conn.execute("SELECT * FROM answers WHERE id = ?", (answer_id,)).fetchone()
    return Answer(**dict(row))


@router.delete("/{answer_id}")
def delete_answer(answer_id: int) -> dict[str, bool]:
    with db.session() as conn:
        deleted = conn.execute("DELETE FROM answers WHERE id = ?", (answer_id,)).rowcount
    if not deleted:
        raise HTTPException(404, "Answer not found.")
    return {"ok": True}
