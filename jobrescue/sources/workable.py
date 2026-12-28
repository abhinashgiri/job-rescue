"""Workable's public account widget (apply.workable.com/<account>)."""

from __future__ import annotations

from typing import Any, Optional

import httpx

from ..matching import parse_pay
from ..models import Company, JobPosting
from .base import as_dict, dicts, get_json, iso_utc, job_items, join_places, path_part, remote_from_text, text
from .html import html_to_text

HOST = "https://apply.workable.com"


def _place(entry: dict[str, Any], *keys: str) -> str:
    return ", ".join(dict.fromkeys(p for p in (text(entry.get(k)) for k in keys) if p))


class WorkableAdapter:
    ats = "workable"

    async def list_jobs(self, company: Company, http: httpx.AsyncClient) -> list[JobPosting]:
        data = await get_json(http, f"{HOST}/api/v1/widget/accounts/{path_part(company.token)}")
        jobs = (self._parse(item, company) for item in job_items(data, "jobs"))
        return [job for job in jobs if job]

    def _parse(self, item: dict[str, Any], company: Company) -> Optional[JobPosting]:
        code, title = text(item.get("shortcode")), text(item.get("title"))
        if not code or not title:
            return None
        location = join_places([
            _place(item, "city", "state", "country"),
            *(_place(p, "city", "country") for p in dicts(item.get("locations"))),
        ])
        return JobPosting(
            ats="workable",
            company=company.name or company.token,
            company_token=company.token,
            external_id=code,
            title=title,
            location=location,
            remote=True if item.get("telecommuting") is True else remote_from_text(location),
            url=text(item.get("url")) or f"{HOST}/{path_part(company.token)}/j/{path_part(code)}/",
            apply_url=text(item.get("application_url")),
            department=text(item.get("department")),
            posted_at=iso_utc(text(item.get("published_on"))[:10]),
        )

    async def fill_details(self, posting: JobPosting, http: httpx.AsyncClient) -> JobPosting:
        """The widget has no descriptions; the posting's own page data does."""
        url = f"{HOST}/api/v1/accounts/{path_part(posting.company_token)}/jobs/{path_part(posting.external_id)}"
        data = as_dict(await get_json(http, url))
        parts = [html_to_text(data.get(k)) for k in ("description", "requirements", "benefits")]
        description = "\n\n".join(p for p in parts if p)
        return posting.model_copy(update={
            "description_text": description or posting.description_text,
            "pay": posting.pay or parse_pay(description),
        })
