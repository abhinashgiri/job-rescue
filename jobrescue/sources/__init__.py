"""Job sources. `ADAPTERS` maps an ATS name to its adapter."""

from __future__ import annotations

import httpx

from ..models import Company, JobPosting
from .amazon import AmazonAdapter
from .ashby import AshbyAdapter
from .atlassian import AtlassianAdapter
from .base import ADAPTERS, SourceAdapter, SourceError
from .eightfold import EightfoldAdapter
from .gem import GemAdapter
from .greenhouse import GreenhouseAdapter
from .lever import LeverAdapter
from .oracle import OracleAdapter
from .recruitee import RecruiteeAdapter
from .smartrecruiters import SmartRecruitersAdapter
from .workable import WorkableAdapter
from .workday import WorkdayAdapter

__all__ = ["ADAPTERS", "SourceAdapter", "SourceError", "system_name", "system_names"]

_NAMES = {
    "smartrecruiters": "SmartRecruiters", "oracle": "Oracle Recruiting", "amazon": "Amazon jobs",
    "atlassian": "Atlassian careers", "demo": "Practice board",
}


def system_name(ats: str) -> str:
    """What people call the system (static/js/format.js has the same names)."""
    return _NAMES.get(ats, ats.title())


def system_names() -> list[str]:
    """Every real system this app can read."""
    return [system_name(ats) for ats in ADAPTERS if ats != "demo"]


class _DemoProxy:
    """The practice board's adapter, imported on first use so this package never depends on it."""

    ats = "demo"

    async def list_jobs(self, company: Company, http: httpx.AsyncClient) -> list[JobPosting]:
        try:
            from .demo import DemoAdapter
        except Exception as exc:
            raise SourceError("the practice board is not available") from exc
        return await DemoAdapter().list_jobs(company, http)


for _adapter in (
    GreenhouseAdapter(), LeverAdapter(), AshbyAdapter(), SmartRecruitersAdapter(), WorkableAdapter(), RecruiteeAdapter(),
    WorkdayAdapter(), EightfoldAdapter(), OracleAdapter(), AmazonAdapter(), AtlassianAdapter(), GemAdapter(), _DemoProxy(),
):
    ADAPTERS[_adapter.ats] = _adapter
