"""Recruitee career sites (<company>.recruitee.com)."""

from __future__ import annotations

from typing import Any, Optional

import httpx

from ..matching import parse_pay
from ..models import Company, JobPosting
from .base import get_json, host_part, iso_utc, job_items, remote_from_text, text, with_country
from .html import html_to_text


class RecruiteeAdapter:
    ats = "recruitee"

    async def list_jobs(self, company: Company, http: httpx.AsyncClient) -> list[JobPosting]:
        data = await get_json(http, f"https://{host_part(company.token + '.recruitee.com')}/api/offers/")
        jobs = (self._parse(item, company) for item in job_items(data, "offers"))
        return [job for job in jobs if job]

    def _parse(self, item: dict[str, Any], company: Company) -> Optional[JobPosting]:
        external_id, title = text(item.get("id")), text(item.get("title"))
        if not external_id or not title:
            return None
        location = with_country(text(item.get("location")), item.get("country"))
        parts = [html_to_text(item.get(k)) for k in ("description", "requirements")]
        description = "\n\n".join(p for p in parts if p)
        slug = text(item.get("slug"))
        base = f"https://{company.token}.recruitee.com"
        return JobPosting(
            ats="recruitee",
            company=company.name or company.token,
            company_token=company.token,
            external_id=external_id,
            title=title,
            location=location,
            remote=item["remote"] if isinstance(item.get("remote"), bool) else remote_from_text(location),
            url=text(item.get("careers_url")) or (f"{base}/o/{slug}" if slug else f"{base}/"),
            apply_url=text(item.get("careers_apply_url")),
            description_text=description,
            department=text(item.get("department")),
            posted_at=iso_utc(item.get("published_at")),
            pay=parse_pay(description),
            raw={"slug": slug},
        )
