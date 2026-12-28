"""Greenhouse Job Board API: https://docs.greenhouse.io/job-board.html"""

from __future__ import annotations

import re
from typing import Any, Optional

import httpx

from ..matching import parse_pay
from ..models import Company, JobPosting, PayRange
from .base import as_dict, dicts, get_json, iso_utc, job_items, join_places, number, path_part, remote_from_text, text
from .html import escaped_html_to_text

API = "https://boards-api.greenhouse.io/v1/boards"


def _structured_pay(item: dict[str, Any]) -> Optional[PayRange]:
    # Documented for the single-job endpoint only; read here in case the list carries it.
    # The ranges have no period, so it is left to the size of the figure.
    for entry in dicts(item.get("pay_input_ranges")):
        low, high = number(entry.get("min_cents")), number(entry.get("max_cents"))
        currency = text(entry.get("currency_type")).upper()
        if currency and (low or high) and max(low or 0, high or 0) >= 1_500_000:
            return PayRange(min=low / 100 if low else None, max=high / 100 if high else None, currency=currency, period="year")
    return None


def _merge(places: list[str]) -> str:
    """Distinct places, without ones that an earlier one already contains ("India")."""
    kept: list[str] = []
    for place in places:
        if place and not any(re.search(rf"(?<!\w){re.escape(place)}(?!\w)", k, re.I) for k in kept):
            kept.append(place)
    return join_places(kept)


class GreenhouseAdapter:
    ats = "greenhouse"

    async def board_name(self, token: str, http: httpx.AsyncClient) -> str:
        return text(as_dict(await get_json(http, f"{API}/{path_part(token)}")).get("name"))

    async def list_jobs(self, company: Company, http: httpx.AsyncClient) -> list[JobPosting]:
        data = await get_json(http, f"{API}/{path_part(company.token)}/jobs", {"content": "true"})
        jobs = (self._parse(item, company) for item in job_items(data, "jobs"))
        return [job for job in jobs if job]

    def _parse(self, item: dict[str, Any], company: Company) -> Optional[JobPosting]:
        external_id, title = text(item.get("id")), text(item.get("title"))
        if not external_id or not title:
            return None
        offices = [text(o.get("name")) for o in dicts(item.get("offices"))]
        stated = text(as_dict(item.get("location")).get("name"))
        # The stated location is often just "Hybrid" or one of several cities; the offices say the rest.
        location = _merge([stated, *(text(o.get("location")) or text(o.get("name")) for o in dicts(item.get("offices")))])
        description = escaped_html_to_text(item.get("content"))
        departments = [text(d.get("name")) for d in dicts(item.get("departments"))]
        return JobPosting(
            ats="greenhouse",
            company=company.name or text(item.get("company_name")) or company.token,
            company_token=company.token,
            external_id=external_id,
            title=title,
            location=location,
            remote=remote_from_text(stated or location),
            url=text(item.get("absolute_url")) or f"https://boards.greenhouse.io/{path_part(company.token)}/jobs/{external_id}",
            description_text=description,
            department=", ".join(d for d in departments if d),
            posted_at=iso_utc(item.get("first_published")),
            updated_at=iso_utc(item.get("updated_at")),
            pay=_structured_pay(item) or parse_pay(description),
            raw={"requisition_id": text(item.get("requisition_id")), "offices": [o for o in offices if o][:10]},
        )
