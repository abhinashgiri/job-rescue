"""REST API: one router per resource, all under /api."""

from __future__ import annotations

from fastapi import APIRouter

from . import (
    accounts,
    answers,
    applications,
    companies,
    demo_submissions,
    events,
    filters,
    health,
    jobs,
    notifications,
    profile,
    search,
    session,
    settings,
    systemcheck,
    tracks,
)


def build_router() -> APIRouter:
    api = APIRouter(prefix="/api")
    for module in (
        session, health, settings, profile, tracks, filters, companies, search, jobs,
        applications, answers, accounts, demo_submissions, events, notifications,
        systemcheck,
    ):  # fmt: skip
        api.include_router(module.router)
    return api
