"""Amazon's own careers search (amazon.jobs), limited to software and systems jobs in one country."""

from __future__ import annotations

from typing import Any, Optional
from urllib.parse import quote

import httpx

from ..matching import parse_pay
from ..models import Company, JobPosting
from .base import JobList, get_json, iso_utc, job_items, number, page_limit, remote_from_text, text, with_country
from .html import html_to_text

SITE = "https://www.amazon.jobs"
PAGE_SIZE = 100
MAX_JOBS = 600
CATEGORIES = ("software-development", "systems-quality-security-engineering")
_COUNTRY_NAMES = {"IND": "India"}


class AmazonAdapter:
    ats = "amazon"

    async def list_jobs(self, company: Company, http: httpx.AsyncClient) -> list[JobPosting]:
        country = text(company.config.get("country", "IND")).upper()  # three letters, as the site wants it
        query = "".join(f"&category%5B%5D={c}" for c in CATEGORIES)
        jobs: dict[str, JobPosting] = {}
        truncated = False
        for offset in range(0, page_limit(company, MAX_JOBS // PAGE_SIZE) * PAGE_SIZE, PAGE_SIZE):
            url = (f"{SITE}/en/search.json?normalized_country_code%5B%5D={quote(country)}{query}"
                   f"&result_limit={PAGE_SIZE}&offset={offset}&sort=recent")
            data = await get_json(http, url)
            items = job_items(data, "jobs", null_ok=True)
            for item in items:
                job = self._parse(item, company, country)
                if job:
                    jobs[job.external_id] = job
            truncated = len(items) >= PAGE_SIZE and offset + PAGE_SIZE < (number(data.get("hits")) or 0)
            if not truncated:
                break
        result = JobList(jobs.values())
        result.truncated = truncated
        return result

    def _parse(self, item: dict[str, Any], company: Company, country: str) -> Optional[JobPosting]:
        external_id, title = text(item.get("id_icims")) or text(item.get("id")), text(item.get("title"))
        path = text(item.get("job_path"))
        if not external_id or not title:
            return None
        location = text(item.get("normalized_location")) or text(item.get("location"))
        location = with_country(location, _COUNTRY_NAMES.get(country, ""))
        # Preferred qualifications are left out: their years are not a requirement.
        parts = [html_to_text(item.get("description_short"))]
        basic = html_to_text(item.get("basic_qualifications"))
        if basic:
            parts.append(f"Basic qualifications\n{basic}")
        description = "\n\n".join(p for p in parts if p)
        return JobPosting(
            ats="amazon",
            company=company.name,
            company_token=company.token,
            external_id=external_id,
            title=title,
            location=location,
            remote=remote_from_text(location),
            url=SITE + (path if path.startswith("/") else f"/en/jobs/{quote(external_id, safe='')}"),
            description_text=description,
            department=text(item.get("job_category")),
            posted_at=iso_utc(item.get("posted_date")),
            pay=parse_pay(description),
        )
