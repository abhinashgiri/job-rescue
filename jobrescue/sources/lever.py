"""Lever Postings API: https://github.com/lever/postings-api"""

from __future__ import annotations

from typing import Any, Optional

import httpx

from ..matching import parse_pay
from ..models import Company, JobPosting, PayRange
from .base import (
    SourceError, as_dict, country_name, dicts, get_json, iso_utc, join_places, number, path_part, remote_from_text, text,
)
from .html import html_to_text, tidy

HOSTS = ("https://api.lever.co", "https://api.eu.lever.co")


def _pay(item: dict[str, Any]) -> Optional[PayRange]:
    data = as_dict(item.get("salaryRange"))
    low, high, currency = number(data.get("min")), number(data.get("max")), text(data.get("currency")).upper()
    if not currency or not (low or high):
        return None
    interval = text(data.get("interval")).lower()  # e.g. "per-year-salary", "per-hour-wage"
    period = next((p for p in ("year", "month", "hour") if p in interval), "")
    if not period and interval:
        return None  # weekly, one-time...: not comparable
    return PayRange(min=low or None, max=high or None, currency=currency, period=period or "year")


class LeverAdapter:
    ats = "lever"

    async def list_jobs(self, company: Company, http: httpx.AsyncClient) -> list[JobPosting]:
        path = f"/v0/postings/{path_part(company.token)}"
        try:
            data = await get_json(http, HOSTS[0] + path, {"mode": "json"})
        except SourceError as exc:
            if not exc.not_found:
                raise
            data = await get_json(http, HOSTS[1] + path, {"mode": "json"})  # EU-hosted accounts
        if not isinstance(data, list):
            raise SourceError("the job board sent an unexpected answer")
        jobs = (self._parse(item, company) for item in dicts(data))
        return [job for job in jobs if job]

    def _parse(self, item: dict[str, Any], company: Company) -> Optional[JobPosting]:
        external_id, title = text(item.get("id")), text(item.get("text"))
        if not external_id or not title:
            return None
        categories = as_dict(item.get("categories"))
        others = categories.get("allLocations")
        location = join_places([text(categories.get("location")), *(text(p) for p in (others if isinstance(others, list) else []))])
        workplace = text(item.get("workplaceType")).lower().replace("-", "")
        remote = {"remote": True, "hybrid": False, "onsite": False}.get(workplace, remote_from_text(location))
        country = country_name(item.get("country"))
        # "Remote" alone hides the one fact that matters; Lever gives the country separately.
        if country and (not location or location.casefold() == "remote"):
            location = f"{location} - {country}" if location else country

        parts = [item.get("descriptionPlain") or html_to_text(item.get("description"))]
        for section in dicts(item.get("lists")):
            body = section.get("content")
            parts.append(f"{text(section.get('text'))}\n{html_to_text(f'<ul>{body}</ul>') if isinstance(body, str) else ''}")
        parts.append(item.get("additionalPlain") or html_to_text(item.get("additional")))
        parts.append(item.get("salaryDescriptionPlain") or html_to_text(item.get("salaryDescription")))
        description = tidy("\n\n".join(p for p in parts if isinstance(p, str) and p.strip()))
        url = text(item.get("hostedUrl")) or f"https://jobs.lever.co/{path_part(company.token)}/{external_id}"
        return JobPosting(
            ats="lever",
            company=company.name or company.token,
            company_token=company.token,
            external_id=external_id,
            title=title,
            location=location,
            remote=remote,
            url=url,
            apply_url=text(item.get("applyUrl")) or url.rstrip("/") + "/apply",
            description_text=description,
            department=text(categories.get("department")) or text(categories.get("team")),
            posted_at=iso_utc(item.get("createdAt")),  # epoch ms; sent in practice but not in the README
            pay=_pay(item) or parse_pay(description),
            raw={k: text(v) for k, v in {
                "commitment": categories.get("commitment"), "team": categories.get("team"),
                "workplace": item.get("workplaceType"), "country": item.get("country"),
            }.items()},
        )
