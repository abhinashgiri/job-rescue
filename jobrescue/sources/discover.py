"""Find which public board a company uses, for companies whose `ats` is still "auto".

Tries likely names on the boards that need nothing but a name. One sweep makes a limited
number of requests; how far a company got is kept in its row (`config["discovery"]`), so
the next sweep carries on from there. A hit turns the row into a normal company. After
MISS_LIMIT complete rounds without a hit the row is switched off with a plain reason;
switching it on again starts over.
"""

from __future__ import annotations

import asyncio
import inspect
import re
import sqlite3
from typing import Any, Optional

import httpx

from .. import db
from ..models import Company, JobPosting
from .base import ADAPTERS, SourceError
from .detect import board_url

SLUG_ATS = ("greenhouse", "lever", "ashby", "smartrecruiters", "workable", "recruitee")
MAX_PROBES = 90  # boards tried per sweep (Lever can take two requests, for its EU host)
MISS_LIMIT = 3  # rounds in which every board said "not here"
TROUBLE_LIMIT = 6  # rounds cut short by timeouts and server errors
GIVE_UP_AFTER = 5  # failures in a row: the network is down, so stop for this sweep
WORKERS = 3
NOT_FOUND = "no public board found (tried Greenhouse, Lever, Ashby, SmartRecruiters, Workable and Recruitee)"
UNREACHABLE = "could not check the job boards for this company"

Found = tuple[Company, list[JobPosting]]


class Budget:
    """Requests left in this sweep, shared by the workers."""

    def __init__(self, probes: int = MAX_PROBES) -> None:
        self.left = probes
        self.failures = 0

    def take(self) -> bool:
        if self.left <= 0 or self.failures >= GIVE_UP_AFTER:
            return False
        self.left -= 1
        return True


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def base_name(name: str) -> str:
    """The name without a note in brackets: "Eternal (Zomato)" -> "Eternal"."""
    return re.sub(r"\(.*?\)", "", name).strip()


def slug_candidates(name: str, given: Any = ()) -> list[str]:
    base = base_name(name)
    words = re.findall(r"[a-z0-9]+", base.lower())
    slugs = [s for s in given if isinstance(s, str)] if isinstance(given, (list, tuple)) else []
    slugs += [slugify(base), "-".join(words)]
    if len(words) > 1:
        slugs.append(words[0])
    return [s for s in dict.fromkeys(slugs) if s]


def name_matches(company: str, board: str) -> bool:
    a, b = slugify(company), slugify(board)
    return bool(a and b) and (a in b or b in a or a[:5] == b[:5])


def _save(company: Company, state: dict[str, Any], error: str = "", enabled: bool = True) -> None:
    config = {**company.config, "discovery": state}
    with db.session() as conn:
        conn.execute(
            "UPDATE companies SET config = ?, last_error = ?, enabled = CASE WHEN ? THEN enabled ELSE 0 END "
            "WHERE id = ? AND ats = 'auto'",
            (db.dumps(config), error, enabled, company.id),
        )


def _adopt(company: Company, ats: str, slug: str, confirmed: Optional[bool]) -> Optional[Company]:
    """Turn the row into a company on that board. None when the board is listed already."""
    config = {k: v for k, v in company.config.items() if k not in ("discovery", "slugs")}
    # Only Greenhouse says whose board it is; the UI can ask for one look at the others.
    config["discovered"] = {"confirmed": bool(confirmed), "checked": db.now()}
    careers = company.careers_url or board_url(ats, slug)
    try:
        with db.session() as conn:
            done = conn.execute(
                "UPDATE companies SET ats = ?, token = ?, config = ?, careers_url = ?, last_error = '' "
                "WHERE id = ? AND ats = 'auto'",
                (ats, slug, db.dumps(config), careers, company.id),
            ).rowcount
    except sqlite3.IntegrityError:
        with db.session() as conn:
            conn.execute("DELETE FROM companies WHERE id = ? AND ats = 'auto'", (company.id,))
        return None
    if not done:  # removed by the user in the meantime
        return None
    return company.model_copy(update={"ats": ats, "token": slug, "config": config, "careers_url": careers})


async def resolve(company: Company, http: httpx.AsyncClient, budget: Budget) -> Optional[Found]:
    """The company on its board, with the postings already read, or None for now."""
    state = dict(company.config.get("discovery") or {})
    if state.pop("gave_up", False):
        state = {}
    plan = [(slug, ats) for slug in slug_candidates(company.name, company.config.get("slugs")) for ats in SLUG_ATS]
    index = state.get("next", 0) if 0 <= state.get("next", 0) < len(plan) else 0
    trouble = bool(state.get("trouble")) and index > 0
    while index < len(plan):
        if not budget.take():
            _save(company, {**state, "next": index, "trouble": trouble, "checked": db.now()})
            return None
        slug, ats = plan[index]
        index += 1
        trial = company.model_copy(update={"ats": ats, "token": slug, "config": {}})
        try:
            postings = await ADAPTERS[ats].list_jobs(trial, http)
        except SourceError as exc:
            if 200 <= exc.status < 500 and exc.status != 429:
                budget.failures = 0  # a clear "not here" (some answer with a page instead of a 404)
            else:
                trouble = True
                budget.failures += 1
            continue
        except Exception:
            trouble = True
            continue
        budget.failures = 0
        if not postings:
            continue
        confirmed: Optional[bool] = None
        if ats == "greenhouse":  # do not pick up another company's board with the same name
            try:
                confirmed = name_matches(company.name, await ADAPTERS[ats].board_name(slug, http))  # type: ignore[attr-defined]
            except SourceError:
                confirmed = False
            if not confirmed:
                continue
        adopted = _adopt(company, ats, slug, confirmed)
        return (adopted, postings) if adopted else None

    # Only a round in which every board clearly said "not here" is a miss.
    kind = "troubles" if trouble else "misses"
    state = {"misses": state.get("misses", 0), "troubles": state.get("troubles", 0), "checked": db.now()}
    state[kind] += 1
    if state["misses"] >= MISS_LIMIT:
        _save(company, {**state, "gave_up": True}, NOT_FOUND, enabled=False)
    elif state["troubles"] >= TROUBLE_LIMIT:
        _save(company, {**state, "gave_up": True}, UNREACHABLE, enabled=False)
    else:
        _save(company, state)
    return None


async def run(companies: list[Company], http: httpx.AsyncClient, on_found: Any, budget: Optional[Budget] = None) -> int:
    """Look for boards, longest-waiting company first; `on_found(company, postings)`,
    plain or async, for each hit. Returns how many were found."""
    budget = budget or Budget(MAX_PROBES)
    waiting = sorted(companies, key=lambda c: str((c.config.get("discovery") or {}).get("checked", "")), reverse=True)
    found = 0

    async def worker() -> None:
        nonlocal found
        while waiting and budget.left > 0 and budget.failures < GIVE_UP_AFTER:
            hit = await resolve(waiting.pop(), http, budget)
            if hit:
                found += 1
                done = on_found(*hit)
                if inspect.isawaitable(done):
                    await done

    await asyncio.gather(*(worker() for _ in range(WORKERS)))
    return found
