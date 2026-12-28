"""Atlassian's own careers feed."""

from __future__ import annotations

from typing import Any, Optional

import httpx

from ..matching import parse_pay
from ..models import Company, JobPosting
from .base import SourceError, as_dict, dicts, get_json, join_places, path_part, remote_from_text, text
from .html import html_to_text

FEED = "https://www.atlassian.com/endpoint/careers/listings"


class AtlassianAdapter:
    ats = "atlassian"

    async def list_jobs(self, company: Company, http: httpx.AsyncClient) -> list[JobPosting]:
        data = await get_json(http, FEED)
        if not isinstance(data, list):
            raise SourceError("the job board sent an unexpected answer")
        jobs = (self._parse(item, company) for item in dicts(data))
        return [job for job in jobs if job]

    def _parse(self, item: dict[str, Any], company: Company) -> Optional[JobPosting]:
        external_id, title = text(item.get("id")), text(item.get("title"))
        if not external_id or not title:
            return None
        places = item.get("locations")
        location = join_places(text(p) for p in (places if isinstance(places, list) else [places]))
        parts = [html_to_text(item.get(k)) for k in ("overview", "responsibilities", "qualifications")]
        description = "\n\n".join(p for p in parts if p)
        page = f"https://www.atlassian.com/company/careers/details/{path_part(external_id)}"
        return JobPosting(
            ats="atlassian",
            company=company.name,
            company_token=company.token,
            external_id=external_id,
            title=title,
            location=location,
            remote=remote_from_text(location),
            url=text(as_dict(item.get("portalJobPost")).get("portalUrl")) or page,
            description_text=description,
            department=text(item.get("category")),
            pay=parse_pay(description),
        )
