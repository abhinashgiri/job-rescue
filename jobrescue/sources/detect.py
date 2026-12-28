"""Recognise job-board URLs. String parsing only: nothing here touches the network."""

from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import parse_qs, quote, unquote, urlsplit

from .. import config
from ..models import BoardRef, JobRef
from . import workday

_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
_GREENHOUSE = {
    "boards.greenhouse.io", "job-boards.greenhouse.io", "boards.eu.greenhouse.io", "job-boards.eu.greenhouse.io",
    "boards-api.greenhouse.io", "api.greenhouse.io",
}
_LEVER = {"jobs.lever.co", "jobs.eu.lever.co", "api.lever.co", "api.eu.lever.co"}
_ASHBY = {"jobs.ashbyhq.com", "api.ashbyhq.com"}
_SMART = {"jobs.smartrecruiters.com", "careers.smartrecruiters.com", "api.smartrecruiters.com"}
_AMAZON = {"amazon.jobs"}
# Sites that Workable and Recruitee run themselves, not a company's.
_NOT_A_COMPANY = {"www", "apply", "jobs", "api", "app", "help", "support", "careers", "get", "resources", "docs", "auth"}
# Eightfold sites on a company's own host, whose links do not always carry ?domain=.
_EIGHTFOLD_HOSTS = {"explore.jobs.netflix.net": "netflix.com"}
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}")


def _at(parts: list[str], index: int) -> str:
    return parts[index] if index < len(parts) else ""


def _new_systems(url: str, host: str, parts: list[str], lower: list[str], query: dict[str, str]) -> tuple[Any, ...] | None:
    """(ats, token, external_id or "", config) for the systems whose sites sit on many hosts."""
    sub, _, parent = host.partition(".")

    if host.endswith((".myworkdayjobs.com", ".myworkdaysite.com")):
        try:
            found = workday.parse_url(url)
        except ValueError:
            return None
        path = re.sub(r"/apply(?:/.*)?$", "", found["path"])
        return "workday", found["token"], workday.job_key(path) if path.startswith("/job/") else "", {"url": found["public"]}

    if host == "apply.workable.com":
        if lower[:1] == ["api"]:
            parts = parts[lower.index("accounts") + 1:] if "accounts" in lower else []
            token, job = _at(parts, 0), _at(parts, 2) if _at(parts, 1).lower() == "jobs" else ""
        else:
            token, job = _at(parts, 0), _at(parts, 2) if _at(lower, 1) == "j" else ""
        # "apply.workable.com/j/CODE" does not say whose job it is.
        return ("workable", token, job) if token and token.lower() not in ("j", "api") else None
    if parent == "workable.com" and sub not in _NOT_A_COMPANY:
        return "workable", sub, _at(parts, 1) if _at(lower, 0) in ("j", "jobs") else ""

    if parent == "recruitee.com" and sub not in _NOT_A_COMPANY:
        return "recruitee", sub, _at(parts, lower.index("o") + 1) if "o" in lower else ""

    domain = query.get("domain", "").lower()
    if parent == "eightfold.ai" or host in _EIGHTFOLD_HOSTS or (lower[:1] == ["careers"] and _HOST.fullmatch(domain)):
        if not _HOST.fullmatch(host) or host in ("app.eightfold.ai", "eightfold.ai"):
            return None
        domain = domain if _HOST.fullmatch(domain) else _EIGHTFOLD_HOSTS.get(host) or f"{sub}.com"
        job = _at(parts, 2) if lower[:2] == ["careers", "job"] else query.get("pid", "")
        job = re.match(r"\d*", job).group(0)  # type: ignore[union-attr]
        return "eightfold", host, job, {"domain": domain}

    if host.endswith(".oraclecloud.com") and lower[:2] == ["hcmui", "candidateexperience"] and "sites" in lower:
        rest = parts[lower.index("sites") + 1:]
        site, job = _at(rest, 0), next((b for a, b in zip(rest, rest[1:]) if a.lower() in ("job", "preview")), "")
        if not re.fullmatch(r"[\w-]+", site):
            return None
        return "oracle", f"{host}/{site}", job if job.isdigit() else "", {"host": host, "site": site}

    if host in _AMAZON:
        job = next((b for a, b in zip(lower, lower[1:]) if a == "jobs" and b.isdigit()), "")
        return "amazon", "amazon", job
    if host == "atlassian.com" and lower[:2] == ["company", "careers"]:
        return "atlassian", "atlassian", _at(parts, 3) if _at(lower, 2) == "details" else ""

    if host in ("jobs.gem.com", "api.gem.com"):
        if host.startswith("api."):
            parts = parts[2:] if lower[:2] == ["job_board", "v0"] else []
            return ("gem", _at(parts, 0), "") if parts else None
        return ("gem", _at(parts, 0), _at(parts, 1)) if parts else None
    return None


def _parse(url: str) -> tuple[Any, ...] | None:
    """(ats, token, external_id or "") and, for some systems, the config their adapter needs."""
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
    return _new_systems(url, host, parts, lower, query)


def detect_board(url: str) -> Optional[BoardRef]:
    found = _parse(url)
    if not found:
        return None
    ats, token, _, *extra = found
    return BoardRef(ats=ats, token=token, name=_board_name(ats, token), config=extra[0] if extra else {})


def _board_name(ats: str, token: str) -> str:
    if ats == "demo":
        return "Practice Board (demo)"
    host, _, rest = token.partition("/")
    if ats == "workday":  # shared hosts name the tenant in the token
        return pretty_name(rest.split("/")[0] if "/" in rest else host.split(".")[0])
    if ats in ("eightfold", "oracle"):
        labels = host.split(".")
        return pretty_name(labels[-2] if ats == "eightfold" and not host.endswith(".eightfold.ai") else labels[0])
    return pretty_name(token)


def board_url(ats: str, token: str) -> str:
    """The public page of a board named by its token alone, "" for the other systems."""
    base = {
        "greenhouse": "https://boards.greenhouse.io/", "lever": "https://jobs.lever.co/", "ashby": "https://jobs.ashbyhq.com/",
        "smartrecruiters": "https://careers.smartrecruiters.com/", "workable": "https://apply.workable.com/",
        "gem": "https://jobs.gem.com/",
    }.get(ats)
    if ats == "recruitee":
        return f"https://{token}.recruitee.com/"
    return base + quote(token, safe="") if base else ""


def detect_job(url: str) -> Optional[JobRef]:
    found = _parse(url)
    if not found or not found[2]:
        return None
    return JobRef(ats=found[0], token=found[1], external_id=found[2])


def pretty_name(token: str) -> str:
    """A display name guessed from a board token: "acme-labs" -> "Acme Labs"."""
    words = re.sub(r"[-_]+", " ", token).strip()
    return words.title() if words == words.lower() else words
