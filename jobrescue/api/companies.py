from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import db, events, repo
from ..models import Ats, Company
from ..services import ServiceUnavailable

router = APIRouter(prefix="/companies")

_UNKNOWN_BOARD = (
    "Could not recognise a job board in that link. Paste the company's Greenhouse, Lever, "
    "Ashby or SmartRecruiters careers page, for example https://boards.greenhouse.io/company."
)


class CompanyIn(BaseModel):
    url: str = ""
    name: str = ""
    ats: Ats | None = None
    token: str = ""


class EnabledIn(BaseModel):
    enabled: bool


def _from_url(url: str, name: str) -> Company:
    if "://" not in url:
        url = "https://" + url
    if not re.match(r"https?://", url, re.IGNORECASE):
        raise HTTPException(422, _UNKNOWN_BOARD)
    try:
        from ..sources.detect import detect_board
    except Exception as exc:
        raise ServiceUnavailable("Adding a company by link is not available right now.") from exc
    ref = detect_board(url)
    if ref is None or ref.ats == "other":
        raise HTTPException(422, _UNKNOWN_BOARD)
    fallback = re.sub(r"[-_]+", " ", ref.token).title()
    return Company(name=name or ref.name or fallback, ats=ref.ats, token=ref.token, careers_url=url)


def _from_fields(body: CompanyIn) -> Company:
    name, token = body.name.strip(), body.token.strip()
    if not name or not token or body.ats is None:
        raise HTTPException(422, "Give a careers page link, or a name, a job board type and a board token.")
    if body.ats == "other":
        raise HTTPException(422, _UNKNOWN_BOARD)
    if re.search(r"[/?#\\\s]", token):
        raise HTTPException(422, "The board token is the company's short name on the job board, not a link.")
    return Company(name=name, ats=body.ats, token=token)


def _set_enabled(company_id: int, enabled: bool) -> Company:
    with db.session() as conn:
        conn.execute("UPDATE companies SET enabled = ? WHERE id = ?", (int(enabled), company_id))
        row = conn.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Company not found.")
    return repo.row_to_company(row)


@router.get("")
def list_companies() -> list[Company]:
    return repo.list_companies()


@router.post("")
def add_company(body: CompanyIn) -> Company:
    url = body.url.strip()
    company = repo.upsert_company(_from_url(url, body.name.strip()) if url else _from_fields(body))
    # Adding one that is already listed but switched off means "search it again".
    return company if company.enabled or company.id is None else _set_enabled(company.id, True)


@router.put("/{company_id}")
def update_company(company_id: int, body: EnabledIn) -> Company:
    return _set_enabled(company_id, body.enabled)


@router.delete("/{company_id}")
def delete_company(company_id: int) -> dict[str, bool]:
    """Also drops the company's jobs; ones with an application are kept, marked closed."""
    with db.session() as conn:
        row = conn.execute("SELECT ats, token FROM companies WHERE id = ?", (company_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Company not found.")
        board = (row["ats"], row["token"])
        conn.execute("DELETE FROM companies WHERE id = ?", (company_id,))
        changed = conn.execute(
            "DELETE FROM jobs WHERE ats = ? AND company_token = ? "
            "AND NOT EXISTS (SELECT 1 FROM applications a WHERE a.job_id = jobs.id)",
            board,
        ).rowcount
        changed += conn.execute(
            "UPDATE jobs SET closed_at = ? WHERE ats = ? AND company_token = ? AND closed_at = ''", (db.now(), *board)
        ).rowcount
    if changed:
        events.publish_threadsafe("jobs", {"changed": changed})
    return {"ok": True}
