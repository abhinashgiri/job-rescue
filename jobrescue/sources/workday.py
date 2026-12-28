"""Workday career sites (myworkdayjobs.com and myworkdaysite.com).

The token is "<host>/<site>" ("<host>/<tenant>/<site>" on myworkdaysite.com, whose hosts are
shared); config holds `url`, or `host`, `tenant` and `site`, plus optional `queries` (search
terms) and `india_facet` ({facet name: [ids]}, a filter applied by the site).

The listing has no descriptions, and a job in several places only says "3 Locations", so
`fill_details` adds the places, the exact posting date and the description.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Optional
from urllib.parse import quote, unquote, urlsplit

import httpx

from ..matching import parse_pay
from ..models import Company, JobPosting
from .base import (
    JobList, SourceError, as_dict, get_json, host_part, iso_utc, job_items, join_places, number, page_limit,
    post_json, remote_from_text, text, with_country,
)
from .html import html_to_text

QUERIES = (
    "software engineer India", "backend India", "platform engineer India", "site reliability India", "devops India",
    "infrastructure engineer India",
)
PAGE_SIZE = 20
MAX_PER_QUERY = 100
_BAD = "this company's board address is missing or not usable"


def parse_url(url: str) -> dict[str, str]:
    """host, tenant, site, public (the site's address) and path (the part after it) of a
    careers link copied from the browser. ValueError when it is not one.

    https://adobe.wd5.myworkdayjobs.com/en-US/external_experienced
    https://wd1.myworkdaysite.com/en-US/recruiting/wf/WellsFargoJobs
    """
    split = urlsplit(url.strip())
    host = (split.hostname or "").lower()
    parts = [unquote(p) for p in split.path.split("/") if p]
    if parts[:2] == ["wday", "cxs"] and len(parts) >= 4:  # the site's own data address
        tenant, site, rest = parts[2], parts[3], parts[4:]
        shared = host.endswith("myworkdaysite.com")
    else:
        if parts and re.fullmatch(r"[a-z]{2}(?:-[A-Z]{2})?", parts[0]) and len(parts) > 1:
            parts = parts[1:]
        shared = parts[:1] == ["recruiting"]
        if len(parts) < (3 if shared else 1) or not host:
            raise ValueError("not a Workday careers link")
        tenant, site, rest = (parts[1], parts[2], parts[3:]) if shared else (host.split(".")[0], parts[0], parts[1:])
    if not re.fullmatch(r"[\w.-]+", tenant) or not re.fullmatch(r"[\w.-]+", site):
        raise ValueError("not a Workday careers link")
    base = f"https://{host}/en-US/recruiting/{tenant}/{site}" if shared else f"https://{host}/en-US/{site}"
    return {
        "host": host, "tenant": tenant, "site": site, "public": base,
        "token": f"{host}/{tenant}/{site}" if shared else f"{host}/{site}",
        "path": "".join("/" + quote(p, safe="") for p in rest),
    }


def _site(company: Company) -> tuple[str, str]:
    """(data address, public address)"""
    config = company.config
    given: dict[str, Any] = {}
    try:
        if config.get("url"):
            given = parse_url(text(config["url"]))
        elif not config.get("host"):
            host, *rest = company.token.split("/")
            given = parse_url(f"https://{host}/" + ("recruiting/" if len(rest) == 2 else "") + "/".join(rest))
    except ValueError as exc:
        raise SourceError(_BAD) from exc
    given = {**given, **{k: text(config[k]) for k in ("host", "tenant", "site", "public") if config.get(k)}}
    host, tenant, site = host_part(given.get("host")), given.get("tenant", ""), given.get("site", "")
    if not tenant or not site:
        raise SourceError(_BAD)
    public = given.get("public") or f"https://{host}/en-US/{site}"
    return f"https://{host}/wday/cxs/{quote(tenant, safe='')}/{quote(site, safe='')}", public.rstrip("/")


def job_key(path: str, candidates: Iterable[Any] = ()) -> str:
    """The requisition id of a posting path such as "/job/Pune/Backend-Engineer_R-1234-1".

    `bulletFields` usually starts with it, but a site can put other facts there, so a
    candidate only counts when it has a digit and the path contains it.
    """
    last = unquote(path.split("?")[0].rstrip("/").rsplit("/", 1)[-1])
    for candidate in map(text, candidates):
        if re.search(r"\d", candidate) and " " not in candidate and candidate.casefold() in last.casefold():
            return candidate
    tail = last.rsplit("_", 1)[-1]
    return tail if re.search(r"\d", tail) else last


async def _search(http: httpx.AsyncClient, base: str, facets: dict[str, Any], query: str, offset: int) -> Any:
    payload = {"appliedFacets": facets, "limit": PAGE_SIZE, "offset": offset, "searchText": query}
    try:
        return await post_json(http, f"{base}/jobs", payload)
    except SourceError as exc:
        # Some sites answer 422 to some search texts; one more try with a plainer one.
        if exc.status != 422:
            raise
        return await post_json(http, f"{base}/jobs", {**payload, "searchText": query.replace("India", "").strip()})


def _details(info: dict[str, Any]) -> dict[str, Any]:
    more = info.get("additionalLocations")
    places = [text(info.get("location")), *(text(p) for p in (more if isinstance(more, list) else []))]
    country = text(as_dict(info.get("country")).get("descriptor"))
    description = html_to_text(info.get("jobDescription"))
    found: dict[str, Any] = {"description_text": description, "pay": parse_pay(description)}
    location = with_country(join_places(places), country)
    if location:
        mode = text(info.get("remoteType")).lower()
        remote = True if "remote" in mode and "hybrid" not in mode else False if mode else remote_from_text(location)
        found.update(location=location, remote=remote)
    posted = iso_utc(info.get("startDate"))  # the day it was posted
    if posted:
        found["posted_at"] = posted
    return found


class WorkdayAdapter:
    ats = "workday"
    detail_fields = ("location", "remote", "posted_at")

    async def list_jobs(self, company: Company, http: httpx.AsyncClient) -> list[JobPosting]:
        base, public = _site(company)
        facets = as_dict(company.config.get("india_facet"))
        limit = page_limit(company, MAX_PER_QUERY // PAGE_SIZE) * PAGE_SIZE
        jobs: dict[str, JobPosting] = {}
        truncated = False
        for query in company.config.get("queries") or QUERIES:
            total: Optional[float] = None
            for offset in range(0, limit, PAGE_SIZE):
                data = await _search(http, base, facets, text(query), offset)
                items = job_items(data, "jobPostings", null_ok=True)
                if total is None:  # only the first page carries the real total
                    total = number(data.get("total")) or 0
                for item in items:
                    job = self._parse(item, company, public)
                    if job:
                        jobs.setdefault(job.external_id, job)
                if len(items) < PAGE_SIZE or offset + PAGE_SIZE >= total:
                    break
            else:
                truncated = True
        result = JobList(jobs.values())
        result.truncated = truncated
        return result

    def _parse(self, item: dict[str, Any], company: Company, public: str) -> Optional[JobPosting]:
        path, title = text(item.get("externalPath")), text(item.get("title"))
        if not path.startswith("/") or not title:
            return None
        bullets = item.get("bulletFields")
        location = text(item.get("locationsText"))
        return JobPosting(
            ats="workday",
            company=company.name or company.token,
            company_token=company.token,
            external_id=job_key(path, bullets if isinstance(bullets, list) else ()),
            title=title,
            location=location,
            remote=remote_from_text(location),
            url=public + path,
            posted_at=iso_utc(item.get("postedOn")),  # "Posted 3 Days Ago"
        )

    async def _info(self, base: str, path: str, http: httpx.AsyncClient) -> dict[str, Any]:
        info = as_dict(as_dict(await get_json(http, base + path)).get("jobPostingInfo"))
        if not info:
            raise SourceError("the job board sent an unexpected answer")
        return info

    async def fill_details(self, posting: JobPosting, http: httpx.AsyncClient) -> JobPosting:
        config = as_dict(posting.raw.get("config"))
        base, public = _site(Company(name=posting.company, ats="workday", token=posting.company_token, config=config))
        path = posting.url[len(public):] if posting.url.startswith(public + "/") else parse_url(posting.url)["path"]
        found = _details(await self._info(base, path, http))
        return posting.model_copy(update={**found, "pay": posting.pay or found["pay"]})

    async def fetch_posting(self, url: str, company: Company, http: httpx.AsyncClient) -> Optional[JobPosting]:
        base, public = _site(company)
        path = re.sub(r"/apply(?:/.*)?$", "", parse_url(url)["path"])
        if not path.startswith("/job/"):
            return None
        info = await self._info(base, path, http)
        title = text(info.get("title"))
        if not title:
            return None
        return JobPosting(
            ats="workday", company=company.name, company_token=company.token,
            external_id=job_key(path, [info.get("jobReqId")]), title=title, url=public + path,
            **_details(info),
        )
