"""What every job source shares: the adapter protocol, errors, HTTP and field helpers."""

from __future__ import annotations

import asyncio
import re
import weakref
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional, Protocol, runtime_checkable
from urllib.parse import quote, urlsplit

import httpx

from ..models import Company, JobPosting

USER_AGENT = "Mozilla/5.0 (compatible; JobRescue/0.2; personal job search app)"
RETRY_WAITS = (3, 8, 20)  # seconds before trying again after HTTP 429 or 503
MAX_RETRY_AFTER = 60
# Every Workday site sits behind one rate limiter: two requests at a time, spaced out.
SLOW_HOSTS = ("myworkdayjobs.com", "myworkdaysite.com")
SLOW_PARALLEL = 2
SLOW_GAP = 0.5
_sleep = asyncio.sleep  # replaced in tests


class SourceError(Exception):
    """A board could not be read. `not_found` means the board token is wrong; `status`
    is the HTTP status when there was one."""

    def __init__(self, message: str, not_found: bool = False, status: int = 0) -> None:
        super().__init__(message)
        self.message = message
        self.not_found = not_found
        self.status = status


class JobList(list):
    """A list of postings that knows when a safety cap cut it short.

    A sweep must not close jobs that are missing from a truncated listing.
    """

    truncated: bool = False


@runtime_checkable
class SourceAdapter(Protocol):
    """Optional extras, looked up with getattr:

    - `async fill_details(posting, http) -> JobPosting`, when the list endpoint has no
      descriptions; the search calls it for a limited number of matches. `posting.raw["config"]`
      then holds the company's config.
    - `detail_fields`: columns (location, remote, posted_at) that `fill_details` knows better
      than the listing, so a later listing must not overwrite them.
    - `async fetch_posting(url, company, http) -> JobPosting | None`: one posting from its link.
    """

    ats: str

    async def list_jobs(self, company: Company, http: httpx.AsyncClient) -> list[JobPosting]: ...


# Filled in by sources/__init__.py.
ADAPTERS: dict[str, SourceAdapter] = {}


def page_limit(company: Company, usual: int) -> int:
    """How many pages to read per search: `usual`, or fewer when config["max_pages"] says so
    (the system check reads one)."""
    asked = company.config.get("max_pages")
    return min(asked, usual) if type(asked) is int and asked > 0 else usual


def path_part(token: str) -> str:
    return quote(token, safe="")


def host_part(value: Any) -> str:
    """A host name from a company's config, refused unless it is a plain public-looking one."""
    host = value.strip().lower() if isinstance(value, str) else ""
    labels = host.split(".")
    if (
        len(labels) < 2
        or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label) for label in labels)
        or not labels[-1].isalpha()
        or labels[-1] in ("local", "localhost", "internal", "lan", "arpa")
    ):
        raise SourceError("this company's board address is missing or not usable")
    return host


class _SlowLane:
    def __init__(self) -> None:
        self.slots = asyncio.Semaphore(SLOW_PARALLEL)
        self.lock = asyncio.Lock()
        self.last = float("-inf")

    async def wait_turn(self) -> None:
        async with self.lock:
            clock = asyncio.get_running_loop().time
            wait = self.last + SLOW_GAP - clock()
            if wait > 0:
                await _sleep(wait)
            self.last = clock()


# asyncio primitives belong to one event loop.
_lanes: "weakref.WeakKeyDictionary[Any, _SlowLane]" = weakref.WeakKeyDictionary()


async def _request(http: httpx.AsyncClient, method: str, url: str, **kwargs: Any) -> httpx.Response:
    headers = {"Accept": "application/json, text/plain, */*"}
    host = urlsplit(url).hostname or ""
    if not any(host == h or host.endswith("." + h) for h in SLOW_HOSTS):
        return await http.request(method, url, headers=headers, **kwargs)
    lane = _lanes.setdefault(asyncio.get_running_loop(), _SlowLane())
    async with lane.slots:
        await lane.wait_turn()
        return await http.request(method, url, headers=headers, **kwargs)


async def _json(http: httpx.AsyncClient, method: str, url: str, **kwargs: Any) -> Any:
    for wait in (*RETRY_WAITS, None):
        try:
            response = await _request(http, method, url, **kwargs)
        except httpx.TimeoutException as exc:
            raise SourceError("the job board took too long to answer") from exc
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise SourceError(f"could not reach the job board ({type(exc).__name__})") from exc
        if response.status_code not in (429, 503) or wait is None:
            break
        asked = response.headers.get("retry-after", "")
        await _sleep(min(int(asked), MAX_RETRY_AFTER) if asked.isascii() and asked.isdigit() else wait)
    if response.status_code == 404:
        raise SourceError("board not found", not_found=True, status=404)
    if response.status_code != 200:
        raise SourceError(f"the job board answered with HTTP {response.status_code}", status=response.status_code)
    try:
        return response.json()
    except ValueError as exc:
        raise SourceError("the job board sent something that is not JSON", status=200) from exc


async def get_json(http: httpx.AsyncClient, url: str, params: Optional[dict[str, Any]] = None) -> Any:
    return await _json(http, "GET", url, params=params)


async def post_json(http: httpx.AsyncClient, url: str, payload: dict[str, Any]) -> Any:
    return await _json(http, "POST", url, json=payload)


def dicts(value: Any) -> list[dict[str, Any]]:
    """The dict items of a list, or [] when the payload has some other shape."""
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def job_items(payload: Any, key: str, *, null_ok: bool = False) -> list[dict[str, Any]]:
    """The job list under `key`. Its absence is an error, not an empty board: a sweep
    closes every stored job that an empty board no longer lists. Some boards send null
    for a page without jobs (`null_ok`)."""
    if null_ok and isinstance(payload, dict) and key in payload and payload[key] is None:
        return []
    if not isinstance(payload, dict) or not isinstance(payload.get(key), list):
        raise SourceError("the job board sent an unexpected answer", status=200)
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


_IST = timezone(timedelta(hours=5, minutes=30))
_RELATIVE = re.compile(r"\bposted\s+(?:(today)|(yesterday)|(\d+)(\+?)\s+days?\s+ago)", re.I)
_DATE_FORMATS = ("%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d-%m-%Y")


def _written_date(value: str) -> datetime:
    for form in _DATE_FORMATS:  # Amazon: "December 14, 2026"
        try:
            return datetime.strptime(value, form)
        except ValueError:
            continue
    return datetime.fromisoformat(value)


def iso_utc(value: Any, now: Optional[datetime] = None) -> str:
    """The date shapes job boards use -> "YYYY-MM-DDTHH:MM:SSZ"; "" when unusable.

    ISO-8601 text, "2026-12-01 10:00:00 UTC", an epoch in seconds or milliseconds (number or
    digits), "December 14, 2026", and Workday's "Posted 3 Days Ago", counted from today's date
    in India. A date without a time becomes midnight UTC, which is the same date in India.
    """
    try:
        if isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
            value = int(value)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            moment = datetime.fromtimestamp(value / 1000 if value > 10**11 else value, timezone.utc)
        elif isinstance(value, str) and (match := _RELATIVE.search(value)):
            # "30+ Days Ago" only says it is older than that.
            days = 0 if match[1] else 1 if match[2] else int(match[3]) + bool(match[4])
            today = (now or datetime.now(timezone.utc)).astimezone(_IST).date()
            moment = datetime(today.year, today.month, today.day) - timedelta(days=days)
            moment = moment.replace(tzinfo=timezone.utc)
        elif isinstance(value, str) and value.strip():
            moment = _written_date(re.sub(r"\s+UTC$", "+00:00", " ".join(value.split())))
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


def with_country(place: str, code: Any) -> str:
    """The place with its country added when it does not name it: a filter for a country
    must also find cities this app does not know."""
    country = country_name(code)
    if not country or re.search(rf"(?<!\w){re.escape(country)}(?!\w)", place, re.I):
        return place
    if not place:
        return country
    if place.casefold() == "remote":
        return f"{place} - {country}"
    return f"{place}{'; ' if ';' in place else ', '}{country}"


def remote_from_text(location: str) -> Optional[bool]:
    """True when the location text says remote; None (unknown) otherwise."""
    if re.search(r"\b(remote|work from home|wfh|anywhere)\b", location, re.I) and not re.search(r"\bhybrid\b", location, re.I):
        return True
    return None
