"""The system check: the app tries out each of its parts on the machine it runs on.

Three ways in: the Setup screen (api/systemcheck.py), `python -m jobrescue check`, and once
after a server start (JOBRESCUE_STARTUP_CHECK=1), whose result goes to the host's log.

Checks are independent: each has its own time limit, and one that breaks is reported and
the next one runs. A `detail` is one plain line and passes `clean()`: it never holds a
secret, the user's contact details or page text. The practice applications run in a child
process with a data folder of their own (practicerun.py), so they never touch the user's.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.metadata
import logging
import os
import re
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from secrets import token_hex, token_urlsafe
from typing import Any, AsyncIterator, Awaitable, Callable, Iterable, Optional

import httpx
from pydantic import BaseModel, ValidationError

from . import config, db, events, llm, practicerun, repo, services
from .models import ACTIVE_STATUSES, CheckResult, CheckStatus, Company, SystemCheckOptions, SystemCheckReport

log = logging.getLogger(__name__)

KV_KEY = "system_check"
STARTUP_DELAY = 20.0
LOW_DISK = 500 * 1024 * 1024
MAX_DETAIL = 300

SOURCE_TIMEOUT = 20.0
SOURCES_TIMEOUT = 30.0  # all boards together
SOURCES_AT_ONCE = 6
BROWSER_TIMEOUT = 90.0
PRACTICE_TIMEOUT = 180.0
CLAUDE_PRACTICE_TIMEOUT = 600.0
CHILD_GRACE = 30.0  # for the child to close its browser and report a timeout itself

Found = tuple[CheckStatus, str]


class Busy(RuntimeError):
    """A system check is already running."""


class Skip(Exception):
    """This check cannot run now; the message says why."""


class Failed(Exception):
    """This check found a problem; the message is written for the user."""


@dataclass
class Context:
    options: SystemCheckOptions
    # The command line runs next to, not inside, the app: it must not create an ApplyManager,
    # which marks every unfinished application as interrupted.
    standalone: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


@dataclass
class Check:
    id: str
    title: str
    timeout: float
    run: Callable[[Context], Awaitable[Found]]
    late: Optional[Found] = None  # the result when its time runs out; None = it failed


# --- what may be written into a report -------------------------------------------

_API_KEY = re.compile(r"sk-ant-[\w-]+")
_UNPRINTABLE = re.compile(r"[^\x20-\x7e\u00a0-\u2027\u202f-\ud7ff\ue000-\uffff]")  # control characters, escapes, lone surrogates
MASK = "•••"


def _private_values() -> list[str]:
    values = [config.server_password(), config.vnc_password()]
    values += [os.environ.get(name, "") for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")]
    for read in (
        lambda: [config.get_secret(config.API_KEY_SECRET) or ""],
        lambda: [
            getattr(config.get_profile(), name)
            for name in ("email", "phone", "address_line", "full_name", "linkedin_url", "github_url", "portfolio_url")
        ],
    ):
        try:
            values += read()
        except Exception:
            pass  # a broken store has nothing to leak
    return sorted({v for v in values if len(v) >= 5}, key=len, reverse=True)


def clean(text: str, private: Optional[Iterable[str]] = None) -> str:
    """The first line of `text`, short, printable and without anything private."""
    line = next((part.strip() for part in text.splitlines() if part.strip()), "")
    for value in _private_values() if private is None else private:
        line = line.replace(value, MASK)
    line = _UNPRINTABLE.sub("", _API_KEY.sub(MASK, line))
    return line if len(line) <= MAX_DETAIL else line[: MAX_DETAIL - 1] + "…"


def _reason(exc: BaseException) -> str:
    text = clean(str(exc))
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


# --- data, secrets, setup ------------------------------------------------------------


def _data() -> Found:
    try:
        folder = config.data_dir()
        with tempfile.NamedTemporaryFile(dir=folder, prefix=".system-check-") as probe:
            probe.write(b"ok")
            probe.flush()
    except OSError as exc:
        return "fail", f"The data folder cannot be written to ({exc.strerror or type(exc).__name__})."
    try:
        conn = db.connect()
        try:
            conn.execute("SELECT COUNT(*) FROM kv").fetchone()
            conn.execute("BEGIN IMMEDIATE")  # a real write lock, given back unused
            conn.rollback()
        finally:
            conn.close()
    except Exception as exc:
        return "fail", f"The database could not be opened for writing ({_reason(exc)})."
    free = shutil.disk_usage(folder).free
    if free < LOW_DISK:
        return "warn", f"Works, but only {free // (1024 * 1024)} MB of disk space is free."
    return "ok", f"The data folder and the database can be written to; {free / 1024**3:.1f} GB free."


def _secrets() -> Found:
    name, value = f"system_check:{token_hex(8)}", token_urlsafe(16)
    try:
        config.set_secret(name, value)
        same = config.get_secret(name) == value
    finally:
        config.delete_secret(name)
    if not same:
        return "fail", "A test secret did not come back as it was stored."
    if config.get_secret(name) is not None:
        return "fail", "A test secret could not be deleted again."
    where = "the system keychain" if config._keyring() is not None else "a file only this account can read"
    return "ok", f"Stored, read and deleted a test secret in {where}."


def _profile() -> Found:
    missing = [] if config.get_profile().is_minimal() else ["your first name and email in Profile"]
    tracks = repo.list_tracks()
    usable = [t for t in tracks if t.has_resume and Path(t.resume_path).is_file()]
    if not usable:
        lost = any(t.has_resume for t in tracks)
        missing.append("the resume file of a role (upload it again)" if lost else "a role with a resume")
    if missing:
        return "warn", f"Still missing: {' and '.join(missing)}."
    return "ok", f"The profile is filled in, and {len(usable)} of {len(tracks)} roles have a resume."


_CREDENTIALS = {
    "saved": "Using the API key saved in the app.",
    "environment": "Using the credential from the environment (ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN).",
    "profile": "Using the `ant auth login` sign-in.",
}


def _credential() -> Found:
    source = config.credential_source()
    if not source:
        return "warn", "No Claude credential found, so Claude cannot fill in or score anything."
    return "ok", _CREDENTIALS.get(source, f"Using a credential from: {source}.")


def _blocking(work: Callable[[], Found]) -> Callable[[Context], Awaitable[Found]]:
    async def run(_: Context) -> Found:
        return await asyncio.to_thread(work)

    return run


# --- Claude ------------------------------------------------------------------------------


class _Probe(BaseModel):
    word: str
    number: int


async def _claude_call(_: Context) -> Found:
    ok, detail = await llm.ping()
    if not ok:
        return "fail", detail
    try:
        await llm.structured(
            system="Return exactly what is asked for.",
            user="Return the word ready and the number 7.",
            schema=_Probe,
            max_tokens=1000,
            effort_override="low",
        )
    except llm.LLMError as exc:
        more = f" ({exc.detail})" if exc.detail else ""
        return "fail", f"{detail} But structured output, used for fit scores, failed: {exc.user_message}{more}"
    return "ok", f"{detail} Structured output works too. This used a few tokens."


# --- job boards ------------------------------------------------------------------------------

# Where each board's answer keeps its jobs, to name what is missing from an odd one.
_LIST_FIELDS = {
    "greenhouse": "jobs", "ashby": "jobs", "smartrecruiters": "content", "workable": "jobs", "recruitee": "offers",
    "workday": "jobPostings", "eightfold": "positions", "amazon": "jobs",
}
# Systems whose full reading takes many spaced requests. The check asks for one page of one
# search, so running out of time says little about the real search.
_MANY_PAGES = ("workday", "eightfold", "oracle", "amazon", "smartrecruiters")
_SEARCHED = ("workday", "eightfold", "oracle")  # read through search terms (config["queries"])
_LATE = "Timed out (the full search may still work)."
_FIELD_NAME = re.compile(r"[A-Za-z_][\w-]{0,40}")


def _field_names(value: Any) -> str:
    names = [k for k in value if isinstance(k, str) and _FIELD_NAME.fullmatch(k)] if isinstance(value, dict) else []
    return ", ".join(names[:8])


class _Watch:
    """Remembers the board's last answer: its HTTP status, and the shape (never the content)
    of its JSON, because an adapter only says that an answer was unexpected."""

    def __init__(self, ats: str) -> None:
        self.list_field = _LIST_FIELDS.get(ats, "")
        self.status = 0
        self.answer = ""
        self.listed = 0
        self.item = ""

    async def __call__(self, response: httpx.Response) -> None:
        if response.has_redirect_location:
            return
        self.status = response.status_code
        if response.status_code != 200 or "json" not in response.headers.get("content-type", ""):
            return
        await response.aread()
        try:
            payload = response.json()
        except ValueError:
            return
        if isinstance(payload, dict):
            have = _field_names(payload) or "nothing readable"
            missing = self.list_field and self.list_field not in payload
            self.answer = f"the field '{self.list_field}' is missing; it has: {have}" if missing else f"it has: {have}"
        elif not self.answer:
            self.answer = "it is a list" if isinstance(payload, list) else "it is neither a list nor an object"
        lists = [payload] if isinstance(payload, list) else [payload.get(self.list_field)] if isinstance(payload, dict) else []
        for items in lists:
            if isinstance(items, list) and len(items) > self.listed:
                self.listed, self.item = len(items), _field_names(items[0])


def _missing_field(exc: BaseException) -> str:
    """The field an adapter tripped over, when a KeyError or a validation error says so."""
    current: Optional[BaseException] = exc
    while current is not None:
        if isinstance(current, KeyError) and current.args and _FIELD_NAME.fullmatch(str(current.args[0])):
            return str(current.args[0])
        if isinstance(current, ValidationError):
            return ".".join(str(part) for part in current.errors()[0]["loc"])
        current = current.__cause__ or current.__context__
    return ""


_BLOCKED = (401, 403, 429)


def _source_problem(exc: Exception, watch: _Watch) -> Found:
    message = clean(str(getattr(exc, "message", "") or exc))
    if getattr(exc, "not_found", False):
        return "warn", "The board system answers, but it has no board with this name."
    if watch.status in _BLOCKED:
        return "fail", f"The job board blocked the request (HTTP {watch.status})."
    if watch.status == 200 and (field_name := _missing_field(exc)):
        return "fail", f"The answer has an unexpected shape: the field '{field_name}' is missing or wrong."
    if watch.status == 200 and watch.answer:
        return "fail", f"The answer could not be read ({message}): {watch.answer}."
    from .sources import SourceError

    return "fail", f"{message[:1].upper()}{message[1:]}." if isinstance(exc, SourceError) else _reason(exc)


def _sample(company: Company) -> Company:
    """The company, set up to be read as briefly as its system allows. Never stored."""
    if company.ats not in _MANY_PAGES:
        return company
    settings = {**company.config, "max_pages": 1}
    if company.ats in _SEARCHED:
        given = settings.get("queries")
        settings["queries"] = given[:1] if isinstance(given, list) and given else ["software engineer"]
    return company.model_copy(update={"config": settings})


def _source_check(company: Company, timeout: float) -> Callable[[Context], Awaitable[Found]]:
    async def run(_: Context) -> Found:
        from .sources import ADAPTERS
        from .sources.base import USER_AGENT

        who = f"{company.name}: "
        adapter = ADAPTERS.get(company.ats)
        if adapter is None:
            return "fail", f"{who}there is no adapter for this board system."
        brief = company.ats in _MANY_PAGES
        watch = _Watch(company.ats)
        hooks = {"response": [watch]}
        try:
            async with asyncio.timeout(timeout - 1), httpx.AsyncClient(
                timeout=timeout, headers={"User-Agent": USER_AGENT}, follow_redirects=True, event_hooks=hooks
            ) as http:
                jobs = await adapter.list_jobs(_sample(company), http)
        except TimeoutError:
            if watch.status in _BLOCKED:  # an adapter waits and tries again after HTTP 429
                return "fail", f"{who}The job board blocked the request (HTTP {watch.status})."
            if brief:
                return "warn", who + _LATE
            return "fail", f"{who}The job board took too long to answer."
        except Exception as exc:
            status, detail = _source_problem(exc, watch)
            return status, who + detail
        if not jobs and watch.listed:
            return "fail", f"{who}the board listed {watch.listed} jobs, but none could be read. A job has: {watch.item}."
        if not jobs:
            return "warn", f"{who}the board answered, but lists no open jobs{' for one short search' if brief else ''}."
        texts = sum(bool(j.description_text) for j in jobs)
        places = sum(bool(j.location) for j in jobs)
        return "ok", f"{who}{len(jobs)} jobs read ({texts} with a description, {places} with a place){', from one page' if brief else ''}."

    return run


# Not board systems: a board still to be found, and companies without a public feed.
NO_BOARD = ("auto", "manual")


def pick_companies(companies: list[Company]) -> list[Company]:
    """One enabled company per board system: the one read most recently, else the first."""
    best: dict[str, Company] = {}
    for company in companies:
        if company.enabled and company.ats not in NO_BOARD and (company.ats not in best or company.last_ok_at > best[company.ats].last_ok_at):
            best[company.ats] = company
    return [best[ats] for ats in sorted(best)]


def _source_checks() -> list[Check]:
    from .sources import system_name

    # The practice board needs no network, so it is always there and must always pass.
    practice = Company(name="Practice board", ats="demo", token="practice", source="demo")
    chosen = [practice] + [c for c in pick_companies(repo.list_companies()) if c.ats != "demo"]
    return [
        Check(f"source-{c.ats}", f"Job board: {system_name(c.ats)}", SOURCE_TIMEOUT,
              _source_check(c, SOURCE_TIMEOUT), late=None if c is practice else ("warn", f"{c.name}: {_LATE}"))
        for c in chosen
    ]  # fmt: skip


# --- browser ------------------------------------------------------------------------------------


def _browser_installed() -> Found:
    from .api.health import playwright_ready

    try:
        version = importlib.metadata.version("playwright")
    except importlib.metadata.PackageNotFoundError:
        return "fail", "Playwright, the browser driver, is not installed."
    if not playwright_ready():
        return "fail", "Playwright is installed, but its Chromium is not."
    return "ok", f"Playwright {version} and its Chromium are installed."


def _active_application() -> bool:
    marks = ",".join("?" * len(ACTIVE_STATUSES))
    with db.session() as conn:
        return conn.execute(f"SELECT 1 FROM applications WHERE status IN ({marks})", ACTIVE_STATUSES).fetchone() is not None


@contextlib.asynccontextmanager
async def _browser_turn(ctx: Context) -> AsyncIterator[None]:
    """The browser, for this check alone: holds the lock that makes real applications wait
    for each other. Never waits for one, because a person may be in the middle of it."""
    busy = Skip("An application is running, and only one thing can use the browser at a time.")
    if _active_application():
        raise busy
    lock = ctx.lock
    if not ctx.standalone:
        lock = getattr(services.get_apply_manager(), "_turn", None)
        if not isinstance(lock, asyncio.Lock):
            raise Skip("The browser could not be reserved, so it was left alone.")
    if lock.locked():
        raise busy
    async with lock:
        yield


_LAUNCH_CLUES = re.compile(
    r"error while loading shared libraries.*|cannot open shared object.*|Host system is missing dependencies.*"
    r"|Missing X server.*|cannot open display.*|No usable sandbox.*|[^\n]*running as root without --no-sandbox[^\n]*"
    r"|Permission denied.*|No space left on device.*",
    re.I,
)


def _launch_reason(exc: BaseException) -> str:
    """Playwright's first line often only says that the browser closed; the reason is in the
    launch log below it, which browser.py leaves out but keeps as the exception's context."""
    message = clean(str(exc))
    cause = exc.__cause__ or exc.__context__
    clue = _LAUNCH_CLUES.search(str(cause)) if cause is not None else None
    if clue and clean(clue.group()) not in message:
        return f"{message} ({clean(clue.group())})"
    return message or type(exc).__name__


FORM_FIELDS = ("First name", "Last name", "Email", "Phone", "Resume")


def _session() -> Any:
    from .apply.browser import PlaywrightSession

    return PlaywrightSession()


async def _browser_launch(ctx: Context) -> Found:
    async with _browser_turn(ctx):
        browser = _session()
        what = "The browser did not start"
        try:
            await browser.start()
            what = "The browser started, but the practice job page did not open"
            page = f"{config.base_url()}/demo/jobs/{practicerun.SLUG}"
            await browser.goto(page)
            await browser.goto(f"{page}/apply")
            what = "The browser started, but the page could not be read"
            labels = [el.label.lower() for el in (await browser.snapshot()).elements]
            missing = [name for name in FORM_FIELDS if not any(name.lower() in label for label in labels)]
            if missing:
                return "fail", f"The practice form opened, but these fields were not found: {', '.join(missing)}."
            what = "The browser works, but could not take a screenshot"
            with tempfile.TemporaryDirectory(prefix="jobrescue-check-") as folder:
                shot = Path(folder) / "page.png"
                await browser.screenshot(shot)
                if not shot.is_file() or not shot.stat().st_size:
                    return "fail", f"{what}."
        except Exception as exc:
            raise Failed(f"{what}: {_launch_reason(exc)}") from exc
        finally:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(browser.close(), 15)
    return "ok", "Chromium started, opened the practice form, read its fields and took a screenshot."


def _browser_view() -> Found:
    from . import browserview

    status = browserview.status()
    if not status["enabled"]:
        return "warn", "The browser view is switched off, so you cannot step in when a site needs you."
    if not status["running"]:
        return "fail", "The screen server of the browser view does not answer."
    if not config.vnc_password():
        return "fail", "The browser view has no password, so it cannot be opened."
    return "ok", "The browser view is running and has its password."


# --- practice applications --------------------------------------------------------------------------


def practice_command() -> list[str]:
    return [sys.executable, "-m", "jobrescue.practicerun"]


_CHILD_SETTINGS = ("JOBRESCUE_MODE", "JOBRESCUE_CHROMIUM_NO_SANDBOX")


def practice_env(home: str, with_credential: bool) -> dict[str, str]:
    """The environment of a practice application: its own data folder, and none of the app's
    secrets. Chromium inherits it, so nothing is passed on that the run does not need."""
    env = {
        name: value for name, value in os.environ.items()
        if (not name.startswith("JOBRESCUE_") or name in _CHILD_SETTINGS)
        and (with_credential or not name.startswith("ANTHROPIC_"))
    }  # fmt: skip
    root = str(Path(__file__).resolve().parent.parent)
    env["PYTHONPATH"] = os.pathsep.join(p for p in (root, env.get("PYTHONPATH", "")) if p)
    env.update(JOBRESCUE_HOME=home, JOBRESCUE_NO_KEYRING="1", JOBRESCUE_PRACTICE_RUN="1")
    return env


def _practice_request(kind: str) -> practicerun.Request:
    if kind != "claude":
        return practicerun.Request(kind="rules", timeout=PRACTICE_TIMEOUT)
    settings = config.get_settings()
    return practicerun.Request(
        kind="claude", timeout=CLAUDE_PRACTICE_TIMEOUT, model=settings.model, effort=settings.effort,
        api_key=config.get_secret(config.API_KEY_SECRET) or "",
    )  # fmt: skip


async def _stop(process: asyncio.subprocess.Process) -> None:
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            process.kill()  # Playwright's driver notices, and closes the browser it started
        await process.wait()


def _outcome(stdout: bytes, stderr: bytes, code: Optional[int]) -> practicerun.Outcome:
    for line in reversed(stdout.decode("utf-8", "replace").splitlines()):
        if line.startswith(practicerun.RESULT_PREFIX):
            return practicerun.Outcome.model_validate_json(line.removeprefix(practicerun.RESULT_PREFIX))
    last = next((x for x in reversed(stderr.decode("utf-8", "replace").splitlines()) if x.strip()), "no message")
    raise Failed(f"The practice application stopped with code {code}: {clean(last)}")


def _practice(kind: str) -> Callable[[Context], Awaitable[Found]]:
    async def run(ctx: Context) -> Found:
        async with _browser_turn(ctx):
            request = _practice_request(kind)
            with tempfile.TemporaryDirectory(prefix="jobrescue-check-", ignore_cleanup_errors=True) as home:
                process = await asyncio.create_subprocess_exec(
                    *practice_command(), cwd=home, env=practice_env(home, kind == "claude"),
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                )  # fmt: skip
                try:
                    out, err = await process.communicate(request.model_dump_json().encode())
                finally:
                    await _stop(process)
        outcome = _outcome(out, err, process.returncode)
        private = _private_values()
        for line in outcome.log:  # sample data only, but it is shown outside, so treat it alike
            log.warning("practice application: %s", clean(line, private))
        return outcome.status, outcome.detail

    return run


# --- the runner ---------------------------------------------------------------------------------------


def plan(options: SystemCheckOptions) -> list[list[Check]]:
    """Stages in order; the checks inside one stage run side by side. The job boards are not
    here: which ones there are is only read when their turn comes."""
    alone = [
        Check("data", "Data folder and database", 20, _blocking(_data)),
        Check("secrets", "Password store", 20, _blocking(_secrets)),
        Check("profile", "Profile and roles", 20, _blocking(_profile)),
        Check("claude-credential", "Claude credential", 20, _blocking(_credential)),
    ]
    if options.include_claude:
        alone.append(Check("claude-call", "Claude answers", 120, _claude_call))
    stages = [[check] for check in alone]
    if options.include_sources:
        stages.append([])  # filled by run()
    browser = [Check("browser-installed", "Browser installed", 20, _blocking(_browser_installed))]
    if options.include_browser:
        browser.append(Check("browser-launch", "Browser opens a page", BROWSER_TIMEOUT, _browser_launch))
    if config.server_mode():
        browser.append(Check("browser-view", "Browser view", 20, _blocking(_browser_view)))
    if options.include_browser:
        browser.append(
            Check("practice-run", "Practice application, without Claude", PRACTICE_TIMEOUT + CHILD_GRACE, _practice("rules"))
        )
        if options.include_claude:
            browser.append(
                Check("practice-run-claude", "Practice application, by Claude", CLAUDE_PRACTICE_TIMEOUT + CHILD_GRACE,
                      _practice("claude"))
            )  # fmt: skip
    return stages + [[check] for check in browser]


async def _one(check: Check, ctx: Context, deadline: Optional[float] = None) -> CheckResult:
    began = time.monotonic()
    limit = check.timeout if deadline is None else min(check.timeout, deadline - began)
    status: CheckStatus
    try:
        if limit <= 0:
            raise Skip("There was no time left for this one.")
        async with asyncio.timeout(limit):
            status, detail = await check.run(ctx)
    except Skip as exc:
        status, detail = "skipped", str(exc)
    except TimeoutError:
        status, detail = check.late or ("fail", f"No result after {limit:.0f} seconds.")
    except (Failed, services.ServiceUnavailable) as exc:
        status, detail = "fail", str(exc)
    except Exception as exc:
        log.exception("system check %s broke", check.id)
        status, detail = "fail", f"The check itself broke ({_reason(exc)})."
    try:
        detail = clean(detail)
    except Exception:
        detail = "The result could not be shown."
    return CheckResult(id=check.id, title=check.title, status=status, detail=detail, seconds=round(time.monotonic() - began, 2))


def _overall(checks: list[CheckResult]) -> Any:
    found = {c.status for c in checks}
    return "fail" if "fail" in found else "warn" if "warn" in found else "ok" if found else ""


_report: Optional[SystemCheckReport] = None  # only while a check runs in this process
_task: Optional[asyncio.Task[None]] = None


def running() -> bool:
    return _report is not None


def latest() -> SystemCheckReport:
    """The check that is running, else the last one stored (by this process or another)."""
    if _report is not None:
        return _report.model_copy(deep=True)
    try:
        report = SystemCheckReport.model_validate(db.kv_get(KV_KEY, {}) or {})
    except ValidationError:
        return SystemCheckReport()
    if report.running:
        report.running, report.interrupted = False, True
    return report


def _save(report: SystemCheckReport) -> None:
    # After every check, so that a crash in the middle (Chromium can use up a small server's
    # memory) still leaves a trace of how far it came.
    try:
        db.kv_set(KV_KEY, report.model_dump())
    except Exception as exc:
        log.warning("the system check's result could not be saved (%s)", type(exc).__name__)


OnResult = Callable[[CheckResult], None]


async def run(
    options: SystemCheckOptions,
    *,
    standalone: bool = False,
    on_result: Optional[OnResult] = None,
    first: Iterable[CheckResult] = (),
) -> SystemCheckReport:
    """Run every check that `options` asks for. Raises Busy when a check is already running."""
    global _report
    if _report is not None:
        raise Busy("A system check is already running.")
    report = _report = SystemCheckReport(running=True, started_at=db.now(), options=options)
    ctx = Context(options=options, standalone=standalone)

    def finished(result: CheckResult) -> None:
        report.checks.append(result)
        report.status = _overall(report.checks)
        _save(report)
        events.publish("system-check", {"id": result.id, "status": result.status})
        if on_result is not None:
            on_result(result)

    try:
        for result in first:
            finished(result)
        for stage in plan(options):
            deadline = None
            if not stage:
                deadline = time.monotonic() + SOURCES_TIMEOUT
                try:
                    stage = await asyncio.to_thread(_source_checks)
                except Exception as exc:
                    finished(CheckResult(id="sources", title="Job boards", status="fail",
                                         detail=f"The company list could not be read ({_reason(exc)})."))  # fmt: skip
                    continue
            report.current = stage[0].title if len(stage) == 1 else "Job boards"
            _save(report)
            gate = asyncio.Semaphore(SOURCES_AT_ONCE)

            async def gated(check: Check) -> CheckResult:
                async with gate:
                    return await _one(check, ctx, deadline)

            tasks = [asyncio.create_task(gated(check), name=f"check-{check.id}") for check in stage]
            try:
                for next_done in asyncio.as_completed(tasks):
                    finished(await next_done)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        return report
    except asyncio.CancelledError:
        report.interrupted = True
        raise
    finally:
        report.running, report.current, report.finished_at = False, "", db.now()
        _save(report)
        _report = None
        events.publish("system-check", {"status": "done"})


async def _in_background(options: SystemCheckOptions) -> None:
    try:
        await run(options)
    except Busy:
        pass
    except Exception:
        log.exception("the system check stopped early")


async def start(options: SystemCheckOptions) -> SystemCheckReport:
    """Start a check in the background; returns the report so far."""
    global _task
    if _report is not None or (_task is not None and not _task.done()):
        raise Busy("A system check is already running.")
    _task = asyncio.create_task(_in_background(options), name="system-check")
    await asyncio.sleep(0)  # let it reach its first check, so the report says "running"
    return latest()


async def shutdown() -> None:
    global _task
    task, _task = _task, None
    if task is not None and not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


# --- after a server start ----------------------------------------------------------------------------------


def startup_check_wanted() -> bool:
    return os.environ.get("JOBRESCUE_STARTUP_CHECK") == "1"


def log_line(result: CheckResult) -> str:
    return f"SYSTEMCHECK {result.status} {result.id}: {result.detail}"


def done_line(report: SystemCheckReport) -> str:
    counts = " ".join(f"{s}={sum(c.status == s for c in report.checks)}" for s in ("ok", "warn", "fail", "skipped"))
    return f"SYSTEMCHECK DONE {counts}"


async def startup_check(delay: float = STARTUP_DELAY) -> None:
    """One check a little after the start, printed for the host's log viewer."""
    await asyncio.sleep(delay)
    before = latest()
    options, first = SystemCheckOptions(), []
    if before.interrupted and not before.finished_at and before.options.include_browser:
        # The process died in the middle of the last check. If the browser used up the memory,
        # trying again at every start would keep the server from ever staying up.
        options.include_browser = False
        first.append(CheckResult(
            id="previous-check", title="Previous check", status="warn",
            detail=f"The app stopped during \"{before.current or 'the last check'}\", perhaps for lack of memory. "
                   "The browser is left out this time.",
        ))  # fmt: skip

    def show(result: CheckResult) -> None:
        print(log_line(result), flush=True)

    try:
        report = await run(options, on_result=show, first=first)
    except Busy:
        return  # the user was quicker; the Setup screen shows that one
    except Exception:
        log.exception("the startup check stopped early")
        return
    print(done_line(report), flush=True)


# --- command line --------------------------------------------------------------------------------------------------


WORDS = {"ok": "ok", "warn": "warning", "fail": "FAILED", "skipped": "skipped"}


def result_line(result: CheckResult) -> str:
    return f"  {WORDS[result.status]:<8} {result.title} ({result.seconds:.1f} s)"


def closing_text(report: SystemCheckReport) -> str:
    notes = [f"  {c.title}: {c.detail}" for c in report.checks if c.status != "ok"]
    counts = {s: sum(c.status == s for c in report.checks) for s in WORDS}
    lines = ["", "Details", *notes] if notes else []
    lines += ["", ", ".join(f"{n} {WORDS[s].lower()}" for s, n in counts.items() if n)]
    return "\n".join(lines)


async def run_in_terminal(options: SystemCheckOptions) -> int:
    """`python -m jobrescue check`: 0 when nothing failed, 1 otherwise."""
    from .app import create_app

    print(f"{config.APP_NAME} {config.VERSION} system check", flush=True)
    if not await asyncio.to_thread(repo.list_companies):
        from .search import ensure_seeded

        ensure_seeded()  # what the first start of the app does
    async with practicerun.serve_on_loopback(create_app()):
        report = await run(options, standalone=True, on_result=lambda r: print(result_line(r), flush=True))
    print(closing_text(report), flush=True)
    return 1 if report.status == "fail" else 0
