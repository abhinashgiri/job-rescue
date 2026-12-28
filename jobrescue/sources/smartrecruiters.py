"""SmartRecruiters Posting API: https://developers.smartrecruiters.com/docs/posting-api

The list endpoint has no descriptions. `list_jobs` returns postings without them, and
the search calls `fill_details` for a small number of matches.
"""

from __future__ import annotations

from typing import Any, Optional

import httpx

from ..matching import parse_pay
from ..models import Company, JobPosting
from .base import JobList, as_dict, country_name, get_json, iso_utc, job_items, page_limit, path_part, text, with_country
from .html import html_to_text

API = "https://api.smartrecruiters.com/v1/companies"
PAGE_SIZE = 100  # documented maximum
MAX_PAGES = 10
SECTIONS = ("companyDescription", "jobDescription", "qualifications", "additionalInformation")


class SmartRecruitersAdapter:
    ats = "smartrecruiters"

    # Large employers list thousands of jobs worldwide, more than MAX_PAGES holds, so the board
    # is asked for one country: config["country"], an ISO code. "" reads every country.
    async def list_jobs(self, company: Company, http: httpx.AsyncClient) -> list[JobPosting]:
        url = f"{API}/{path_part(company.token)}/postings"
        jobs: dict[str, JobPosting] = {}
        country = text(company.config.get("country", "in")).lower()
        params = {"country": country} if country else {}
        offset = 0
        for _ in range(page_limit(company, MAX_PAGES)):
            data = await get_json(http, url, {**params, "limit": PAGE_SIZE, "offset": offset})
            items = job_items(data, "content")
            for item in items:
                job = self._parse(item, company)
                if job:
                    jobs[job.external_id] = job
            offset += len(items)
            total = data.get("totalFound")
            if not items or (offset >= total if isinstance(total, int) else len(items) < PAGE_SIZE):
                return JobList(jobs.values())
        result = JobList(jobs.values())
        result.truncated = True
        return result

    def _parse(self, item: dict[str, Any], company: Company) -> Optional[JobPosting]:
        external_id, title = text(item.get("id")) or text(item.get("uuid")), text(item.get("name"))
        if not external_id or not title or item.get("visibility") == "INTERNAL":
            return None
        place = as_dict(item.get("location"))
        parts = [text(place.get("city")), text(place.get("region")), country_name(place.get("country"))]
        location = text(place.get("fullLocation")) or ", ".join(dict.fromkeys(p for p in parts if p))
        location = with_country(location, place.get("country"))
        remote = place.get("remote") if isinstance(place.get("remote"), bool) else None
        if place.get("hybrid") is True:
            remote = False
        return JobPosting(
            ats="smartrecruiters",
            company=company.name or text(as_dict(item.get("company")).get("name")) or company.token,
            company_token=company.token,
            external_id=external_id,
            title=title,
            location=location,
            remote=remote,
            url=f"https://jobs.smartrecruiters.com/{path_part(company.token)}/{external_id}",
            department=text(as_dict(item.get("department")).get("label")) or text(as_dict(item.get("function")).get("label")),
            posted_at=iso_utc(item.get("releasedDate")),
            raw={
                "uuid": text(item.get("uuid")),
                "job_ad_id": text(item.get("jobAdId")),
                "ref_number": text(item.get("refNumber")),
                "experience_level": text(as_dict(item.get("experienceLevel")).get("id")),
            },
        )

    async def fill_details(self, posting: JobPosting, http: httpx.AsyncClient) -> JobPosting:
        """Add the description, the pay it mentions and the real page/apply links."""
        url = f"{API}/{path_part(posting.company_token)}/postings/{path_part(posting.external_id)}"
        data = as_dict(await get_json(http, url))
        sections = as_dict(as_dict(data.get("jobAd")).get("sections"))
        blocks = []
        for name in SECTIONS:
            section = as_dict(sections.get(name))
            body = html_to_text(section.get("text"))
            if body:
                blocks.append(f"{text(section.get('title'))}\n{body}".strip())
        description = "\n\n".join(blocks)
        return posting.model_copy(update={
            "description_text": description or posting.description_text,
            "url": text(data.get("postingUrl")) or posting.url,
            "apply_url": text(data.get("applyUrl")) or posting.apply_url,
            "pay": posting.pay or parse_pay(description),
        })
