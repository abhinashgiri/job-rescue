"""Oracle Recruiting Cloud career sites. The token is "<host>/<site>", for example
"jpmc.fa.oraclecloud.com/CX_1001"; config may name `host` and `site` separately."""

from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import quote

import httpx

from ..matching import parse_pay
from ..models import Company, JobPosting
from .base import (
    JobList, SourceError, dicts, get_json, host_part, iso_utc, job_items, join_places, number, page_limit,
    remote_from_text, text,
)
from .html import html_to_text

QUERIES = ("software engineer", "site reliability", "devops", "platform engineer", "infrastructure")
PAGE_SIZE = 25
MAX_PER_QUERY = 150


def _site(company: Company) -> tuple[str, str]:
    host, _, site = company.token.partition("/")
    site = text(company.config.get("site")) or site
    if not re.fullmatch(r"[\w-]+", site):
        raise SourceError("this company's board address is missing or not usable")
    return host_part(company.config.get("host") or host), site


class OracleAdapter:
    ats = "oracle"

    async def list_jobs(self, company: Company, http: httpx.AsyncClient) -> list[JobPosting]:
        host, site = _site(company)
        place = text(company.config.get("location", "India")).replace('"', "")
        limit = page_limit(company, MAX_PER_QUERY // PAGE_SIZE) * PAGE_SIZE
        jobs: dict[str, JobPosting] = {}
        truncated = False
        for query in company.config.get("queries") or QUERIES:
            for offset in range(0, limit, PAGE_SIZE):
                finder = (f"findReqs;siteNumber={site},facetsList=NONE,limit={PAGE_SIZE},offset={offset},"
                          f'keyword="{text(query).replace(chr(34), "")}",location="{place}"')
                data = await get_json(http, (
                    f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true"
                    f"&expand=requisitionList.secondaryLocations&finder={quote(finder, safe='=;,')}"
                ))
                found = job_items(data, "items", null_ok=True)
                items = dicts(found[0].get("requisitionList")) if found else []
                for item in items:
                    job = self._parse(item, company, host, site)
                    if job:
                        jobs.setdefault(job.external_id, job)
                if len(items) < PAGE_SIZE:
                    break
            else:
                total = number(found[0].get("TotalJobsCount")) if found else None
                truncated = truncated or total is None or total > limit
        result = JobList(jobs.values())
        result.truncated = truncated
        return result

    def _parse(self, item: dict[str, Any], company: Company, host: str, site: str) -> Optional[JobPosting]:
        external_id, title = text(item.get("Id")), text(item.get("Title"))
        if not external_id or not title:
            return None
        location = join_places([
            text(item.get("PrimaryLocation")), *(text(s.get("Name")) for s in dicts(item.get("secondaryLocations"))),
        ])
        description = html_to_text(item.get("ShortDescriptionStr"))  # a summary, not the whole posting
        return JobPosting(
            ats="oracle",
            company=company.name or company.token,
            company_token=company.token,
            external_id=external_id,
            title=title,
            location=location,
            remote=remote_from_text(location),
            url=f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{quote(external_id, safe='')}",
            description_text=description,
            posted_at=iso_utc(text(item.get("PostedDate"))[:10]),
            pay=parse_pay(description),
        )
