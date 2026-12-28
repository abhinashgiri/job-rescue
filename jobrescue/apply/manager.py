"""Runs applications and carries the user's replies to the agent.

Only one run acts on the browser at a time: it holds the turn. A run that waits for the user
parks: it keeps its tab and its state and passes the turn on, so the next application can
start. After the reply it waits for the turn again, ahead of applications that have not
started yet.

All tabs share one set of cookies, so two applications to one employer on one site would
disturb each other's sign-in and draft. The second is not started until the first is over.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from dataclasses import dataclass
from typing import Callable, Optional

from .. import attention, config, db, llm, repo, tracker
from ..models import ACTIVE_STATUSES, Job, PendingRequest
from . import runlog
from .agent import AnthropicModelClient, ApplyAgent, ModelClient, RunResult
from .answerscope import normalise_company
from .browser import BrowserError, BrowserSession, SharedBrowser
from .sites import host_of
from .tools import RunEnded, UserReply

log = logging.getLogger(__name__)

INTERRUPTED = "Interrupted when the app closed."
RETRY = {"retry": True}  # event data: ended through no fault of the job, autopilot may start it again
_BLOCKED_RECHECK_SECONDS = 30.0
_WAIT_STATUS = {"answer": "needs_answer", "action": "needs_action", "submit": "ready_to_submit"}
_STATUS_TEXT = {
    "running": "Working on the form",
    "needs_answer": "Waiting for your answer",
    "needs_action": "Waiting for you in the browser",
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

    def __init__(self, application_id: int, job: Job, manager: "ApplyManager") -> None:
        self.id = application_id
        self.manager = manager
        self.company = job.company
        # Whose sign-in and draft it uses. The full host: that is how far a site's session usually reaches.
        self.account = (normalise_company(job.company), host_of(job.apply_url or job.url))
        self.started = False  # it has had the turn, so it may have a session open on the site
        self.told_why = False  # the user can see why it has not started
        self.browser: Optional[BrowserSession] = None
        self.task: Optional[asyncio.Task[None]] = None
        self.pending: Optional[PendingRequest] = None
        self.host = ""
        self.remember_as = ""
        self.has_turn = False
        self.agent: Optional[ApplyAgent] = None
        self._future: Optional[asyncio.Future[UserReply]] = None

    async def ask(self, pending: PendingRequest, *, host: str = "", remember_as: str = "") -> UserReply:
        self._future = asyncio.get_running_loop().create_future()
        self.pending, self.host, self.remember_as = pending, host, remember_as
        self.set_status(_WAIT_STATUS[pending.kind], pending=pending)
        future = self._future
        hours = self.manager.park_timeout_hours()
        self.manager.pass_turn(self)
        attention.waiting_started(self.id)
        try:
            await asyncio.wait({future}, timeout=hours * 3600)
        finally:
            self.pending = None
            self._future = None
        if not future.done():
            raise self._gave_up(pending, hours)
        reply = future.result()
        if reply.kind != "declined":  # that one ends the run without another look at the page
            await self.manager.take_turn(self)
        return reply

    def _gave_up(self, pending: PendingRequest, hours: float) -> RunEnded:
        executor = self.agent.executor if self.agent else None
        what = {
            "answer": f'your answer to "{pending.field_label or pending.prompt}"',
            "action": f"a step in the browser: {pending.prompt}",
            "submit": "your OK before the final submit",
        }[pending.kind]
        unconfirmed = executor.unconfirmed_submit() if executor else ""
        summary = (
            f"This application waited {hours:g} hour{'' if hours == 1 else 's'} without a reply, so it was ended. It was waiting for {what}. "
            + ("" if unconfirmed else "The application was not submitted. ")
            + "It cannot be picked up from here: apply again to continue, and the question will come again."
            + (executor.sent_note() if executor else "")
        )
        return RunEnded("cancelled", summary, error=unconfirmed)

    def reply(self, reply: UserReply) -> None:
        """Hand over the user's reply; the stored state changes at once so the UI sees it."""
        assert self._future is not None
        self.pending = None
        self.set_status("running", pending=None)
        self._future.set_result(reply)

    def set_status(self, status: str, **fields: object) -> None:
        repo.update_application(self.id, status=status, **fields)
        repo.add_event(self.id, "status", _STATUS_TEXT.get(status, status), data={"status": status})


@dataclass
class _Waiter:
    run: _Run
    go: asyncio.Future[None]


class ApplyManager:
    def __init__(
        self,
        *,
        browser_factory: Optional[Callable[[], BrowserSession]] = None,  # one session per application
        model_factory: Callable[[], ModelClient] = AnthropicModelClient,
    ) -> None:
        self._browser_factory = browser_factory or SharedBrowser().session
        self._model_factory = model_factory
        self._runs: dict[int, _Run] = {}
        self._turn = asyncio.Lock()  # held by whoever acts on the browser; the system check takes it too
        self._acting: Optional[_Run] = None  # the run that has the turn or is about to get it
        self._answered: deque[_Waiter] = deque()  # parked runs with a reply, oldest reply first
        self._queued: deque[_Waiter] = deque()  # not started yet, oldest first
        self._recheck: Optional[asyncio.TimerHandle] = None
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
                repo.add_event(app.id, "error", error, data={} if pressed or app.status == "submitting" else RETRY)

    # --- contract ----------------------------------------------------------------

    async def start(
        self, job_id: int, track_id: int | None = None, mode: str | None = None, origin: str = "user"
    ) -> int:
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
        app = repo.create_application(job_id, track.id, mode or settings.apply_mode, settings.dry_run, origin=origin)
        run = self._runs[app.id] = _Run(app.id, job, self)
        run.task = asyncio.create_task(self._run(run), name=f"application-{app.id}")
        return app.id

    async def answer(self, application_id: int, answer: str, remember: bool = False) -> None:
        run = self._waiting(application_id, "answer")
        text = answer.strip()
        if not text:
            raise ApplyError("The answer is empty.", 400)
        pending = run.pending
        assert pending is not None
        if remember and pending.remember_scope:
            question = run.remember_as or pending.field_label or pending.prompt
            repo.add_answer(question, text, scope=pending.remember_scope)
        run.reply(UserReply("answer", text))

    async def resume(self, application_id: int) -> None:
        self._waiting(application_id, "action").reply(UserReply("done"))

    async def approve_submit(self, application_id: int) -> None:
        self._waiting(application_id, "submit").reply(UserReply("approved"))

    async def focus(self, application_id: int) -> None:
        """Show this application's tab to the user."""
        run = self._runs.get(application_id)
        if run is None:
            if repo.get_application(application_id) is None:
                raise ApplyError("That application was not found.", 404)
            raise ApplyError("That application is already over.")
        if run.browser is None:
            raise ApplyError("That application has not started yet.")
        try:
            await run.browser.bring_to_front(for_user=True)
        except BrowserError as exc:
            raise ApplyError(str(exc)) from exc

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
        if self._recheck is not None:
            self._recheck.cancel()
        attention.stop()

    async def _ended(self, run: _Run) -> None:
        if run.task is not None:
            await asyncio.wait({run.task}, timeout=15)
            if run.task.done() and run.id in self._runs:
                # A task cancelled before its first step never runs its own cleanup.
                self._finish(run, self._cancelled(run))

    async def wait(self, application_id: int) -> None:
        """Wait until the application is over (used by tests)."""
        run = self._runs.get(application_id)
        if run is not None and run.task is not None:
            await asyncio.wait({run.task})

    # --- the turn --------------------------------------------------------------------

    @staticmethod
    def park_timeout_hours() -> float:
        return config.get_settings().park_timeout_hours

    def parked(self) -> int:
        """Runs that hold a tab while they wait for the user."""
        return sum(run.pending is not None for run in self._runs.values())

    async def take_turn(self, run: _Run, *, new: bool = False) -> None:
        """Wait until `run` may act on the browser."""
        waiter = _Waiter(run, asyncio.get_running_loop().create_future())
        line = self._queued if new else self._answered
        line.append(waiter)
        self._next_turn()
        if self._acting is not run and not new:
            repo.add_event(run.id, "note", "Continues as soon as the application that is running now stops or needs you.")
        try:
            await waiter.go
            await self._turn.acquire()  # free, unless the system check is using the browser
            run.has_turn = True
        except asyncio.CancelledError:
            if waiter in line:
                line.remove(waiter)
            self.pass_turn(run)
            raise

    def pass_turn(self, run: _Run) -> None:
        if self._acting is not run:
            return
        self._acting = None
        if run.has_turn:
            run.has_turn = False
            self._turn.release()
        self._next_turn()

    def _next_turn(self) -> None:
        if self._acting is not None or self._closing:
            return
        if self._answered:
            waiter = self._answered.popleft()
        elif not self._queued:
            return
        elif self.parked() < config.get_settings().max_parked:
            waiter = self._next_queued()
            if waiter is None:  # every one waits for another application, whose end brings the next look
                return
            self._queued.remove(waiter)
        else:  # a reply brings the next look; so does this timer, in case the limit is raised
            if self._recheck is not None:
                self._recheck.cancel()
            self._recheck = asyncio.get_running_loop().call_later(_BLOCKED_RECHECK_SECONDS, self._next_turn)
            return
        self._acting = waiter.run
        waiter.run.started = True
        if not waiter.go.done():  # cancelled a moment ago: its task passes the turn on
            waiter.go.set_result(None)

    def _next_queued(self) -> Optional[_Waiter]:
        """The oldest queued one whose site account no started application is using."""
        in_use = {run.account for run in self._runs.values() if run.started}
        for waiter in self._queued:
            run = waiter.run
            if run.account not in in_use:
                return waiter
            if not run.told_why:
                run.told_why = True
                repo.add_event(run.id, "note", f"Waits until your other application at {run.company} is finished, "
                                               "because both use the same site account.")
        return None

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
            await self.take_turn(run, new=True)
            if refused := tracker.budget_refusal():
                repo.add_event(run.id, "note", "Not started: today's token budget is used up.", data=RETRY)
                result = RunResult("cancelled", refused)
            else:
                result = await self._apply(run)
        except asyncio.CancelledError:
            result = self._cancelled(run)
        except Exception as exc:  # noqa: BLE001 - never leave an application stuck as running
            result = self._unexpected(run, exc)
        self._finish(run, result)
        self.pass_turn(run)
        self._next_turn()  # it may have been parked, which frees a place without a turn

    def _cancelled(self, run: _Run) -> RunResult:
        warning = run.agent.executor.unconfirmed_submit() if run.agent else ""
        if self._closing:
            if not warning:
                repo.add_event(run.id, "note", "Job Rescue was closed.", data=RETRY)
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
            # Settings may have changed while it was queued.
            repo.update_application(run.id, model=getattr(model, "model_name", "") or llm.model())
            await browser.start()
            run.browser = browser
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
            run.browser = None
            for thing in (browser, model):
                if thing is not None:
                    try:
                        await thing.close()
                    except Exception:  # noqa: BLE001
                        pass
