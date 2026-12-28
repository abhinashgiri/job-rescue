"""Ashby public job posting API: https://developers.ashbyhq.com/docs/public-job-posting-api"""

from __future__ import annotations

from typing import Any, Optional

import httpx

from ..matching import parse_pay
from ..models import Company, JobPosting, PayRange
from .base import as_dict, dicts, get_json, iso_utc, job_items, join_places, number, path_part, remote_from_text, text
from .html import html_to_text, tidy

API = "https://api.ashbyhq.com/posting-api/job-board"


def _pay(item: dict[str, Any]) -> Optional[PayRange]:
    compensation = as_dict(item.get("compensation"))
    components = dicts(compensation.get("summaryComponents"))
    for tier in dicts(compensation.get("compensationTiers")):
        components += dicts(tier.get("components"))
    for part in components:
        if text(part.get("compensationType")).lower() != "salary":
            continue  # equity, bonus, commission
        low, high, currency = number(part.get("minValue")), number(part.get("maxValue")), text(part.get("currencyCode")).upper()
        interval = text(part.get("interval")).lower()  # "1 YEAR", "1 MONTH", "1 HOUR"
        period = next((p for p in ("year", "month", "hour") if interval in (p, f"1 {p}")), "")
        if currency and period and (low or high):
            return PayRange(min=low or None, max=high or None, currency=currency, period=period)
    return None


def _place(entry: dict[str, Any]) -> str:
    """The location name, with the country added when only the address states it."""
    name = text(entry.get("location"))
    address = as_dict(entry.get("address"))
    address = as_dict(address.get("postalAddress")) or address
    country = text(address.get("addressCountry"))
    if not name:
        return ", ".join(p for p in (text(address.get("addressLocality")), country) if p)
    if country and name.casefold() == "remote":
        return f"{name} - {country}"
    return name


class AshbyAdapter:
    ats = "ashby"

    async def list_jobs(self, company: Company, http: httpx.AsyncClient) -> list[JobPosting]:
        data = await get_json(http, f"{API}/{path_part(company.token)}", {"includeCompensation": "true"})
        jobs = (self._parse(item, company) for item in job_items(data, "jobs"))
        return [job for job in jobs if job]

    def _parse(self, item: dict[str, Any], company: Company) -> Optional[JobPosting]:
        title, url = text(item.get("title")), text(item.get("jobUrl"))
        # The id is not in the documented field list, but it is the last part of jobUrl.
        external_id = text(item.get("id")) or url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
        if not title or not external_id or item.get("isListed") is False:
            return None
        location = join_places([_place(item), *(_place(p) for p in dicts(item.get("secondaryLocations")))])
        # isRemote is also true for hybrid roles, so workplaceType decides when present.
        remote = {"remote": True, "hybrid": False, "onsite": False}.get(text(item.get("workplaceType")).lower())
        if remote is None:
            remote = item["isRemote"] if isinstance(item.get("isRemote"), bool) else remote_from_text(location)
        plain = item.get("descriptionPlain")
        description = tidy(plain) if isinstance(plain, str) and plain.strip() else html_to_text(item.get("descriptionHtml"))
        summary = text(as_dict(item.get("compensation")).get("compensationTierSummary"))
        return JobPosting(
            ats="ashby",
            company=company.name or company.token,
            company_token=company.token,
            external_id=external_id,
            title=title,
            location=location,
            remote=remote,
            url=url or f"https://jobs.ashbyhq.com/{path_part(company.token)}/{external_id}",
            apply_url=text(item.get("applyUrl")),
            description_text=description,
            department=text(item.get("department")) or text(item.get("team")),
            posted_at=iso_utc(item.get("publishedAt")),
            pay=_pay(item) or parse_pay(summary) or parse_pay(description),
            raw={"employment_type": text(item.get("employmentType")), "team": text(item.get("team")), "compensation": summary},
        )
