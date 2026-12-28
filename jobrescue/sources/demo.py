"""Source adapter for the built-in practice board (no network involved)."""

from __future__ import annotations

import re
from typing import Any, Optional

from .. import config
from ..demo.data import DEMO_JOBS
from ..models import Company, JobPosting, PayRange

_LPA_RANGE = re.compile(r"₹\s*(\d+(?:\.\d+)?)\s*[-–]\s*₹?\s*(\d+(?:\.\d+)?)\s*LPA", re.IGNORECASE)
_LAKH = 100_000


def _parse_lpa(text: Optional[str]) -> Optional[PayRange]:
    """Only the "₹32-45 LPA" shape the practice board uses; anything else is None."""
    match = _LPA_RANGE.search(text or "")
    if not match:
        return None
    low, high = (float(part) * _LAKH for part in match.groups())
    return PayRange(min=low, max=high, currency="INR", period="year")


class DemoAdapter:
    ats = "demo"

    async def list_jobs(self, company: Company, http: Any) -> list[JobPosting]:
        base = f"{config.base_url()}/demo/jobs"
        postings = []
        # The "closed" job is listed on purpose, so the agent meets a stale posting.
        for job in DEMO_JOBS:
            description = job["description"]
            if job["pay"]:
                description += f"\n\nCompensation: {job['pay']}"
            postings.append(
                JobPosting(
                    ats="demo",
                    company=job["company"],
                    company_token="practice",
                    external_id=job["slug"],
                    title=job["title"],
                    location=job["location"],
                    remote=job["remote"],
                    url=f"{base}/{job['slug']}",
                    description_text=description,
                    department=job["department"],
                    posted_at=job["posted_at"],
                    updated_at=job["posted_at"],
                    pay=_parse_lpa(job["pay"]),
                )
            )
        return postings


ADAPTER = DemoAdapter()
