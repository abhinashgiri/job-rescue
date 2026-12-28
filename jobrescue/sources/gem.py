"""Gem job boards (jobs.gem.com/<company>)."""

from __future__ import annotations

from typing import Any, Optional

import httpx

from ..matching import parse_pay
from ..models import Company, JobPosting
from .base import SourceError, as_dict, dicts, get_json, iso_utc, join_places, path_part, remote_from_text, text
from .html import html_to_text, tidy

API = "https://api.gem.com/job_board/v0"


def _name(value: Any) -> str:
    return text(value) or text(as_dict(value).get("name"))


class GemAdapter:
    ats = "gem"

    async def list_jobs(self, company: Company, http: httpx.AsyncClient) -> list[JobPosting]:
        data = await get_json(http, f"{API}/{path_part(company.token)}/job_posts/")
        if not isinstance(data, list):
            raise SourceError("the job board sent an unexpected answer")
        jobs = (self._parse(item, company) for item in dicts(data))
        return [job for job in jobs if job]

    def _parse(self, item: dict[str, Any], company: Company) -> Optional[JobPosting]:
        external_id, title = text(item.get("id")), text(item.get("title"))
        if not external_id or not title:
            return None
        offices = (text(o.get("name")) or _name(o.get("location")) for o in dicts(item.get("offices")))
        location = join_places([_name(item.get("location")), *offices])
        plain = item.get("content_plain")
        description = tidy(plain) if isinstance(plain, str) and plain.strip() else html_to_text(item.get("content"))
        return JobPosting(
            ats="gem",
            company=company.name or company.token,
            company_token=company.token,
            external_id=external_id,
            title=title,
            location=location,
            remote=remote_from_text(location),
            url=text(item.get("absolute_url")) or f"https://jobs.gem.com/{path_part(company.token)}/{path_part(external_id)}",
            description_text=description,
            department=", ".join(n for n in (_name(d) for d in dicts(item.get("departments"))) if n),
            posted_at=iso_utc(item.get("first_published_at")) or iso_utc(item.get("created_at")),
            updated_at=iso_utc(item.get("updated_at")),
            pay=parse_pay(description),
        )
