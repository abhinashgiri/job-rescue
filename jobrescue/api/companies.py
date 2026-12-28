"""The companies a search reads, and adding one by link or by name and token."""

from __future__ import annotations

import json
import re
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import db, events, repo
from ..models import Ats, Company
from ..services import ServiceUnavailable
from ..sources import ADAPTERS, SourceError, system_name, system_names
from ..sources.base import host_part
from .deps import rematch

router = APIRouter(prefix="/companies")

MAX_CONFIG = 4000  # characters of JSON
# Config that the app itself keeps; an edit neither changes nor drops it.
_APP_KEYS = ("group", "discovery", "discovered")
_FILTER_KEYS = ("allow_unlevelled", "allow_staff", "require_role_word")  # these change what matches
_SINGLE = ("amazon", "atlassian")  # one employer's own site: the token is the system's name


def _unknown_board() -> str:
    *most, last = system_names()
    return (
        "Could not recognise a job board in that link. This app reads "
        f"{', '.join(most)} and {last}. Open the company's list of jobs and paste the address of the board itself, "
        "for example https://jobs.lever.co/company or https://company.wd5.myworkdayjobs.com/en-US/careers."
    )


class CompanyIn(BaseModel):
    url: str = ""
    name: str = ""
    ats: Ats | None = None
    token: str = ""
    config: dict[str, Any] = Field(default_factory=dict)


class CompanyPatch(BaseModel):
    enabled: bool | None = None
    config: dict[str, Any] | None = None


class ManyIn(BaseModel):
    ids: list[int] = Field(max_length=2000)
    enabled: bool


def _check_config(config: dict[str, Any]) -> dict[str, Any]:
    try:
        size = len(json.dumps(config, allow_nan=False).encode())
        json.dumps(config, ensure_ascii=False).encode()  # refuses broken text the database cannot hold
    except (ValueError, RecursionError) as exc:
        raise HTTPException(422, "The board settings must be plain JSON.") from exc
    if size > MAX_CONFIG:
        raise HTTPException(422, f"The board settings are too long (at most {MAX_CONFIG} characters).")
    queries = config.get("queries", [])
    if not isinstance(queries, list) or len(queries) > 20 or not all(isinstance(q, str) and q.strip() for q in queries):
        raise HTTPException(422, 'The board setting "queries" must be a list of at most 20 search texts.')
    return config


def _from_url(url: str, name: str) -> Company:
    if "://" not in url:
        url = "https://" + url
    if not re.match(r"https?://", url, re.IGNORECASE):
        raise HTTPException(422, _unknown_board())
    try:
        from ..sources.detect import detect_board
    except Exception as exc:
        raise ServiceUnavailable("Adding a company by link is not available right now.") from exc
    ref = detect_board(url)
    if ref is None or ref.ats not in ADAPTERS:
        raise HTTPException(422, _unknown_board())
    fallback = re.sub(r"[-_]+", " ", ref.token).title()
    return Company(name=name or ref.name or fallback, ats=ref.ats, token=ref.token, careers_url=url, config=ref.config)


def _check_token(ats: str, token: str, config: dict[str, Any]) -> str:
    if ats in _SINGLE:
        return ats
    if ats in ("workday", "oracle", "eightfold"):
        # Named by the address of the site, not by a short name.
        host, *rest = token.split("/")
        wanted = {"workday": (1, 2), "oracle": (1,), "eightfold": (0,)}[ats]
        try:
            host_part(host)
            if ats == "eightfold":
                host_part(config.get("domain"))
        except SourceError:
            rest = [""]
        if len(rest) not in wanted or not all(re.fullmatch(r"[\w-][\w.-]*", part) for part in rest):
            raise HTTPException(422, f"A {system_name(ats)} board is easier to add by link: paste the address of its page.")
        return token
    if re.search(r"[/?#\\\s]", token):
        raise HTTPException(422, "The board token is the company's short name on the job board, not a link.")
    return token


def _from_fields(body: CompanyIn) -> Company:
    name, token = body.name.strip(), body.token.strip()
    if not name or not token or body.ats is None:
        raise HTTPException(422, "Give a careers page link, or a name, a job board type and a board token.")
    if body.ats not in ADAPTERS:  # "other", "auto" and "manual" are not systems
        raise HTTPException(422, _unknown_board())
    config = _check_config({k: v for k, v in body.config.items() if k not in _APP_KEYS})
    return Company(name=name, ats=body.ats, token=_check_token(body.ats, token, config), config=config)


def _update(company_id: int, enabled: bool | None, config: dict[str, Any] | None = None) -> tuple[Company, bool]:
    """The changed row, and whether what matches may be different now."""
    refilter = False
    with db.session() as conn:
        row = conn.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Company not found.")
        if config is not None:
            old = repo.row_to_company(row).config
            new = {k: v for k, v in config.items() if k not in _APP_KEYS} | {k: old[k] for k in _APP_KEYS if k in old}
            refilter = any(old.get(k) != new.get(k) for k in _FILTER_KEYS)
            conn.execute("UPDATE companies SET config = ? WHERE id = ?", (db.dumps(new), company_id))
        if enabled is not None:
            conn.execute("UPDATE companies SET enabled = ? WHERE id = ?", (int(enabled), company_id))
        row = conn.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone()
    return repo.row_to_company(row), refilter


@router.get("")
def list_companies() -> list[Company]:
    return repo.list_companies()


@router.post("")
def add_company(body: CompanyIn) -> Company:
    url = body.url.strip()
    company = repo.upsert_company(_from_url(url, body.name.strip()) if url else _from_fields(body))
    # Adding one that is already listed but switched off means "search it again".
    return company if company.enabled or company.id is None else _update(company.id, True)[0]


@router.post("/enable")
def enable_companies(body: ManyIn) -> dict[str, int]:
    """Switch many on or off at once. Links to check by hand have nothing to switch, and the
    practice board follows its own setting."""
    with db.session() as conn:
        changed = conn.executemany(
            "UPDATE companies SET enabled = ? WHERE id = ? AND enabled != ? AND ats NOT IN ('manual', 'demo')",
            [(int(body.enabled), company_id, int(body.enabled)) for company_id in body.ids],
        ).rowcount
    return {"changed": max(changed, 0)}


@router.put("/{company_id}")
async def update_company(company_id: int, body: CompanyPatch) -> Company:
    if body.enabled is None and body.config is None:
        raise HTTPException(422, "Nothing to change.")
    config = None if body.config is None else _check_config(body.config)
    company, refilter = _update(company_id, body.enabled, config)
    if refilter:
        await rematch()
    return company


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
