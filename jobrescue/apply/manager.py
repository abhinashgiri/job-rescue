"""Runs applications one at a time and carries the user's replies to the agent."""

from __future__ import annotations

import asyncio
import logging
from typing import Callable, Optional

from .. import config, db, repo
from ..models import ACTIVE_STATUSES, PendingRequest
from . import runlog
from .agent import AnthropicModelClient, ApplyAgent, ModelClient, RunResult
from .browser import BrowserError, BrowserSession, PlaywrightSession
from .tools import UserReply

log = logging.getLogger(__name__)

INTERRUPTED = "Interrupted when the app closed."
_WAIT_STATUS = {"answer": "needs_answer", "action": "needs_action", "submit": "ready_to_submit"}
_STATUS_TEXT = {
    "running": "Working on the form",
    "needs_answer": "Waiting for your answer",
    "needs_action": "Waiting for you in the browser window",
    "ready_to_submit": "Ready for your review",
    "submitting": "Submitting",
    "submitted": "Submitted",
    "filled_not_submitted": "Filled in, not submitted",
    "failed": "Stopped",
    "cancelled": "Cancelled",
}


class ApplyError(ValueError):
    """A request that cannot be carried out. The message is meant for the user;
    `status_code` is the HTTP status that fits it."""

    def __init__(self, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.status_code = status_code


class _Run:
    """One application's task and its line to the user (the executor's UserChannel)."""

    def __init__(self, application_id: int) -> None:
        self.id = application_id
        self.task: Optional[asyncio.Task[None]] = None
        self.pending: Optional[PendingRequest] = None
        self.host = ""
        self.remember_as = ""
        self.agent: Optional[ApplyAgent] = None
        self._future: Optional[asyncio.Future[UserReply]] = None

    async def ask(self, pending: PendingRequest, *, host: str = "", remember_as: str = "") -> UserReply:
        self._future = asyncio.get_running_loop().create_future()
        self.pending, self.host, self.remember_as = pending, host, remember_as
        self.set_status(_WAIT_STATUS[pending.kind], pending=pending)
        try:
            return await self._future
        finally:
            self.pending = None
            self._future = None

    def reply(self, reply: UserReply) -> None:
        """Hand over the user's reply; the stored state changes at once so the UI sees it."""
        assert self._future is not None
        self.pending = None
        self.set_status("running", pending=None)
        self._future.set_result(reply)

    def set_status(self, status: str, **fields: object) -> None:
        repo.update_application(self.id, status=status, **fields)
        repo.add_event(self.id, "status", _STATUS_TEXT.get(status, status), data={"status": status})


class ApplyManager:
    def __init__(
        self,
        *,
        browser_factory: Callable[[], BrowserSession] = PlaywrightSession,
        model_factory: Callable[[], ModelClient] = AnthropicModelClient,
    ) -> None:
        self._browser_factory = browser_factory
        self._model_factory = model_factory
        self._runs: dict[int, _Run] = {}
        self._turn = asyncio.Lock()  # one browser profile, so one application at a time
        self._closing = False
        self._mark_interrupted()

    @staticmethod
    def _mark_interrupted() -> None:
        for app in repo.list_applications():
            if app.status in ACTIVE_STATUSES:
                error = INTERRUPTED
                full = repo.get_application(app.id, with_events=True)
                pressed = any(e.data.get("submit") for e in full.events) if full else False
                if app.status == "submitting" or pressed:
                    error += " It may have been submitted: check the site or your email before applying again."
                repo.update_application(app.id, status="failed", error=error, pending=None, finished_at=db.now())
                repo.add_event(app.id, "error", error)

    # --- contract ----------------------------------------------------------------

    async def start(self, job_id: int, track_id: int | None = None, mode: str | None = None) -> int:
        job = repo.get_job(job_id)
        if job is None:
            raise ApplyError("That job was not found.", 404)
        if mode not in (None, "review", "auto"):
            raise ApplyError("mode must be review or auto.", 400)
        if self._closing:
            raise ApplyError("The app is closing.")
        for run in self._runs.values():
            app = repo.get_application(run.id)
            if app is not None and app.job_id == job_id:
                raise ApplyError("An application for this job is already in progress.")
        if not config.get_profile().is_minimal():
            raise ApplyError("Add your first name and email to your profile first.", 400)
        track = repo.get_track(track_id if track_id is not None else job.track_id)
        if track is None:
            if track_id is not None:
                raise ApplyError("That role was not found.", 404)
            tracks = [t for t in repo.list_tracks() if t.has_resume]
            if len(tracks) != 1:
                raise ApplyError("Choose which role's resume to use for this job.", 400)
            track = tracks[0]
        if not track.has_resume:
            raise ApplyError(f'Upload a resume to the "{track.name}" role first.', 400)
        settings = config.get_settings()
        app = repo.create_application(job_id, track.id, mode or settings.apply_mode, settings.dry_run)
        run = self._runs[app.id] = _Run(app.id)
        run.task = asyncio.create_task(self._run(run), name=f"application-{app.id}")
        return app.id

    async def answer(self, application_id: int, answer: str, remember: bool = False) -> None:
        run = self._waiting(application_id, "answer")
        text = answer.strip()
        if not text:
            raise ApplyError("The answer is empty.", 400)
        pending = run.pending
        assert pending is not None
        if remember:
            question = run.remember_as or pending.field_label or pending.prompt
            repo.add_answer(question, text, scope=run.host if pending.sensitive and run.host else "global")
        run.reply(UserReply("answer", text))

    async def resume(self, application_id: int) -> None:
        self._waiting(application_id, "action").reply(UserReply("done"))

    async def approve_submit(self, application_id: int) -> None:
        self._waiting(application_id, "submit").reply(UserReply("approved"))

    async def cancel(self, application_id: int) -> None:
        run = self._runs.get(application_id)
        if run is None or run.task is None:
            if repo.get_application(application_id) is None:
                raise ApplyError("That application was not found.", 404)
            return  # already over
        if run.pending is not None and run.pending.kind == "submit":
            run.reply(UserReply("declined"))  # ends as filled_not_submitted
        else:
            run.task.cancel()
        await self._ended(run)

    async def shutdown(self) -> None:
        self._closing = True
        runs = list(self._runs.values())
        for run in runs:
            if run.task is not None:
                run.task.cancel()
        await asyncio.gather(*(self._ended(run) for run in runs))

    async def _ended(self, run: _Run) -> None:
        if run.task is not None:
            await asyncio.wait({run.task}, timeout=15)
            if run.task.done():
                # A task cancelled before its first step never runs its own cleanup.
                self._finish(run, self._cancelled(run))

    async def wait(self, application_id: int) -> None:
        """Wait until the application is over (used by tests)."""
        run = self._runs.get(application_id)
        if run is not None and run.task is not None:
            await asyncio.wait({run.task})

    # --- internals -----------------------------------------------------------------

    def _waiting(self, application_id: int, kind: str) -> _Run:
        run = self._runs.get(application_id)
        if run is None:
            if repo.get_application(application_id) is None:
                raise ApplyError("That application was not found.", 404)
            raise ApplyError("That application is already over.")
        if run.pending is None or run.pending.kind != kind:
            raise ApplyError({
                "answer": "This application is not waiting for an answer.",
                "action": "This application is not waiting for a step in the browser.",
                "submit": "This application is not waiting for your approval.",
            }[kind])
        return run

    async def _run(self, run: _Run) -> None:
        try:
            async with self._turn:
                result = await self._apply(run)
        except asyncio.CancelledError:
            result = self._cancelled(run)
        except Exception as exc:  # noqa: BLE001 - never leave an application stuck as running
            result = self._unexpected(run, exc)
        self._finish(run, result)

    def _cancelled(self, run: _Run) -> RunResult:
        warning = run.agent.executor.unconfirmed_submit() if run.agent else ""
        if self._closing:
            return RunResult("failed", error=f"{INTERRUPTED} {warning}".strip())
        return RunResult("cancelled", "You cancelled this application.", warning)

    def _finish(self, run: _Run, result: RunResult) -> None:
        if self._runs.pop(run.id, None) is None:
            return
        if result.error:
            repo.add_event(run.id, "error", result.error)
        run.set_status(
            result.status, summary=result.summary, error=result.error, pending=None, finished_at=db.now()
        )

    @staticmethod
    def _unexpected(run: _Run, exc: Exception) -> RunResult:
        # Type only in the terminal: the text of an exception could repeat something typed into a page.
        log.error("Application %s stopped: %s", run.id, type(exc).__name__)
        executor = run.agent.executor if run.agent else None
        details = runlog.unexpected(run.id, exc, executor.redact if executor else None)
        warning = executor.unconfirmed_submit() if executor else ""
        message = f"Something went wrong in the app ({type(exc).__name__})."
        return RunResult("failed", error=" ".join(p for p in (message, warning, details) if p))

    async def _apply(self, run: _Run) -> RunResult:
        run.set_status("running")
        application = repo.get_application(run.id)
        job = repo.get_job(application.job_id) if application else None
        if application is None or job is None:
            return RunResult("failed", error="The job was removed.")
        browser: Optional[BrowserSession] = None
        model: Optional[ModelClient] = None
        try:
            browser = self._browser_factory()
            model = self._model_factory()
            await browser.start()
            run.agent = ApplyAgent(
                application=application,
                job=job,
                track=repo.get_track(application.track_id),
                profile=config.get_profile(),
                browser=browser,
                model=model,
                channel=run,
                max_steps=config.get_settings().max_agent_steps,
            )
            return await run.agent.run()
        except BrowserError as exc:
            return RunResult("failed", error=str(exc))
        except Exception as exc:  # noqa: BLE001 - a bug must end the run, not hang it
            return self._unexpected(run, exc)
        finally:
            for thing in (browser, model):
                if thing is not None:
                    try:
                        await thing.close()
                    except Exception:  # noqa: BLE001
                        pass
