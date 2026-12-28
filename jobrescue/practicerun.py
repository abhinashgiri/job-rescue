"""One complete practice application in a process and data folder of its own.

The system check runs `python -m jobrescue.practicerun` as a child process. Everything the
real apply code writes (profile, role, job, application, screenshots, browser profile,
practice submission) lands in a temporary JOBRESCUE_HOME that the parent deletes, so the
user's data cannot be touched, not even when the check is killed half-way. The rest is the
real thing: ApplyManager, the tools, Chromium, and the practice board over HTTP.

In: one JSON object on stdin (see `Request`). Out: one line on stdout, RESULT_PREFIX + JSON.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
import sys
from typing import Any, AsyncIterator, Callable, Iterator, Literal, Optional

import uvicorn
from pydantic import BaseModel, Field

from . import config, db, repo
from .models import ACTIVE_STATUSES, Application, Education, Experience, PendingRequest, Profile, Settings

SLUG = "nimbus-backend-engineer"
RESULT_PREFIX = "PRACTICE-RESULT "
RESUME_NAME = "asha-rao-resume.txt"
LOG_LINES = 40

SAMPLE_PROFILE = Profile(
    first_name="Asha",
    last_name="Rao",
    email="asha.rao@example.com",
    phone="+91 98765 43210",
    city="Bengaluru",
    state="Karnataka",
    country="India",
    current_company="Example Systems",
    current_title="Backend Engineer",
    years_experience=5,
    notice_period="30 days",
    current_ctc="INR 25 LPA",
    expected_ctc="INR 35 LPA",
    work_authorization="Indian citizen; authorized to work in India, no sponsorship needed",
    willing_to_relocate="Yes",
    education=[Education(school="Example Institute of Technology", degree="B.Tech", field="Computer Science", end_year=2020)],
    experience=[Experience(company="Example Systems", title="Backend Engineer", start="2020-07", summary="Python services")],
    skills=["Python", "Go", "PostgreSQL", "Kafka"],
    gender="Prefer not to say",
    cover_letter="I enjoy running dependable backend services and would like to do that for shipments.",
)

SAMPLE_RESUME = """Asha Rao
asha.rao@example.com

Backend Engineer, Example Systems, 2020 to present
- Built Python and Go services on PostgreSQL and Kafka
- Shared the on-call rota

B.Tech, Computer Science, Example Institute of Technology, 2020
"""

# (words in the question, answer), first match wins.
_ANSWERS = [
    (("authorized", "authorised", "sponsor"), "Yes"),
    (("worked at", "worked here", "worked for"), "No"),
    (("notice",), "30 days"),
    (("current ctc",), "INR 25 LPA"),
    (("why",), "I enjoy running dependable backend services."),
    (("gender", "disability", "veteran"), "Prefer not to say"),
    (("phone",), "+91 98765 43210"),
    (("location", "city"), "Bengaluru"),
]


class Request(BaseModel):
    kind: Literal["rules", "claude"] = "rules"
    timeout: float = 180
    # For kind "claude" only. The key is the one saved in the app, if any; without it the
    # SDK finds its credential in the environment, as it does for the app.
    model: str = ""
    effort: str = ""
    api_key: str = Field(default="", repr=False)


class Outcome(BaseModel):
    status: Literal["ok", "fail", "skipped"]
    detail: str
    log: list[str] = Field(default_factory=list)  # the run's log, when it failed


# --- a server on a port of its own ---------------------------------------------


class _QuietServer(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield  # Ctrl+C and SIGTERM belong to the process, not to this helper


@contextlib.asynccontextmanager
async def serve_on_loopback(app: Any) -> AsyncIterator[str]:
    """Serve `app` on a free loopback port and point JOBRESCUE_BASE_URL at it. The app's
    lifespan does not run: it would tidy up after, or take over from, a running app."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    url = f"http://127.0.0.1:{sock.getsockname()[1]}"
    server = _QuietServer(uvicorn.Config(
        app, log_level="warning", lifespan="off", timeout_graceful_shutdown=1, proxy_headers=False,
    ))  # fmt: skip
    task = asyncio.create_task(server.serve(sockets=[sock]), name="loopback-server")
    before = os.environ.get("JOBRESCUE_BASE_URL")
    try:
        while not server.started:
            if task.done():
                raise RuntimeError("the local web server did not start")
            await asyncio.sleep(0.02)
        os.environ["JOBRESCUE_BASE_URL"] = url
        yield url
    finally:
        if before is None:
            os.environ.pop("JOBRESCUE_BASE_URL", None)
        else:
            os.environ["JOBRESCUE_BASE_URL"] = before
        server.should_exit = True
        await asyncio.gather(task, return_exceptions=True)
        sock.close()


# --- the run ---------------------------------------------------------------------


def answer_for(pending: PendingRequest) -> str:
    """A fixed answer for whatever the practice form can lead to. Consent is a yes: the
    sample person agrees to the practice board's own notice, and nobody else's."""
    question = f"{pending.field_label} {pending.prompt}".lower()
    wanted = "Yes"
    if not pending.sensitive:
        wanted = next((reply for words, reply in _ANSWERS if any(w in question for w in words)), "Yes")
    if pending.options:
        for test in (str.__eq__, str.startswith):
            for option in pending.options:
                if test(option.lower(), wanted.lower()):
                    return option
        if wanted != "Yes":
            return pending.options[-1]  # where forms put "I do not want to say"
    return wanted


def _seed(request: Request) -> int:
    """The sample person, one role with a resume, and the practice job; returns the job id."""
    from .demo.data import get_job

    job = get_job(SLUG)
    if job is None:
        raise RuntimeError("the practice job is missing from the practice board")
    rules = request.kind == "rules"
    settings = Settings(
        dry_run=not rules, apply_mode="auto", max_agent_steps=60, score_with_claude=False,
        **({"model": request.model} if request.model else {}), **({"effort": request.effort} if request.effort else {}),
    )  # fmt: skip
    config.save_settings(settings)
    config.save_profile(SAMPLE_PROFILE)
    resume = config.resumes_dir() / RESUME_NAME
    resume.write_text(SAMPLE_RESUME, "utf-8")
    ts = db.now()
    with db.session() as conn:
        track_id = conn.execute(
            "INSERT INTO tracks (name, resume_filename, resume_path, resume_text, created_at) VALUES (?,?,?,?,?)",
            ("Backend", RESUME_NAME, str(resume), SAMPLE_RESUME, ts),
        ).lastrowid
        job_id = conn.execute(
            "INSERT INTO jobs (ats, company, company_token, external_id, title, location, url, description_text, "
            "first_seen_at, last_seen_at, track_id, passed_filters) VALUES ('demo',?,'practice',?,?,?,?,?,?,?,?,1)",
            (job["company"], SLUG, job["title"], job["location"], f"{config.base_url()}/demo/jobs/{SLUG}",
             job["description"], ts, ts, track_id),
        ).lastrowid
    assert job_id is not None
    return job_id


async def _drive(manager: Any, application_id: int) -> str:
    """Play the user until the application is over; returns why it was stopped, if it was."""
    while True:
        app = repo.get_application(application_id)
        if app is None or app.status not in ACTIVE_STATUSES:
            return ""
        if app.pending is not None:
            if app.pending.kind == "answer":
                await manager.answer(application_id, answer_for(app.pending))
            elif app.pending.kind == "submit" and not app.dry_run:
                await manager.approve_submit(application_id)
            else:
                await manager.cancel(application_id)
                return "it asked for a step by hand, which the practice form should never need"
        await asyncio.sleep(0.1)


def _submission_problem() -> str:
    """Did the practice board get what the sample person sent? "" when it did."""
    with db.session() as conn:
        rows = conn.execute("SELECT job_slug, fields, files FROM demo_submissions").fetchall()
    if not rows:
        return "nothing arrived at the practice board"
    if len(rows) > 1:
        return f"the practice board received {len(rows)} applications instead of one"
    fields, files = db.loads(rows[0]["fields"], {}), db.loads(rows[0]["files"], [])
    expected = {name: getattr(SAMPLE_PROFILE, name) for name in ("first_name", "last_name", "email")}
    wrong = [name for name, value in expected.items() if fields.get(name) != value]
    if not any(f.get("field") == "resume" and f.get("size") == len(SAMPLE_RESUME.encode()) for f in files):
        wrong.append("resume")
    return f"these did not arrive as entered: {', '.join(wrong)}" if wrong else ""


def _judge(app: Optional[Application], kind: str, stopped: str) -> tuple[bool, str]:
    if app is None:
        return False, "The practice application disappeared."
    steps = f"{app.steps} step{'' if app.steps == 1 else 's'}"
    read = app.input_tokens + app.cache_read_tokens
    tokens = f", {read:,} tokens in and {app.output_tokens:,} out" if kind == "claude" else ""
    wanted = "submitted" if kind == "rules" else "filled_not_submitted"
    if stopped or app.status != wanted:
        reason = stopped or app.error.split(" Details are in ")[0] or app.summary or f"it ended as {app.status}"
        return False, f"The practice application did not finish ({steps}{tokens}): {reason}"
    if kind == "claude":
        return True, f"Claude filled in the practice form without submitting it ({steps}{tokens})."
    problem = _submission_problem()
    if problem:
        return False, f"The practice application said it was submitted, but {problem}."
    return True, f"The practice form was filled in and submitted, and the right answers arrived ({steps})."


def _log_tail() -> list[str]:
    from .apply import runlog

    try:
        return runlog.log_path().read_text("utf-8").splitlines()[-LOG_LINES:]
    except (OSError, ValueError):
        return []


def _rule_model_factory() -> Callable[[], Any]:
    """The stand-in that fills the practice form by fixed rules."""
    from .apply.rulemodel import rule_model_factory

    return rule_model_factory


def _claude_factory(api_key: str) -> Callable[[], Any]:
    from .apply.agent import AnthropicModelClient

    def make() -> Any:
        client = AnthropicModelClient()
        if api_key:
            # Kept out of the environment, which Chromium would inherit.
            import anthropic

            client._client = anthropic.AsyncAnthropic(api_key=api_key)
        return client

    return make


async def run(request: Request, *, browser_factory: Any = None, model_factory: Any = None) -> Outcome:
    """The whole practice application. The caller has set JOBRESCUE_HOME to a throwaway folder."""
    from fastapi import FastAPI

    from .apply.browser import PlaywrightSession
    from .apply.manager import ApplyManager
    from .demo.router import router

    if model_factory is None:
        if request.kind == "claude":
            model_factory = _claude_factory(request.api_key)
        else:
            try:
                model_factory = _rule_model_factory()
            except ImportError:
                return Outcome(status="skipped", detail="stand-in agent not available")
    board = FastAPI()
    board.include_router(router, prefix="" if router.prefix.startswith("/demo") else "/demo")
    async with serve_on_loopback(board):
        job_id = _seed(request)
        manager = ApplyManager(browser_factory=browser_factory or PlaywrightSession, model_factory=model_factory)
        application_id = 0
        stopped = ""
        try:
            async with asyncio.timeout(request.timeout):
                application_id = await manager.start(job_id)
                stopped = await _drive(manager, application_id)
        except TimeoutError:
            stopped = f"it was still going after {request.timeout:.0f} seconds"
        finally:
            await manager.shutdown()
        ok, detail = _judge(repo.get_application(application_id), request.kind, stopped)
    return Outcome(status="ok" if ok else "fail", detail=detail, log=[] if ok else _log_tail())


def main(**fakes: Any) -> None:
    if not os.environ.get("JOBRESCUE_PRACTICE_RUN"):
        sys.exit("This is a part of the system check. Run `python -m jobrescue check` instead.")
    request = Request.model_validate_json(sys.stdin.read())
    outcome = asyncio.run(run(request, **fakes))
    print(RESULT_PREFIX + outcome.model_dump_json(), flush=True)


if __name__ == "__main__":
    main()
