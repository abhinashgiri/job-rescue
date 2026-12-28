"""Job sources. `ADAPTERS` maps an ATS name to its adapter."""

from __future__ import annotations

import httpx

from ..models import Company, JobPosting
from .ashby import AshbyAdapter
from .base import ADAPTERS, SourceAdapter, SourceError
from .greenhouse import GreenhouseAdapter
from .lever import LeverAdapter
from .smartrecruiters import SmartRecruitersAdapter

__all__ = ["ADAPTERS", "SourceAdapter", "SourceError"]


class _DemoProxy:
    """The practice board's adapter, imported on first use so this package never depends on it."""

    ats = "demo"

    async def list_jobs(self, company: Company, http: httpx.AsyncClient) -> list[JobPosting]:
        try:
            from .demo import DemoAdapter
        except Exception as exc:
            raise SourceError("the practice board is not available") from exc
        return await DemoAdapter().list_jobs(company, http)


for _adapter in (GreenhouseAdapter(), LeverAdapter(), AshbyAdapter(), SmartRecruitersAdapter(), _DemoProxy()):
    ADAPTERS[_adapter.ats] = _adapter
