"""Fixtures and stubs shared by the CORE tests (holds no tests of its own)."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from jobrescue import db, repo, services
from jobrescue.models import FitScore, SearchStatus

FAKE_KEY = "sk-test-not-a-real-key-123"


class StubRunner:
    def __init__(self) -> None:
        self.running = False
        self.release: asyncio.Event | None = None
        self.runs = 0
        self.scored: list[int] = []
        self.added: list[tuple] = []
        self.error: Exception | None = None

    def status(self) -> SearchStatus:
        return SearchStatus(running=self.running, phase="fetching" if self.running else "done")

    async def run(self) -> SearchStatus:
        self.runs += 1
        self.running = True
        self.release = asyncio.Event()
        try:
            if self.error:
                raise self.error
            await self.release.wait()
        finally:
            self.running = False
        return self.status()

    async def score_job(self, job_id: int) -> FitScore:
        if self.error:
            raise self.error
        self.scored.append(job_id)
        fit = FitScore(score=81, verdict="good", summary="Fits.")
        with db.session() as conn:
            conn.execute("UPDATE jobs SET fit = ? WHERE id = ?", (db.dumps(fit.model_dump()), job_id))
        return fit

    async def add_job_url(self, url: str, track_id: int | None):
        if self.error:
            raise self.error
        self.added.append((url, track_id))
        return repo.get_job(add_job(title="Added", url=url))


class StubManager:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.error: Exception | None = None
        self.stopped = False

    def _record(self, *call) -> None:
        if self.error:
            raise self.error
        self.calls.append(call)

    async def start(self, job_id, track_id=None, mode=None, origin="user") -> int:
        self._record("start", job_id, track_id, mode)
        return repo.create_application(job_id, track_id, mode or "review", True, origin=origin).id

    async def answer(self, application_id, answer, remember=False) -> None:
        self._record("answer", application_id, answer, remember)
        repo.update_application(application_id, status="running", pending=None)

    async def resume(self, application_id) -> None:
        self._record("resume", application_id)
        repo.update_application(application_id, status="running", pending=None)

    async def approve_submit(self, application_id) -> None:
        self._record("submit", application_id)
        repo.update_application(application_id, status="submitted", pending=None)

    async def cancel(self, application_id) -> None:
        self._record("cancel", application_id)
        repo.update_application(application_id, status="cancelled", pending=None)

    async def focus(self, application_id) -> None:
        self._record("focus", application_id)

    async def shutdown(self) -> None:
        self.stopped = True


def add_job(**fields) -> int:
    ts = db.now()
    row = {
        "ats": "demo", "company": "Acme", "company_token": "acme", "title": "Backend Engineer",
        "url": "http://127.0.0.1:8787/demo/jobs/x", "description_text": "Long text", "first_seen_at": ts,
        "last_seen_at": ts, "passed_filters": 1, **fields,
    }  # fmt: skip
    if isinstance(row.get("fit"), int):
        row["fit"] = db.dumps(FitScore(score=row["fit"], verdict="good", summary="s").model_dump())
    with db.session() as conn:
        n = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        row.setdefault("external_id", f"j{n + 1}")
        columns, marks = ", ".join(row), ", ".join("?" * len(row))
        return conn.execute(f"INSERT INTO jobs ({columns}) VALUES ({marks})", tuple(row.values())).lastrowid


def make_client() -> TestClient:
    from jobrescue.app import create_app

    return TestClient(create_app(), headers={"X-JobRescue": "1"})


@pytest.fixture
def runner():
    stub = StubRunner()
    services.set_search_runner(stub)
    yield stub
    services.set_search_runner(None)


@pytest.fixture
def manager():
    stub = StubManager()
    services.set_apply_manager(stub)
    yield stub
    services.set_apply_manager(None)


@pytest.fixture
def rematches(monkeypatch):
    """Replaces jobrescue.search with a stub module, so other workers' code never runs here."""
    import sys
    import types

    calls: list[str] = []
    module = types.ModuleType("jobrescue.search")
    module.rematch_all = lambda: calls.append("rematch")
    module.ensure_seeded = lambda: calls.append("seed")
    monkeypatch.setitem(sys.modules, "jobrescue.search", module)
    return calls


@pytest.fixture
def client(monkeypatch, runner, manager, rematches):
    monkeypatch.setenv("JOBRESCUE_TESTING", "1")
    with make_client() as c:
        rematches.clear()
        yield c
