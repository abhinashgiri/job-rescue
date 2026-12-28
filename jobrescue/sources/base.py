"""What every job source shares: the adapter protocol, errors, HTTP and field helpers."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Iterable, Optional, Protocol, runtime_checkable
from urllib.parse import quote

import httpx

from ..models import Company, JobPosting

USER_AGENT = "JobRescue/0.1 (local job search app)"


class SourceError(Exception):
    """A board could not be read. `not_found` means the board token is wrong."""

    def __init__(self, message: str, not_found: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.not_found = not_found


class JobList(list):
    """A list of postings that knows when a safety cap cut it short.

    A sweep must not close jobs that are missing from a truncated listing.
    """

    truncated: bool = False


@runtime_checkable
class SourceAdapter(Protocol):
    """An adapter may also offer `async fill_details(posting, http) -> JobPosting` when
    its list endpoint has no descriptions; the search calls it for a few matches only."""

    ats: str

    async def list_jobs(self, company: Company, http: httpx.AsyncClient) -> list[JobPosting]: ...


# Filled in by sources/__init__.py.
ADAPTERS: dict[str, SourceAdapter] = {}


def path_part(token: str) -> str:
    return quote(token, safe="")


async def get_json(http: httpx.AsyncClient, url: str, params: Optional[dict[str, Any]] = None) -> Any:
    try:
        response = await http.get(url, params=params)
    except httpx.TimeoutException as exc:
        raise SourceError("the job board took too long to answer") from exc
    except httpx.HTTPError as exc:
        raise SourceError(f"could not reach the job board ({type(exc).__name__})") from exc
    if response.status_code == 404:
        raise SourceError("board not found", not_found=True)
    if response.status_code != 200:
        raise SourceError(f"the job board answered with HTTP {response.status_code}")
    try:
        return response.json()
    except ValueError as exc:
        raise SourceError("the job board sent something that is not JSON") from exc


def dicts(value: Any) -> list[dict[str, Any]]:
    """The dict items of a list, or [] when the payload has some other shape."""
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def job_items(payload: Any, key: str) -> list[dict[str, Any]]:
    """The job list under `key`. Its absence is an error, not an empty board: a sweep
    closes every stored job that an empty board no longer lists."""
    if not isinstance(payload, dict) or not isinstance(payload.get(key), list):
        raise SourceError("the job board sent an unexpected answer")
    return dicts(payload[key])


def as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def text(value: Any) -> str:
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def iso_utc(value: Any) -> str:
    """ISO-8601 text or an epoch in ms -> "YYYY-MM-DDTHH:MM:SSZ"; "" when unusable."""
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            moment = datetime.fromtimestamp(value / 1000, timezone.utc)
        elif isinstance(value, str) and value.strip():
            moment = datetime.fromisoformat(value.strip())
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
        else:
            return ""
        return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OverflowError, OSError):
        return ""


def join_places(places: Iterable[str]) -> str:
    seen: dict[str, str] = {}
    for place in places:
        if place:
            seen.setdefault(place.casefold(), place)
    return "; ".join(seen.values())


_COUNTRIES = {
    "in": "India", "us": "United States", "gb": "United Kingdom", "uk": "United Kingdom", "ca": "Canada",
    "de": "Germany", "fr": "France", "nl": "Netherlands", "ie": "Ireland", "es": "Spain", "pt": "Portugal",
    "it": "Italy", "pl": "Poland", "ro": "Romania", "se": "Sweden", "ch": "Switzerland", "il": "Israel",
    "sg": "Singapore", "au": "Australia", "nz": "New Zealand", "jp": "Japan", "ae": "United Arab Emirates",
    "br": "Brazil", "mx": "Mexico", "ph": "Philippines", "my": "Malaysia", "id": "Indonesia", "vn": "Vietnam",
    "cn": "China", "kr": "South Korea", "za": "South Africa", "lk": "Sri Lanka", "bd": "Bangladesh", "pk": "Pakistan",
}


def country_name(code: Any) -> str:
    """ISO country code -> name (the upper-cased code when it is not in the small table)."""
    code = text(code)
    return _COUNTRIES.get(code.lower(), code.upper() if len(code) == 2 else code)


def remote_from_text(location: str) -> Optional[bool]:
    """True when the location text says remote; None (unknown) otherwise."""
    if re.search(r"\b(remote|work from home|wfh|anywhere)\b", location, re.I) and not re.search(r"\bhybrid\b", location, re.I):
        return True
    return None
