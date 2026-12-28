"""Eightfold-powered career sites. The token is the site's host; config["domain"] is the
employer's own domain, which the API asks for (host explore.jobs.netflix.net, domain netflix.com)."""

from __future__ import annotations

from typing import Any, Optional
from urllib.parse import parse_qs, quote, urlsplit

import httpx

from ..matching import parse_pay
from ..models import Company, JobPosting
from .base import (
    JobList, SourceError, as_dict, get_json, host_part, iso_utc, job_items, join_places, number, page_limit, remote_from_text,
    text,
)
from .html import html_to_text

QUERIES = ("software engineer", "site reliability", "devops", "platform", "infrastructure", "backend")
PAGE_SIZE = 10
MAX_PAGES = 8


def _site(config: dict[str, Any], token: str) -> tuple[str, str]:
    return host_part(config.get("host") or token), host_part(config.get("domain"))


class EightfoldAdapter:
    ats = "eightfold"

    async def list_jobs(self, company: Company, http: httpx.AsyncClient) -> list[JobPosting]:
        host, domain = _site(company.config, company.token)
        place = text(company.config.get("location", "India"))
        pages = page_limit(company, MAX_PAGES)
        jobs: dict[str, JobPosting] = {}
        truncated = False
        for query in company.config.get("queries") or QUERIES:
            for page in range(pages):
                data = await get_json(http, (
                    f"https://{host}/api/apply/v2/jobs?domain={domain}&location={quote(place)}"
                    f"&query={quote(text(query))}&start={page * PAGE_SIZE}&num={PAGE_SIZE}"
                ))
                items = job_items(data, "positions", null_ok=True)
                for item in items:
                    job = self._parse(item, company, host)
                    if job:
                        jobs.setdefault(job.external_id, job)
                if len(items) < PAGE_SIZE:
                    break
            else:
                truncated = truncated or number(data.get("count")) is None or number(data.get("count")) > pages * PAGE_SIZE
        result = JobList(jobs.values())
        result.truncated = truncated
        return result

    def _parse(self, item: dict[str, Any], company: Company, host: str) -> Optional[JobPosting]:
        external_id, title = text(item.get("id")), text(item.get("name"))
        if not external_id or not title:
            return None
        places = item.get("locations")
        location = join_places(text(p) for p in (places if isinstance(places, list) else [])) or text(item.get("location"))
        description = html_to_text(item.get("job_description"))
        return JobPosting(
            ats="eightfold",
            company=company.name or company.token,
            company_token=company.token,
            external_id=external_id,
            title=title,
            location=location,
            remote=remote_from_text(location),
            url=text(item.get("canonicalPositionUrl")) or f"https://{host}/careers/job/{quote(external_id, safe='')}",
            description_text=description,
            department=text(item.get("department")),
            posted_at=iso_utc(item.get("t_create")),  # epoch seconds
            pay=parse_pay(description),
        )

    async def _detail(self, host: str, domain: str, external_id: str, http: httpx.AsyncClient) -> dict[str, Any]:
        return as_dict(await get_json(http, f"https://{host}/api/apply/v2/jobs/{quote(external_id, safe='')}?domain={domain}"))

    async def fill_details(self, posting: JobPosting, http: httpx.AsyncClient) -> JobPosting:
        """The search answers without descriptions; the single-position answer has one."""
        host, domain = _site(as_dict(posting.raw.get("config")), posting.company_token)
        description = html_to_text((await self._detail(host, domain, posting.external_id, http)).get("job_description"))
        return posting.model_copy(update={
            "description_text": description or posting.description_text,
            "pay": posting.pay or parse_pay(description),
        })

    async def fetch_posting(self, url: str, company: Company, http: httpx.AsyncClient) -> Optional[JobPosting]:
        host, domain = _site(company.config, company.token)
        split = urlsplit(url)
        places = [*split.path.split("/"), *parse_qs(split.query).get("pid", [])]
        external_id = next((p.split("-")[0] for p in reversed(places) if p.split("-")[0].isdigit()), "")
        if not external_id:
            return None
        job = self._parse(await self._detail(host, domain, external_id, http), company, host)
        if job is None:
            raise SourceError("the job board sent an unexpected answer")
        return job
