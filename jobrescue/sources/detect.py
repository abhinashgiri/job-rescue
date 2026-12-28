"""Recognise job-board URLs. String parsing only: nothing here touches the network."""

from __future__ import annotations

import re
from typing import Optional
from urllib.parse import parse_qs, unquote, urlsplit

from .. import config
from ..models import BoardRef, JobRef

_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
_GREENHOUSE = {
    "boards.greenhouse.io", "job-boards.greenhouse.io", "boards.eu.greenhouse.io", "job-boards.eu.greenhouse.io",
    "boards-api.greenhouse.io", "api.greenhouse.io",
}
_LEVER = {"jobs.lever.co", "jobs.eu.lever.co", "api.lever.co", "api.eu.lever.co"}
_ASHBY = {"jobs.ashbyhq.com", "api.ashbyhq.com"}
_SMART = {"jobs.smartrecruiters.com", "careers.smartrecruiters.com", "api.smartrecruiters.com"}


def _at(parts: list[str], index: int) -> str:
    return parts[index] if index < len(parts) else ""


def _parse(url: str) -> tuple[str, str, str] | None:
    """(ats, token, external_id or "")."""
    url = (url or "").strip()
    if not url:
        return None
    if "://" not in url:
        url = "https://" + url
    try:
        split = urlsplit(url)
        host = (split.hostname or "").lower().removeprefix("www.")
        port = split.port
    except ValueError:
        return None
    if split.scheme.lower() not in ("http", "https"):
        return None
    # Tokens keep their case: some of these systems treat it as significant.
    parts = [unquote(p).strip() for p in split.path.split("/") if p.strip()]
    lower = [p.lower() for p in parts]
    query = {k.lower(): v[0].strip() for k, v in parse_qs(split.query).items()}

    if host in _GREENHOUSE:
        if lower[:1] == ["embed"]:
            token, job = query.get("for", ""), query.get("token") or query.get("gh_jid", "")
        else:
            if lower[:2] == ["v1", "boards"]:
                parts, lower = parts[2:], lower[2:]
            token = _at(parts, 0)
            job = _at(parts, 2) if _at(lower, 1) == "jobs" else ""
            job = job or query.get("gh_jid", "")
        return ("greenhouse", token, job if job.isdigit() else "") if token else None

    if host in _LEVER:
        if host.startswith("api."):
            if lower[:2] != ["v0", "postings"]:
                return None
            parts = parts[2:]
        token, job = _at(parts, 0), _at(parts, 1)
        return ("lever", token, job.lower() if _UUID.fullmatch(job) else "") if token else None

    if host in _ASHBY:
        if host.startswith("api."):
            if lower[:2] != ["posting-api", "job-board"]:
                return None
            parts = parts[2:]
        token, job = _at(parts, 0), _at(parts, 1)
        return ("ashby", token, job.lower() if _UUID.fullmatch(job) else "") if token else None

    if host in _SMART:
        if host.startswith("api."):
            if lower[:2] != ["v1", "companies"]:
                return None
            token, job = _at(parts, 2), _at(parts, 4) if _at(lower, 3) == "postings" else ""
        elif lower[:2] == ["oneclick-ui", "company"]:
            token, job = _at(parts, 2), _at(parts, 4) if _at(lower, 3) == "publication" else ""
        else:
            token, job = _at(parts, 0), _at(parts, 1)
        uuid = _UUID.match(job)
        digits = re.match(r"\d{6,}(?=-|$)", job)
        found = uuid.group(0).lower() if uuid else digits.group(0) if digits else ""
        return ("smartrecruiters", token, found) if token else None

    # The practice board that this app serves itself.
    base = urlsplit(config.base_url())
    if (host, port) == ((base.hostname or "").lower(), base.port) and lower[:1] == ["demo"]:
        return "demo", "practice", _at(parts, 2) if _at(lower, 1) == "jobs" else ""
    return None


def detect_board(url: str) -> Optional[BoardRef]:
    found = _parse(url)
    if not found:
        return None
    ats, token, _ = found
    name = "Practice Board (demo)" if ats == "demo" else pretty_name(token)
    return BoardRef(ats=ats, token=token, name=name)


def detect_job(url: str) -> Optional[JobRef]:
    found = _parse(url)
    if not found or not found[2]:
        return None
    return JobRef(ats=found[0], token=found[1], external_id=found[2])


def pretty_name(token: str) -> str:
    """A display name guessed from a board token: "acme-labs" -> "Acme Labs"."""
    words = re.sub(r"[-_]+", " ", token).strip()
    return words.title() if words == words.lower() else words
