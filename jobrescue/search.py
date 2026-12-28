"""The search: fetch boards -> store jobs -> match -> score."""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import re
import socket
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import urljoin, urlsplit

import httpx

from . import config, db, events, matching, repo, scoring
from .llm import LLMError
from .models import Company, FitScore, Job, JobPosting, SearchStatus
from .sources import ADAPTERS, SourceError
from .sources.base import USER_AGENT, iso_utc, remote_from_text
from .sources.detect import detect_job, pretty_name
from .sources.html import html_to_text, page_info

SEED_FILE = Path(__file__).parent / "sources" / "seed_companies.json"
DEMO_COMPANY = Company(name="Practice Board (demo)", ats="demo", token="practice", source="demo")
# Notes that pin a job to the role the user gave it; matching leaves that role alone.
ADDED_BY_HAND = "added by hand"  # added by link for a role: the filters are skipped too
ROLE_CHOSEN = "role chosen by you"  # role changed on the job: the filters still apply

MAX_FETCHES = 4
MAX_SCORERS = 3
MAX_SCORE_FAILURES = 3  # then stop: a bad key or an outage fails every job the same way
MAX_DETAILS = 30  # per sweep, for boards whose listing has no descriptions
NOT_FOUND_LIMIT = 3
MAX_PAGE_BYTES = 3_000_000
_NOT_FOUND_KEY = "source_not_found"
_match_lock = threading.Lock()  # a rematch must not overwrite a role chosen while it runs


class SearchError(ValueError):
    """Something the user can fix or should read; the message is safe to show."""


# ----------------------------------------------------------------------------
# Companies
# ----------------------------------------------------------------------------


def ensure_seeded() -> None:
    companies = repo.list_companies()
    if not any(c.source == "seed" for c in companies):
        for entry in json.loads(SEED_FILE.read_text("utf-8")):
            repo.upsert_company(Company(**entry, source="seed"))
    wanted = config.get_settings().include_demo_board
    if wanted:
        repo.upsert_company(DEMO_COMPANY)
    with db.session() as conn:
        conn.execute("UPDATE companies SET enabled = ? WHERE ats = 'demo' AND token = 'practice'", (int(wanted),))


def _record_ok(company: Company, count: int) -> None:
    with db.session() as conn:
        conn.execute(
            "UPDATE companies SET last_ok_at = ?, last_error = '', last_job_count = ? WHERE ats = ? AND token = ?",
            (db.now(), count, company.ats, company.token),
        )
    _count_not_found(company, reset=True)


def _record_error(company: Company, error: SourceError) -> None:
    disable = error.not_found and _count_not_found(company) >= NOT_FOUND_LIMIT
    with db.session() as conn:
        conn.execute(
            "UPDATE companies SET last_error = ?, enabled = CASE WHEN ? THEN 0 ELSE enabled END WHERE ats = ? AND token = ?",
            (error.message, disable, company.ats, company.token),
        )
    if disable or not error.not_found:
        _count_not_found(company, reset=True)


def _count_not_found(company: Company, reset: bool = False) -> int:
    """Consecutive "board not found" answers, kept in kv."""
    counts = db.kv_get(_NOT_FOUND_KEY, {}) or {}
    key = f"{company.ats}:{company.token}"
    if reset and key not in counts:
        return 0
    counts[key] = 0 if reset else counts.get(key, 0) + 1
    count = counts[key]
    if reset:
        del counts[key]
    db.kv_set(_NOT_FOUND_KEY, counts)
    return count


# ----------------------------------------------------------------------------
# Jobs
# ----------------------------------------------------------------------------


def _upsert_job(conn: sqlite3.Connection, posting: JobPosting, ts: str) -> bool:
    """Insert or refresh one job; True when it is new. Keeps first_seen_at, user_state,
    fit and, when the listing has none, the description and pay found earlier."""
    known = conn.execute(
        "SELECT 1 FROM jobs WHERE ats = ? AND company_token = ? AND external_id = ?",
        (posting.ats, posting.company_token, posting.external_id),
    ).fetchone()
    conn.execute(
        """
        INSERT INTO jobs (ats, company, company_token, external_id, title, location, remote, url, apply_url,
                          description_text, department, posted_at, updated_at, pay, raw, first_seen_at, last_seen_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT (ats, company_token, external_id) DO UPDATE SET
            company = excluded.company, title = excluded.title, location = excluded.location, remote = excluded.remote,
            url = CASE WHEN excluded.description_text = '' THEN jobs.url ELSE excluded.url END,
            apply_url = CASE WHEN excluded.apply_url = '' THEN jobs.apply_url ELSE excluded.apply_url END,
            pay = CASE WHEN excluded.description_text = '' THEN COALESCE(excluded.pay, jobs.pay) ELSE excluded.pay END,
            description_text = CASE WHEN excluded.description_text = '' THEN jobs.description_text
                                    ELSE excluded.description_text END,
            department = excluded.department, posted_at = excluded.posted_at, updated_at = excluded.updated_at,
            raw = excluded.raw, last_seen_at = excluded.last_seen_at, closed_at = ''
        """,
        (
            posting.ats, posting.company, posting.company_token, posting.external_id, posting.title, posting.location,
            None if posting.remote is None else int(posting.remote), posting.url, posting.apply_url,
            posting.description_text, posting.department, posting.posted_at, posting.updated_at,
            db.dumps(posting.pay.model_dump()) if posting.pay else None, db.dumps(posting.raw), ts, ts,
        ),
    )
    return known is None


def _store_listing(company: Company, postings: list[JobPosting]) -> tuple[int, int]:
    """Store one company's listing and close what it no longer lists. (new, closed)"""
    ts = db.now()
    seen = {p.external_id for p in postings}
    with db.session() as conn:
        if not conn.execute("SELECT 1 FROM companies WHERE ats = ? AND token = ?", (company.ats, company.token)).fetchone():
            return 0, 0  # the user removed the company while its board was being read
        new = sum(_upsert_job(conn, p, ts) for p in postings)
        closed: list[int] = []
        if not getattr(postings, "truncated", False):
            rows = conn.execute(
                "SELECT id, external_id FROM jobs WHERE ats = ? AND company_token = ? AND closed_at = ''",
                (company.ats, company.token),
            ).fetchall()
            closed = [r["id"] for r in rows if r["external_id"] not in seen]
            conn.executemany("UPDATE jobs SET closed_at = ? WHERE id = ?", [(ts, i) for i in closed])
    return new, len(closed)


def _job_id(posting: JobPosting) -> int:
    with db.session() as conn:
        row = conn.execute(
            "SELECT id FROM jobs WHERE ats = ? AND company_token = ? AND external_id = ?",
            (posting.ats, posting.company_token, posting.external_id),
        ).fetchone()
    return row["id"]


def _open_jobs(extra: str = "", params: Iterable[Any] = ()) -> list[Job]:
    """Open jobs, newest first."""
    sql = f"{repo.JOB_SELECT} WHERE j.closed_at = '' {extra} ORDER BY COALESCE(NULLIF(j.posted_at, ''), j.first_seen_at) DESC, j.id DESC"
    with db.session() as conn:
        return [repo.row_to_job(r) for r in conn.execute(sql, tuple(params)).fetchall()]


def rematch_all() -> int:
    """Re-run track assignment and filters over every open job; returns how many changed."""
    with _match_lock:
        changed = _rematch(_open_jobs())
    if changed:
        events.publish_threadsafe("jobs", {"changed": changed})
    return changed


def set_job_track(job_id: int, track_id: Optional[int]) -> None:
    """Pin a job to a track the user chose, or (None) go back to automatic matching."""
    with _match_lock:
        job = repo.get_job(job_id)
        if job is None:
            raise SearchError("That job no longer exists.")
        if track_id is None:
            notes = [n for n in job.filter_notes if n not in (ADDED_BY_HAND, ROLE_CHOSEN)]
        elif repo.get_track(track_id) is None:
            raise SearchError("That role no longer exists.")
        else:
            notes = [ADDED_BY_HAND if ADDED_BY_HAND in job.filter_notes else ROLE_CHOSEN]
        with db.session() as conn:
            conn.execute(
                "UPDATE jobs SET track_id = ?, filter_notes = ? WHERE id = ?", (track_id, db.dumps(notes), job_id)
            )
        _rematch([job for job in [repo.get_job(job_id)] if job])
        with db.session() as conn:  # also for a closed job, which _rematch leaves alone here
            conn.execute(f"{_CLEAR_STALE_FIT} AND id = ?", (job_id,))
    events.publish_threadsafe("jobs", {"changed": 1})


# A fit belongs to the track it was scored against (also after a track was deleted).
_CLEAR_STALE_FIT = "UPDATE jobs SET fit = NULL, fit_track_id = NULL WHERE fit IS NOT NULL AND fit_track_id IS NOT track_id"


def _rematch(jobs: list[Job]) -> int:
    tracks, filters, profile = repo.list_tracks(), config.get_filters(), config.get_profile()
    updates = []
    for job in jobs:
        if job.track_id is not None and ADDED_BY_HAND in job.filter_notes:
            continue  # the user added this one for that track themselves
        if job.track_id is not None and ROLE_CHOSEN in job.filter_notes:
            track_id, result = job.track_id, matching.apply_filters(job, filters, profile)
            result.notes.insert(0, ROLE_CHOSEN)
        else:
            track_id, result = matching.match_job(job, tracks, filters, profile)
        new = (track_id, int(result.passed), db.dumps(result.reasons), db.dumps(result.notes))
        old = (job.track_id, int(job.passed_filters), db.dumps(job.filter_reasons), db.dumps(job.filter_notes))
        if new != old:
            updates.append((*new, job.id))
    with db.session() as conn:
        conn.executemany(
            "UPDATE jobs SET track_id = ?, passed_filters = ?, filter_reasons = ?, filter_notes = ? WHERE id = ?", updates
        )
        conn.execute(f"{_CLEAR_STALE_FIT} AND closed_at = ''")
    return len(updates)


# ----------------------------------------------------------------------------
# Pasted URLs
# ----------------------------------------------------------------------------


def _is_own_board(url: str) -> bool:
    base, target = urlsplit(config.base_url()), urlsplit(url)
    return (
        (target.scheme, target.hostname, target.port) == (base.scheme, base.hostname, base.port)
        and target.path.startswith("/demo/")
        and ".." not in target.path
        and "%" not in target.path
    )


async def _resolve(host: str) -> list[str]:
    try:
        found = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return []  # nothing to reach directly (or a proxy resolves it); the request itself will tell
    return [entry[4][0] for entry in found]


async def _check_public(url: str) -> None:
    """Refuse anything but a public http(s) page or this app's own practice board."""
    try:
        split = urlsplit(url)
        host = (split.hostname or "").rstrip(".").lower()
        split.port
    except ValueError as exc:
        raise SearchError("That does not look like a web address.") from exc
    if split.scheme not in ("http", "https") or not host:
        raise SearchError("Only http and https links can be added.")
    if _is_own_board(url):
        return
    refusal = SearchError("That link points to a private network address, so it was not opened.")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".lan", ".home.arpa")):
        raise refusal
    try:
        addresses = [str(ipaddress.ip_address(host))]
    except ValueError:
        addresses = await _resolve(host)
    for address in addresses:
        ip = ipaddress.ip_address(address.split("%")[0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if not ip.is_global or ip.is_multicast:
            raise refusal


async def _fetch_page(url: str, http: httpx.AsyncClient) -> str:
    """GET a page, checking every redirect hop before it is followed."""
    try:
        for _ in range(6):
            await _check_public(url)
            async with http.stream("GET", url, follow_redirects=False, timeout=15) as response:
                if response.has_redirect_location:
                    url = urljoin(url, response.headers["location"])
                    continue
                if response.status_code != 200:
                    raise SearchError(f"The page answered with HTTP {response.status_code}, so it could not be read.")
                kind = response.headers.get("content-type", "text/html").lower()
                if "html" not in kind and "text/plain" not in kind:
                    raise SearchError("That link is not a web page.")
                body = b""
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_PAGE_BYTES:
                        break
                return body[:MAX_PAGE_BYTES].decode(response.charset_encoding or "utf-8", errors="replace")
    except LookupError as exc:  # unknown charset
        raise SearchError("The page could not be read.") from exc
    except httpx.TimeoutException as exc:
        raise SearchError("The page took too long to answer.") from exc
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise SearchError("The page could not be reached.") from exc
    raise SearchError("The page redirects too many times.")


def _page_posting(url: str, markup: str) -> JobPosting:
    info = page_info(markup)
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    # Limit what matching has to read when a page is a whole application in one file.
    description = (info["description"] or html_to_text(markup))[:60_000]
    location = info["location"][:300]
    return JobPosting(
        ats="other",
        company=info["site"][:200] or host,
        company_token=host,
        external_id=hashlib.sha256(url.encode()).hexdigest()[:16],
        title=info["title"][:300] or f"Role at {host}",
        location=location,
        remote=remote_from_text(location),
        url=url,
        description_text=description,
        posted_at=iso_utc(info["posted_at"]),
        pay=matching.parse_pay(description),
    )


# ----------------------------------------------------------------------------
# The runner
# ----------------------------------------------------------------------------


def _http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=20, headers={"User-Agent": USER_AGENT}, follow_redirects=True)


class SearchRunner:
    def __init__(self) -> None:
        self._status = SearchStatus()

    def status(self) -> SearchStatus:
        return self._status.model_copy(deep=True)

    def _publish(self, **changes: Any) -> None:
        for name, value in changes.items():
            setattr(self._status, name, value)
        events.publish("search", self._status.model_dump())

    async def run(self) -> SearchStatus:
        """One full sweep. Raises SearchError when one is already running."""
        if self._status.running:
            raise SearchError("A search is already running.")
        self._status = SearchStatus(running=True, started_at=db.now(), phase="fetching")
        phase = "error"
        try:
            async with _http_client() as http:
                await self._fetch_all(http)
                self._publish(phase="matching")
                await asyncio.to_thread(rematch_all)
                if await self._fill_details(http):
                    await asyncio.to_thread(rematch_all)
            with db.session() as conn:
                matched = conn.execute("SELECT COUNT(*) FROM jobs WHERE passed_filters = 1 AND closed_at = ''").fetchone()[0]
            self._publish(jobs_matched=matched)
            await self._score_new()
            phase = "done"
        except Exception as exc:
            self._status.errors.append(f"The search stopped early: {type(exc).__name__}")
            raise
        finally:
            self._publish(running=False, phase=phase, finished_at=db.now())
        return self.status()

    # --- fetching ---------------------------------------------------------

    async def _fetch_all(self, http: httpx.AsyncClient) -> None:
        companies = repo.list_companies(enabled_only=True)
        self._publish(companies_total=len(companies))
        gate = asyncio.Semaphore(MAX_FETCHES)

        async def one(company: Company) -> None:
            async with gate:
                await self._fetch_one(company, http)

        await asyncio.gather(*(one(c) for c in companies))

    async def _fetch_one(self, company: Company, http: httpx.AsyncClient) -> None:
        try:
            adapter = ADAPTERS.get(company.ats)
            if adapter is None:
                raise SourceError(f"no adapter for {company.ats}")
            postings = await adapter.list_jobs(company, http)
            new, closed = _store_listing(company, postings)
        except Exception as exc:  # one odd board must not end the sweep
            error = exc if isinstance(exc, SourceError) else SourceError(f"could not read the board ({type(exc).__name__})")
            _record_error(company, error)
            self._status.errors.append(f"{company.name}: {error.message}")
        else:
            _record_ok(company, len(postings))
            self._status.jobs_seen += len(postings)
            self._status.jobs_new += new
            if new or closed:
                events.publish("jobs", {"changed": new + closed})
        self._publish(companies_done=self._status.companies_done + 1)

    async def _fill_details(self, http: httpx.AsyncClient) -> int:
        """Fetch descriptions for a few matches whose board does not list them."""
        able = [ats for ats, adapter in ADAPTERS.items() if hasattr(adapter, "fill_details")]
        if not able:
            return 0
        marks = ",".join("?" * len(able))
        jobs = _open_jobs(f"AND j.passed_filters = 1 AND j.description_text = '' AND j.ats IN ({marks})", able)[:MAX_DETAILS]
        gate = asyncio.Semaphore(MAX_FETCHES)

        async def one(job: Job) -> bool:
            async with gate:
                try:
                    posting = await ADAPTERS[job.ats].fill_details(_as_posting(job), http)  # type: ignore[attr-defined]
                except Exception:
                    return False  # still listed without a description; the next sweep tries again
            _save_details(job.id, posting)
            return True

        return sum(await asyncio.gather(*(one(j) for j in jobs)))

    # --- scoring ----------------------------------------------------------

    async def _score_new(self) -> None:
        settings = config.get_settings()
        if not settings.score_with_claude or settings.max_scores_per_search <= 0 or not config.has_api_key():
            return
        with_resume = {t.id: t for t in repo.list_tracks() if t.has_resume and t.resume_text.strip()}
        jobs = [
            j for j in _open_jobs("AND j.passed_filters = 1 AND j.fit IS NULL AND j.user_state != 'hidden'")
            if j.track_id in with_resume
        ][: settings.max_scores_per_search]
        if not jobs:
            return
        self._publish(phase="scoring")
        profile = config.get_profile()
        gate = asyncio.Semaphore(MAX_SCORERS)
        failures: list[str] = []

        async def one(job: Job) -> None:
            async with gate:
                if len(failures) >= MAX_SCORE_FAILURES:
                    return
                try:
                    fit = await scoring.score_fit(job, with_resume[job.track_id], profile)  # type: ignore[index]
                except Exception as exc:
                    failures.append(exc.user_message if isinstance(exc, LLMError) else "The fit score failed.")
                    if len(failures) == 1:
                        self._status.errors.append(f"Fit scores: {failures[0]}")
                        self._publish()
                    return
                _save_fit(job.id, fit, job.track_id)
                self._publish(jobs_scored=self._status.jobs_scored + 1)
                events.publish("jobs", {"changed": 1})

        await asyncio.gather(*(one(j) for j in jobs))

    async def score_job(self, job_id: int) -> FitScore:
        job = repo.get_job(job_id)
        if job is None:
            raise SearchError("That job no longer exists.")
        track = repo.get_track(job.track_id)
        if track is None:
            raise SearchError("This job has no role yet, so there is no resume to compare it with. Choose a role for it first.")
        if not track.resume_text.strip():
            raise SearchError(f'Add a resume to the role "{track.name}" first.')
        if not job.description_text and hasattr(ADAPTERS.get(job.ats), "fill_details"):
            async with _http_client() as http:
                try:
                    posting = await ADAPTERS[job.ats].fill_details(_as_posting(job), http)  # type: ignore[attr-defined]
                except SourceError:
                    pass
                else:
                    _save_details(job_id, posting)
                    job = repo.get_job(job_id) or job
        fit = await scoring.score_fit(job, track, config.get_profile())
        _save_fit(job_id, fit, track.id)
        events.publish("jobs", {"changed": 1})
        return fit

    # --- pasted URLs ------------------------------------------------------

    async def add_job_url(self, url: str, track_id: Optional[int] = None) -> Job:
        url = url.strip()
        if "://" not in url and re.match(r"[\w-]+(\.[\w-]+)+(/|$)", url):
            url = "https://" + url
        await _check_public(url)
        if track_id is not None and repo.get_track(track_id) is None:
            raise SearchError("That role no longer exists.")
        async with _http_client() as http:
            posting = await self._from_board(url, http)
            if posting is None:
                posting = _page_posting(url.split("#")[0], await _fetch_page(url, http))
        with db.session() as conn:
            _upsert_job(conn, posting, db.now())
        job_id = _job_id(posting)
        if track_id is None:
            _rematch([job for job in [repo.get_job(job_id)] if job])
        else:
            with db.session() as conn:
                conn.execute(
                    "UPDATE jobs SET track_id = ?, passed_filters = 1, filter_reasons = '[]', filter_notes = ?, "
                    "fit = CASE WHEN fit_track_id IS ? THEN fit END WHERE id = ?",
                    (track_id, db.dumps([ADDED_BY_HAND]), track_id, job_id),
                )
        events.publish("jobs", {"changed": 1})
        job = repo.get_job(job_id)
        assert job is not None
        return job

    async def _from_board(self, url: str, http: httpx.AsyncClient) -> Optional[JobPosting]:
        """The posting from its board's API, or None to fall back to reading the page."""
        ref = detect_job(url)
        adapter = ADAPTERS.get(ref.ats) if ref else None
        if ref is None or adapter is None:
            return None
        known = next((c for c in repo.list_companies() if c.ats == ref.ats and c.token.casefold() == ref.token.casefold()), None)
        company = known or Company(name=pretty_name(ref.token), ats=ref.ats, token=ref.token)
        try:
            for posting in await adapter.list_jobs(company, http):
                ids = (posting.external_id, posting.raw.get("uuid"), posting.raw.get("job_ad_id"))
                if ref.external_id in ids:
                    if not posting.description_text and hasattr(adapter, "fill_details"):
                        try:
                            posting = await adapter.fill_details(posting, http)
                        except SourceError:
                            pass  # the listing alone is still worth keeping
                    return posting
        except SourceError:
            pass
        return None


def _as_posting(job: Job) -> JobPosting:
    return JobPosting(**{name: getattr(job, name) for name in JobPosting.model_fields if name != "raw"})


def _save_details(job_id: int, posting: JobPosting) -> None:
    with db.session() as conn:
        conn.execute(
            "UPDATE jobs SET description_text = ?, url = ?, apply_url = ?, pay = ? WHERE id = ?",
            (posting.description_text, posting.url, posting.apply_url,
             db.dumps(posting.pay.model_dump()) if posting.pay else None, job_id),
        )


def _save_fit(job_id: int, fit: FitScore, track_id: Optional[int]) -> None:
    with db.session() as conn:
        # Dropped when the user moved the job to another role while Claude was scoring it.
        conn.execute(
            "UPDATE jobs SET fit = ?, fit_track_id = ? WHERE id = ? AND track_id IS ?",
            (db.dumps(fit.model_dump()), track_id, job_id, track_id),
        )
